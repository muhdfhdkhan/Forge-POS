"""Receipts, kitchen slips, purchase vouchers and report printing.

How printing works:

* Templates render plain text for 80 mm (48 columns) or 58 mm (32 columns)
  thermal printers straight from the saved sale/settings, so a reprint always
  shows the recorded snapshot.
* ``build_escpos`` wraps the text in ESC/POS commands (initialise, PC437 code
  page, bold headings/totals, feed and optional cut) and spools the bytes RAW
  through ``winspool.drv`` for thermal receipt printers (pywin32 is not
  required).
* Office printers, Microsoft Print to PDF and OneNote are rendered through the
  Windows GDI driver (``gdi32``) as a clean centred 80 mm/58 mm column with a
  fixed-width font, drawn separators, bold emphasis, logos and pagination.
  ``detect_printer_transport`` picks raw or GDI from spooler printer details,
  and the ``print_transport`` setting can force ``auto``, ``raw`` or ``gdi``.
* When no printer name is configured the job is recorded as ``preview`` and
  the rendered text is returned for on-screen preview.
* Every attempt is written to ``print_jobs``. Printer failures are recorded as
  ``failed`` and returned with the outcome; they never raise out of a print
  attempt and never affect a completed sale.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from sqlite3 import Row
from typing import Callable

from forgepos.core.audit import AuditRepository
from forgepos.core.branding import stored_logo_path
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.core.money import format_money
from forgepos.modules.auth.permissions import require_permission
from forgepos.modules.orders import Order
from forgepos.modules.orders.service import OrderService
from forgepos.modules.settings.service import SettingsService

PRINT_JOB_TYPES: tuple[str, ...] = ("customer", "kitchen", "purchase", "report")
PRINT_MODES: tuple[str, ...] = ("customer", "kitchen", "both")
PRINT_STATUS_LABELS: dict[str, str] = {
    "printed": "Printed",
    "preview": "Preview (no printer set)",
    "failed": "Failed",
}
PAID_FROM_LABELS: dict[str, str] = {
    "cash": "Cash",
    "bank": "Bank",
    "credit": "Supplier Credit (Payable)",
}

Writer = Callable[[str, bytes, str, int], None]


# ---------------------------------------------------------------------------
# Windows spooler (raw ESC/POS bytes)
# ---------------------------------------------------------------------------
def list_windows_printers() -> list[str]:
    """Return installed local/connected printer names, sorted. Empty off Windows."""
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        flags = 2 | 4  # PRINTER_ENUM_LOCAL | PRINTER_ENUM_CONNECTIONS
        needed = wintypes.DWORD(0)
        returned = wintypes.DWORD(0)
        winspool.EnumPrintersW(
            flags, None, 2, None, 0, ctypes.byref(needed), ctypes.byref(returned)
        )
        if needed.value == 0:
            return []
        buffer = ctypes.create_string_buffer(needed.value)
        if not winspool.EnumPrintersW(
            flags, None, 2, buffer, needed.value, ctypes.byref(needed), ctypes.byref(returned)
        ):
            return []

        class PRINTER_INFO_2W(ctypes.Structure):
            _fields_ = [
                ("pServerName", wintypes.LPWSTR),
                ("pPrinterName", wintypes.LPWSTR),
                ("pShareName", wintypes.LPWSTR),
                ("pPortName", wintypes.LPWSTR),
                ("pDriverName", wintypes.LPWSTR),
                ("pComment", wintypes.LPWSTR),
                ("pLocation", wintypes.LPWSTR),
                ("pDevMode", ctypes.c_void_p),
                ("pSepFile", wintypes.LPWSTR),
                ("pPrintProcessor", wintypes.LPWSTR),
                ("pDatatype", wintypes.LPWSTR),
                ("pParameters", wintypes.LPWSTR),
                ("pSecurityDescriptor", ctypes.c_void_p),
                ("Attributes", wintypes.DWORD),
                ("Priority", wintypes.DWORD),
                ("DefaultPriority", wintypes.DWORD),
                ("StartTime", wintypes.DWORD),
                ("UntilTime", wintypes.DWORD),
                ("Status", wintypes.DWORD),
                ("cJobs", wintypes.DWORD),
                ("AveragePPM", wintypes.DWORD),
            ]

        array = ctypes.cast(buffer, ctypes.POINTER(PRINTER_INFO_2W))
        names: set[str] = set()
        for index in range(int(returned.value)):
            name = array[index].pPrinterName
            if name:
                names.add(str(name))
        return sorted(names, key=str.lower)
    except Exception:
        return []


def _printer_info_2_struct(ctypes, wintypes):
    class PRINTER_INFO_2W(ctypes.Structure):
        _fields_ = [
            ("pServerName", wintypes.LPWSTR),
            ("pPrinterName", wintypes.LPWSTR),
            ("pShareName", wintypes.LPWSTR),
            ("pPortName", wintypes.LPWSTR),
            ("pDriverName", wintypes.LPWSTR),
            ("pComment", wintypes.LPWSTR),
            ("pLocation", wintypes.LPWSTR),
            ("pDevMode", ctypes.c_void_p),
            ("pSepFile", wintypes.LPWSTR),
            ("pPrintProcessor", wintypes.LPWSTR),
            ("pDatatype", wintypes.LPWSTR),
            ("pParameters", wintypes.LPWSTR),
            ("pSecurityDescriptor", ctypes.c_void_p),
            ("Attributes", wintypes.DWORD),
            ("Priority", wintypes.DWORD),
            ("DefaultPriority", wintypes.DWORD),
            ("StartTime", wintypes.DWORD),
            ("UntilTime", wintypes.DWORD),
            ("Status", wintypes.DWORD),
            ("cJobs", wintypes.DWORD),
            ("AveragePPM", wintypes.DWORD),
        ]

    return PRINTER_INFO_2W


def _windows_printer_info(printer_name: str) -> dict[str, str] | None:
    """Return printer name/driver/port/processor from the Windows spooler."""
    if os.name != "nt":
        return None
    name = (printer_name or "").strip()
    if not name:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
        winspool.OpenPrinterW.argtypes = [
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.HANDLE),
            ctypes.c_void_p,
        ]
        winspool.OpenPrinterW.restype = wintypes.BOOL
        winspool.GetPrinterW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        winspool.GetPrinterW.restype = wintypes.BOOL
        winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
        winspool.ClosePrinter.restype = wintypes.BOOL

        handle = wintypes.HANDLE()
        if not winspool.OpenPrinterW(name, ctypes.byref(handle), None):
            return None
        try:
            needed = wintypes.DWORD(0)
            winspool.GetPrinterW(handle, 2, None, 0, ctypes.byref(needed))
            if needed.value == 0:
                return None
            buffer = ctypes.create_string_buffer(needed.value)
            if not winspool.GetPrinterW(
                handle, 2, buffer, needed.value, ctypes.byref(needed)
            ):
                return None
            info_type = _printer_info_2_struct(ctypes, wintypes)
            info = ctypes.cast(buffer, ctypes.POINTER(info_type)).contents
            return {
                "name": str(info.pPrinterName or ""),
                "driver": str(info.pDriverName or ""),
                "port": str(info.pPortName or ""),
                "processor": str(info.pPrintProcessor or ""),
            }
        finally:
            winspool.ClosePrinter(handle)
    except Exception:
        return None


_THERMAL_PRINTER_HINTS: tuple[str, ...] = (
    "thermal",
    "receipt",
    "esc/pos",
    "escpos",
    "pos-80",
    "pos80",
    "pos-58",
    "pos58",
    "xp-",
    "xprinter",
    "gprinter",
    "gp-",
    "rongta",
    "bixolon",
    "star ",
    "tm-",
    "tm_",
    "spos",
    "black copper",
    "generic / text",
)
_VIRTUAL_PRINTER_HINTS: tuple[str, ...] = (
    "microsoft print to pdf",
    "onenote",
    "xps document writer",
    "fax",
)


def detect_printer_transport(printer_name: str) -> str | None:
    """Best-effort detection: ``raw`` for ESC/POS thermal, ``gdi`` otherwise.

    Returns ``None`` when the printer cannot be queried so callers can keep
    their historical raw default (for example custom virtual test printers).
    """
    info = _windows_printer_info(printer_name)
    if info is None:
        return None
    descriptor = " ".join(str(value) for value in info.values()).lower()
    if any(hint in descriptor for hint in _VIRTUAL_PRINTER_HINTS):
        return "gdi"
    if any(hint in descriptor for hint in _THERMAL_PRINTER_HINTS):
        return "raw"
    return "gdi"


def windows_raw_print(printer_name: str, data: bytes, title: str = "ForgePOS", copies: int = 1) -> None:
    """Send raw ESC/POS bytes to a Windows thermal printer queue. Raises ForgeError."""
    if os.name != "nt":
        raise ForgeError("Direct thermal printing is only supported on Windows.")
    name = (printer_name or "").strip()
    if not name:
        raise ForgeError("No printer name was given.")
    try:
        import ctypes
        from ctypes import wintypes

        winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)

        class DOC_INFO_1W(ctypes.Structure):
            _fields_ = [
                ("pDocName", wintypes.LPWSTR),
                ("pOutputFile", wintypes.LPWSTR),
                ("pDatatype", wintypes.LPWSTR),
            ]

        winspool.OpenPrinterW.argtypes = [
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.HANDLE),
            ctypes.c_void_p,
        ]
        winspool.OpenPrinterW.restype = wintypes.BOOL
        winspool.StartDocPrinterW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
        winspool.StartDocPrinterW.restype = wintypes.DWORD
        winspool.StartPagePrinter.argtypes = [wintypes.HANDLE]
        winspool.StartPagePrinter.restype = wintypes.BOOL
        winspool.WritePrinter.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        winspool.WritePrinter.restype = wintypes.BOOL
        winspool.EndPagePrinter.argtypes = [wintypes.HANDLE]
        winspool.EndPagePrinter.restype = wintypes.BOOL
        winspool.EndDocPrinter.argtypes = [wintypes.HANDLE]
        winspool.EndDocPrinter.restype = wintypes.BOOL
        winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
        winspool.ClosePrinter.restype = wintypes.BOOL
        winspool.AbortPrinter.argtypes = [wintypes.HANDLE]
        winspool.AbortPrinter.restype = wintypes.BOOL

        handle = wintypes.HANDLE()
        if not winspool.OpenPrinterW(name, ctypes.byref(handle), None):
            error = ctypes.get_last_error()
            raise ForgeError(
                f"Printer '{name}' is not available (Windows error {error}). "
                "Check the printer name and that the printer is switched on."
            )
        try:
            for _ in range(max(1, int(copies or 1))):
                document = DOC_INFO_1W((title or "ForgePOS")[:60], None, "RAW")
                job_id = winspool.StartDocPrinterW(handle, 1, ctypes.byref(document))
                if not job_id:
                    raise ForgeError(
                        f"Could not start a print job on '{name}' "
                        f"(Windows error {ctypes.get_last_error()})."
                    )
                page_started = False
                try:
                    if not winspool.StartPagePrinter(handle):
                        raise ForgeError(
                            f"Could not start a page on '{name}' "
                            f"(Windows error {ctypes.get_last_error()})."
                        )
                    page_started = True
                    buffer = ctypes.create_string_buffer(data, len(data))
                    offset = 0
                    total = len(data)
                    while offset < total:
                        written = wintypes.DWORD(0)
                        chunk = ctypes.cast(
                            ctypes.byref(buffer, offset), ctypes.c_void_p
                        )
                        ok = winspool.WritePrinter(
                            handle, chunk, total - offset, ctypes.byref(written)
                        )
                        if not ok:
                            raise ForgeError(
                                f"The printer '{name}' did not accept the job "
                                f"(Windows error {ctypes.get_last_error()}). "
                                "Check that the printer is online and not out of paper."
                            )
                        if written.value == 0:
                            raise ForgeError(
                                f"The printer '{name}' stopped accepting data. "
                                "Check that the printer is online and not out of paper."
                            )
                        offset += int(written.value)
                except Exception:
                    if page_started:
                        try:
                            winspool.EndPagePrinter(handle)
                        except Exception:
                            pass
                    try:
                        winspool.AbortPrinter(handle)
                    except Exception:
                        pass
                    raise
                else:
                    winspool.EndPagePrinter(handle)
                    winspool.EndDocPrinter(handle)
        finally:
            winspool.ClosePrinter(handle)
    except ForgeError:
        raise
    except Exception as exc:  # ctypes / OS failure
        raise ForgeError(f"Could not print to '{name}': {exc}") from exc


def _gdi_logo_pixels(
    logo_path: str | os.PathLike[str] | None,
    max_width: int,
    max_height: int,
) -> tuple[int, int, bytes] | None:
    """Return ``(width, height, padded_bgr_bytes)`` for a 24-bit DIB."""
    path = str(logo_path or "").strip()
    if not path or not os.path.isfile(path):
        return None
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - Pillow is a runtime dependency
        return None
    try:
        with Image.open(path) as source:
            source.load()
            if source.mode in ("RGBA", "LA") or (
                source.mode == "P" and "transparency" in source.info
            ):
                rgba = source.convert("RGBA")
                background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                background.alpha_composite(rgba)
                image = background.convert("RGB")
            else:
                image = source.convert("RGB")
            width, height = image.size
            if width <= 0 or height <= 0:
                return None
            scale = min(max(1, max_width) / width, max(1, max_height) / height)
            target_w = max(1, int(round(width * scale)))
            target_h = max(1, int(round(height * scale)))
            if (target_w, target_h) != (width, height):
                image = image.resize((target_w, target_h), Image.Resampling.LANCZOS)
            rgb = image.tobytes()
        stride = (target_w * 3 + 3) & ~3
        rows = bytearray(stride * target_h)
        for row_index in range(target_h):
            row = rgb[row_index * target_w * 3 : (row_index + 1) * target_w * 3]
            start = row_index * stride
            end = start + target_w * 3
            rows[start:end:3] = row[2::3]
            rows[start + 1 : end : 3] = row[1::3]
            rows[start + 2 : end : 3] = row[0::3]
        return target_w, target_h, bytes(rows)
    except Exception:
        return None


def windows_gdi_print(
    printer_name: str,
    text: str,
    title: str = "ForgePOS",
    copies: int = 1,
    *,
    logo_path: str | os.PathLike[str] | None = None,
    receipt_width: str = "80",
    output_file: str | None = None,
) -> None:
    """Print rendered text through the Windows GDI driver (office/PDF printers).

    Receipts are laid out as a clean, centred 80 mm or 58 mm column using a
    fixed-width font, drawn separators and bold headings/totals, and paginate
    automatically. This works with regular Windows printers and virtual
    printers such as Microsoft Print to PDF and OneNote.
    """
    if os.name != "nt":
        raise ForgeError("Windows printing is only supported on Windows.")
    name = (printer_name or "").strip()
    if not name:
        raise ForgeError("No printer name was given.")
    body = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = body.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    try:
        import ctypes
        from ctypes import wintypes

        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        gdi32.CreateDCW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            ctypes.c_void_p,
        ]
        gdi32.CreateDCW.restype = wintypes.HDC
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        gdi32.DeleteDC.restype = wintypes.BOOL
        gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
        gdi32.GetDeviceCaps.restype = ctypes.c_int
        gdi32.CreateFontW.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPCWSTR,
        ]
        gdi32.CreateFontW.restype = wintypes.HFONT
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteObject.restype = wintypes.BOOL
        gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
        gdi32.SetBkMode.restype = ctypes.c_int
        gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.DWORD]
        gdi32.SetTextColor.restype = wintypes.DWORD
        gdi32.GetTextExtentPoint32W.argtypes = [
            wintypes.HDC,
            wintypes.LPCWSTR,
            ctypes.c_int,
            ctypes.POINTER(wintypes.SIZE),
        ]
        gdi32.GetTextExtentPoint32W.restype = wintypes.BOOL
        gdi32.TextOutW.argtypes = [
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.LPCWSTR,
            ctypes.c_int,
        ]
        gdi32.TextOutW.restype = wintypes.BOOL
        gdi32.MoveToEx.argtypes = [
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
        ]
        gdi32.MoveToEx.restype = wintypes.BOOL
        gdi32.LineTo.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
        gdi32.LineTo.restype = wintypes.BOOL
        gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.DWORD]
        gdi32.CreatePen.restype = wintypes.HPEN
        gdi32.StretchDIBits.argtypes = [
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.UINT,
            wintypes.DWORD,
        ]
        gdi32.StretchDIBits.restype = ctypes.c_int
        gdi32.StartDocW.argtypes = [wintypes.HDC, ctypes.c_void_p]
        gdi32.StartDocW.restype = ctypes.c_int
        gdi32.EndDoc.argtypes = [wintypes.HDC]
        gdi32.EndDoc.restype = ctypes.c_int
        gdi32.AbortDoc.argtypes = [wintypes.HDC]
        gdi32.AbortDoc.restype = ctypes.c_int
        gdi32.StartPage.argtypes = [wintypes.HDC]
        gdi32.StartPage.restype = ctypes.c_int
        gdi32.EndPage.argtypes = [wintypes.HDC]
        gdi32.EndPage.restype = ctypes.c_int

        class DOCINFOW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("lpszDocName", wintypes.LPWSTR),
                ("lpszOutput", wintypes.LPWSTR),
                ("lpszDatatype", wintypes.LPWSTR),
                ("fwType", wintypes.DWORD),
            ]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        class BITMAPINFO(ctypes.Structure):
            _fields_ = [
                ("bmiHeader", BITMAPINFOHEADER),
                ("bmiColors", wintypes.DWORD * 3),
            ]

        hdc = gdi32.CreateDCW("WINSPOOL", name, None, None)
        if not hdc:
            error = ctypes.get_last_error()
            raise ForgeError(
                f"Printer '{name}' is not available (Windows error {error}). "
                "Check the printer name in Settings > Printing and that the printer is online."
            )
        fonts: list[object] = []
        try:
            dpi_x = int(gdi32.GetDeviceCaps(hdc, 88) or 96)  # LOGPIXELSX
            dpi_y = int(gdi32.GetDeviceCaps(hdc, 90) or 96)  # LOGPIXELSY
            page_w = int(gdi32.GetDeviceCaps(hdc, 8) or 0)  # HORZRES
            page_h = int(gdi32.GetDeviceCaps(hdc, 10) or 0)  # VERTRES
            if page_w <= 0 or page_h <= 0:
                raise ForgeError(f"Printer '{name}' did not report a printable page size.")
            width_code = "58" if str(receipt_width).strip() == "58" else "80"
            paper_mm = 58.0 if width_code == "58" else 80.0
            columns = 32 if width_code == "58" else 48
            margin_x = int(round(dpi_x * 5.0 / 25.4))
            margin_y = int(round(dpi_y * 5.0 / 25.4))
            available_w = max(80, page_w - 2 * margin_x)
            target_w = min(
                int(round(dpi_x * max(20.0, paper_mm - 8.0) / 25.4)),
                available_w,
            )
            x0 = margin_x + max(0, (available_w - target_w) // 2)
            bottom = page_h - margin_y

            def make_font(height: int, bold: bool):
                font = gdi32.CreateFontW(
                    -max(4, int(height)),
                    0,
                    0,
                    0,
                    700 if bold else 400,
                    0,
                    0,
                    0,
                    1,  # DEFAULT_CHARSET
                    0,
                    0,
                    0,
                    0x31,  # FIXED_PITCH | FF_MODERN
                    "Courier New",
                )
                if not font:
                    raise ForgeError("Could not create the printer font.")
                fonts.append(font)
                return font

            base_h = max(12, int(round(10 * dpi_y / 72)))
            probe_font = make_font(base_h, False)
            old = gdi32.SelectObject(hdc, probe_font)
            sample = "M" * columns
            sample_size = wintypes.SIZE()
            gdi32.GetTextExtentPoint32W(hdc, sample, len(sample), ctypes.byref(sample_size))
            gdi32.SelectObject(hdc, old)
            measured_w = int(sample_size.cx) or max(1, int(base_h * 0.6 * columns))
            font_h = max(6, min(int(round(base_h * target_w / measured_w)), base_h * 3))
            font_normal = make_font(font_h, False)
            font_bold = make_font(font_h, True)
            old = gdi32.SelectObject(hdc, font_normal)
            line_probe = wintypes.SIZE()
            gdi32.GetTextExtentPoint32W(hdc, "Ag", 2, ctypes.byref(line_probe))
            gdi32.SelectObject(hdc, old)
            text_h = max(1, int(line_probe.cy))
            line_step = max(text_h + 2, int(round(text_h * 1.22)))

            logo_data = None
            if logo_path:
                logo_data = _gdi_logo_pixels(
                    logo_path,
                    max(1, int(target_w * 0.66)),
                    max(1, int(round(dpi_y * 28.0 / 25.4))),
                )

            emphasized_prefixes = (
                "TOTAL",
                "GRAND TOTAL",
                "SUBTOTAL",
                "KITCHEN SLIP",
                "PURCHASE VOUCHER",
                "PROFIT & LOSS",
                "NET PROFIT",
                "*** REPRINT ***",
                "PAYMENT",
            )

            gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
            gdi32.SetTextColor(hdc, 0x000000)
            copy_count = max(1, int(copies or 1))
            for copy_index in range(copy_count):
                document = DOCINFOW()
                document.cbSize = ctypes.sizeof(DOCINFOW)
                suffix = f" ({copy_index + 1})" if copy_count > 1 else ""
                document.lpszDocName = f"{(title or 'ForgePOS')[:100]}{suffix}"
                document.lpszOutput = output_file if output_file else None
                document.lpszDatatype = None
                document.fwType = 0
                if gdi32.StartDocW(hdc, ctypes.byref(document)) <= 0:
                    raise ForgeError(
                        f"Could not start a print job on '{name}' "
                        f"(Windows error {ctypes.get_last_error()})."
                    )
                try:
                    if gdi32.StartPage(hdc) <= 0:
                        raise ForgeError(
                            f"Could not start a page on '{name}' "
                            f"(Windows error {ctypes.get_last_error()})."
                        )
                    y = margin_y
                    page_started = True
                    if logo_data is not None:
                        lw, lh, pixels = logo_data
                        if y + lh > bottom:
                            gdi32.EndPage(hdc)
                            if gdi32.StartPage(hdc) <= 0:
                                raise ForgeError(
                                    f"Could not start a page on '{name}' "
                                    f"(Windows error {ctypes.get_last_error()})."
                                )
                            y = margin_y
                        bmi = BITMAPINFO()
                        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
                        bmi.bmiHeader.biWidth = lw
                        bmi.bmiHeader.biHeight = -lh
                        bmi.bmiHeader.biPlanes = 1
                        bmi.bmiHeader.biBitCount = 24
                        bmi.bmiHeader.biCompression = 0
                        pixel_buffer = ctypes.create_string_buffer(pixels, len(pixels))
                        gdi32.StretchDIBits(
                            hdc,
                            x0 + (target_w - lw) // 2,
                            y,
                            lw,
                            lh,
                            0,
                            0,
                            lw,
                            lh,
                            ctypes.cast(pixel_buffer, ctypes.c_void_p),
                            ctypes.byref(bmi),
                            0,  # DIB_RGB_COLORS
                            0x00CC0020,  # SRCCOPY
                        )
                        y += lh + max(4, line_step // 2)

                    first_content = False
                    for raw_line in lines:
                        stripped = raw_line.strip()
                        if y + line_step > bottom:
                            gdi32.EndPage(hdc)
                            if gdi32.StartPage(hdc) <= 0:
                                raise ForgeError(
                                    f"Could not start a new page on '{name}' "
                                    f"(Windows error {ctypes.get_last_error()})."
                                )
                            y = margin_y
                        is_separator = (
                            bool(stripped)
                            and len(stripped) >= 3
                            and set(stripped) <= {"-", "="}
                        )
                        if is_separator:
                            is_heavy = "=" in stripped
                            pen_width = max(
                                1,
                                int(round(dpi_y * (0.35 if is_heavy else 0.18) / 25.4)),
                            )
                            pen = gdi32.CreatePen(0, pen_width, 0x000000)
                            old_pen = gdi32.SelectObject(hdc, pen)
                            line_y = y + text_h // 2
                            gdi32.MoveToEx(hdc, x0, line_y, None)
                            gdi32.LineTo(hdc, x0 + target_w, line_y)
                            gdi32.SelectObject(hdc, old_pen)
                            gdi32.DeleteObject(pen)
                        elif stripped:
                            is_bold = False
                            if not first_content:
                                is_bold = True
                                first_content = True
                            else:
                                upper = stripped.upper()
                                is_bold = any(
                                    upper.startswith(prefix)
                                    for prefix in emphasized_prefixes
                                )
                            font = font_bold if is_bold else font_normal
                            old_font = gdi32.SelectObject(hdc, font)
                            gdi32.TextOutW(
                                hdc, x0, y, raw_line.rstrip(), len(raw_line.rstrip())
                            )
                            gdi32.SelectObject(hdc, old_font)
                        y += line_step
                    if not gdi32.EndPage(hdc):
                        raise ForgeError(
                            f"Could not finish the page on '{name}' "
                            f"(Windows error {ctypes.get_last_error()})."
                        )
                    if gdi32.EndDoc(hdc) <= 0:
                        raise ForgeError(
                            f"Could not finish the print job on '{name}' "
                            f"(Windows error {ctypes.get_last_error()})."
                        )
                except Exception:
                    try:
                        gdi32.AbortDoc(hdc)
                    except Exception:
                        pass
                    raise
        finally:
            for font in fonts:
                try:
                    gdi32.DeleteObject(font)
                except Exception:
                    pass
            gdi32.DeleteDC(hdc)
    except ForgeError:
        raise
    except Exception as exc:  # ctypes / OS failure
        raise ForgeError(f"Could not print to '{name}': {exc}") from exc


# ---------------------------------------------------------------------------
# ESC/POS wrapping
# ---------------------------------------------------------------------------
_ESC_INIT = b"\x1b\x40"  # ESC @  initialise printer
_ESC_CUT = b"\x1d\x56\x42\x00"  # GS V B 0  feed and partial/full cut
_ESC_FEED = b"\n\n\n\n"
_ESC_ALIGN_CENTER = b"\x1b\x61\x01"  # ESC a 1  centre alignment
_ESC_ALIGN_LEFT = b"\x1b\x61\x00"  # ESC a 0  left alignment
_ESC_CODEPAGE_CP437 = b"\x1b\x74\x00"  # ESC t 0  select PC437 code page
_ESC_LINE_SPACING_DEFAULT = b"\x1b\x32"  # ESC 2  default line spacing
_ESC_BOLD_ON = b"\x1b\x45\x01"  # ESC E 1  emphasised/bold on
_ESC_BOLD_OFF = b"\x1b\x45\x00"  # ESC E 0  emphasised/bold off
_GS_RASTER = b"\x1d\x76\x30\x00"  # GS v 0 0  raster bit image
LOGO_MAX_WIDTH_DOTS = 384  # safe width for both 58 mm and 80 mm printers
LOGO_MAX_HEIGHT_DOTS = 160


def build_logo_raster(
    logo_path: str | os.PathLike[str] | None,
    *,
    max_width_dots: int = LOGO_MAX_WIDTH_DOTS,
    max_height_dots: int = LOGO_MAX_HEIGHT_DOTS,
) -> bytes:
    """Convert a logo image to an ESC/POS GS v 0 raster block.

    The image is scaled to fit the paper width, thresholded to black dots and
    emitted centred. Returns ``b""`` when the logo is missing, unreadable or
    Pillow is unavailable so printing never fails because of a logo.
    """
    path = str(logo_path or "").strip()
    if not path or not os.path.isfile(path):
        return b""
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - Pillow is a runtime dependency
        return b""
    try:
        with Image.open(path) as source:
            source.load()
            if source.mode in ("RGBA", "LA") or (
                source.mode == "P" and "transparency" in source.info
            ):
                rgba = source.convert("RGBA")
                background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                background.alpha_composite(rgba)
                grey = background.convert("L")
            else:
                grey = source.convert("L")
            width, height = grey.size
            if width <= 0 or height <= 0:
                return b""
            scale = min(max_width_dots / width, max_height_dots / height, 1.0)
            target_w = max(1, int(round(width * scale)))
            target_h = max(1, int(round(height * scale)))
            if (target_w, target_h) != (width, height):
                grey = grey.resize((target_w, target_h), Image.Resampling.LANCZOS)
            # Dark pixels become printer dots (bit 1) after mode "1" packing.
            mask = grey.point(lambda value: 255 if value < 170 else 0, mode="L")
            mono = mask.convert("1", dither=Image.Dither.NONE)
        width_bytes = (target_w + 7) // 8
        raw = mono.tobytes()
        header = (
            _GS_RASTER
            + bytes((width_bytes & 0xFF, (width_bytes >> 8) & 0xFF))
            + bytes((target_h & 0xFF, (target_h >> 8) & 0xFF))
        )
        return _ESC_ALIGN_CENTER + header + raw + b"\n" + _ESC_ALIGN_LEFT
    except Exception:
        return b""


_EMPHASIS_PREFIXES: tuple[str, ...] = (
    "TOTAL",
    "GRAND TOTAL",
    "SUBTOTAL",
    "KITCHEN SLIP",
    "PURCHASE VOUCHER",
    "PROFIT & LOSS",
    "NET PROFIT",
    "*** REPRINT ***",
    "PAYMENT",
)


def _escpos_line_is_bold(stripped: str, *, first_content: bool) -> bool:
    if not stripped:
        return False
    if first_content:
        return True
    upper = stripped.upper()
    return any(upper.startswith(prefix) for prefix in _EMPHASIS_PREFIXES)


def build_escpos(text: str, *, cut: bool = True, logo: bytes = b"") -> bytes:
    """Wrap rendered text in ESC/POS commands with clean styling and cut.

    The printer is initialised, switched to the PC437 code page and default
    line spacing, then the pre-aligned text is emitted with bold headings and
    totals, followed by a feed and an optional cut. The optional raster logo is
    inserted right after initialisation.
    """
    body = str(text).replace("\r\n", "\n").replace("\r", "\n")
    if not body.endswith("\n"):
        body += "\n"
    out = bytearray(_ESC_INIT)
    if logo:
        out += logo
    out += _ESC_CODEPAGE_CP437 + _ESC_LINE_SPACING_DEFAULT + _ESC_ALIGN_LEFT
    first_content = False
    for line in body.rstrip("\n").split("\n"):
        stripped = line.strip()
        is_separator = (
            bool(stripped)
            and len(stripped) >= 3
            and set(stripped) <= {"-", "="}
        )
        bold = False if is_separator else _escpos_line_is_bold(
            stripped, first_content=not first_content and bool(stripped)
        )
        if bold:
            out += _ESC_BOLD_ON
        out += line.encode("cp437", errors="replace") + b"\n"
        if bold:
            out += _ESC_BOLD_OFF
        if stripped and not is_separator:
            first_content = True
    out += _ESC_FEED
    if cut:
        out += _ESC_CUT
    return bytes(out)


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------
def columns_for(settings: dict[str, str]) -> int:
    """Receipt columns: 32 for 58 mm paper, 48 for 80 mm paper."""
    return 32 if str(settings.get("receipt_width", "80")).strip() == "58" else 48


def _wrap(text: str, width: int) -> list[str]:
    """Word-wrap text to ``width`` characters without breaking short words."""
    width = max(1, width)
    words = str(text or "").replace("\r", " ").replace("\n", " ").split()
    if not words:
        return [""]
    lines: list[str] = []
    current = ""
    for word in words:
        while len(word) > width:
            if current:
                lines.append(current)
                current = ""
            lines.append(word[:width])
            word = word[width:]
        if not word:
            continue
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= width:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


def _center(text: str, width: int) -> str:
    text = " ".join(str(text or "").split())
    if len(text) >= width:
        return text[:width]
    return " " * ((width - len(text)) // 2) + text


def _item_line(label: str, amount: str, width: int) -> list[str]:
    """Left label with a right-aligned amount; wraps the label when needed."""
    label = " ".join(str(label or "").split())
    amount = str(amount or "")
    if len(amount) >= width:
        amount = amount[-width:]
    if len(label) + 1 + len(amount) <= width:
        return [label + " " * (width - len(label) - len(amount)) + amount]
    available = max(1, width - len(amount) - 1)
    parts = _wrap(label, available)
    lines = [part.ljust(width) for part in parts[:-1]]
    lines.append(parts[-1] + " " * (width - len(parts[-1]) - len(amount)) + amount)
    return lines


def _indented(text: str, indent: str, width: int) -> list[str]:
    prefix = " " * len(indent)
    return [indent + part if index == 0 else prefix + part for index, part in enumerate(_wrap(text, width - len(indent)))]


def _detail_line(label: str, value: object, width: int) -> list[str]:
    """A ``Label: value`` line aligned to a 10-column value margin.

    Long values wrap under the value column, and long labels keep a single
    space before their value (or truncate safely on narrow paper).
    """
    prefix = f"{label}: "
    if len(prefix) < 10:
        prefix = prefix + " " * (10 - len(prefix))
    if len(prefix) > max(1, width - 2):
        prefix = prefix[: max(1, width - 2)].rstrip() + " "
    text = str(value if value is not None and str(value).strip() else "-").strip()
    parts = _wrap(text, max(1, width - len(prefix)))
    lines = [prefix + parts[0]]
    lines.extend(" " * len(prefix) + part for part in parts[1:])
    return lines


def _money(paisa: int, symbol: str) -> str:
    return format_money(int(paisa), symbol)


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------
def format_receipt(
    order: Order, settings: dict[str, str], symbol: str, *, is_reprint: bool = False
) -> str:
    """Render the customer receipt for a completed sale."""
    width = columns_for(settings)
    thin = "-" * width
    thick = "=" * width
    name = (settings.get("restaurant_name") or "ForgePOS Restaurant").strip()
    address = (settings.get("restaurant_address") or "").strip()
    phone = (settings.get("restaurant_phone") or "").strip()
    footer = (settings.get("receipt_footer") or "").strip()

    out: list[str] = [thick]
    out.extend(_center(part, width) for part in _wrap(name, width))
    if address:
        out.extend(_center(part, width) for part in _wrap(address, width))
    if phone:
        out.extend(_center(part, width) for part in _wrap(f"Tel: {phone}", width))
    out.append(thick)
    if is_reprint:
        out.append(_center("*** REPRINT ***", width))
        out.append(thin)
    out.extend(_detail_line("Invoice", order.invoice_no or order.display_ref, width))
    out.extend(_detail_line("Order", order.order_no or "-", width))
    out.extend(_detail_line("Date", order.completed_at or order.created_at, width))
    out.extend(_detail_line("Type", order.order_type_label, width))
    if order.table_name:
        out.extend(_detail_line("Table", order.table_name, width))
    out.extend(_detail_line("Customer", order.customer_display, width))
    if order.customer_phone:
        out.extend(_detail_line("Phone", order.customer_phone, width))
    if order.delivery_address:
        out.extend(_detail_line("Address", order.delivery_address, width))
    out.extend(_detail_line("Cashier", order.cashier_name or "-", width))
    out.append(thin)

    for item in order.items:
        out.extend(
            _item_line(
                f"{item.quantity} x {item.product_name}",
                _money(item.line_total_paisa, symbol),
                width,
            )
        )
        if item.quantity > 1:
            out.extend(
                _indented(
                    f"@ {_money(item.unit_price_paisa, symbol)} each", "    ", width
                )
            )
        if item.notes:
            out.extend(_indented(f"- {item.notes}", "    ", width))
    out.append(thin)

    out.extend(_item_line("Subtotal", _money(order.subtotal_paisa, symbol), width))
    if order.discount_paisa:
        out.extend(
            _item_line("Discount", "-" + _money(order.discount_paisa, symbol), width)
        )
    if order.delivery_charge_paisa:
        out.extend(
            _item_line(
                "Delivery Charge", _money(order.delivery_charge_paisa, symbol), width
            )
        )
    if order.tax_paisa:
        out.extend(_item_line("Tax", _money(order.tax_paisa, symbol), width))
    out.extend(_item_line("TOTAL", _money(order.total_paisa, symbol), width))

    if order.payments:
        out.append(thin)
        out.append("PAYMENT")
        for payment in order.payments:
            out.extend(
                _item_line(
                    payment.method_label, _money(payment.amount_paisa, symbol), width
                )
            )
            if payment.reference:
                out.extend(_indented(f"Ref: {payment.reference}", "    ", width))
            if payment.method == "cash" and payment.received_paisa is not None:
                out.extend(
                    _item_line(
                        "  Cash received",
                        _money(payment.received_paisa, symbol),
                        width,
                    )
                )
                out.extend(
                    _item_line("  Change", _money(payment.change_paisa, symbol), width)
                )
    if order.due_paisa:
        out.append(thin)
        out.extend(
            _item_line("Credit (Udhaar) due", _money(order.due_paisa, symbol), width)
        )
    if order.notes:
        out.append(thin)
        for part in _wrap(f"Note: {order.notes}", width):
            out.append(part)
    if footer:
        out.append(thick)
        out.extend(_center(part, width) for part in _wrap(footer, width))
    out.append(thick)
    return "\n".join(out).rstrip() + "\n"


def format_kitchen_slip(
    order: Order, settings: dict[str, str], symbol: str, *, is_reprint: bool = False
) -> str:
    """Render the kitchen slip for an order (prices only when enabled).

    Works for both saved open orders and completed sales; the time line shows
    when the order was completed, or when it was opened if it is still open.
    """
    width = columns_for(settings)
    thin = "-" * width
    thick = "=" * width
    show_prices = str(settings.get("kitchen_show_prices", "0")).strip() == "1"

    out: list[str] = [thick, _center("KITCHEN SLIP", width), thick]
    if is_reprint:
        out.append(_center("*** REPRINT ***", width))
        out.append(thin)
    out.extend(_detail_line("Order", order.order_no or order.display_ref, width))
    out.extend(_detail_line("Type", order.order_type_label, width))
    if order.table_name:
        out.extend(_detail_line("Table", order.table_name, width))
    out.extend(_detail_line("Time", order.completed_at or order.created_at, width))
    if order.customer_display and order.customer_display != "Walk-in Customer":
        out.extend(_detail_line("Guest", order.customer_display, width))
    out.append(thin)

    for item in order.items:
        label = f"{item.quantity} x {item.product_name}"
        if show_prices:
            out.extend(_item_line(label, _money(item.line_total_paisa, symbol), width))
            if item.quantity > 1:
                out.extend(
                    _indented(
                        f"@ {_money(item.unit_price_paisa, symbol)} each", "    ", width
                    )
                )
        else:
            wrapped = _wrap(label, width - 2)
            out.append("  " + wrapped[0])
            out.extend("    " + part for part in wrapped[1:])
        if item.notes:
            out.extend(_indented(f">> {item.notes}", "      ", width))
    out.append(thin)
    if order.notes:
        out.append("Order notes:")
        out.extend(_indented(order.notes, "  ", width))
        out.append(thin)
    out.append(_center("Please prepare immediately", width))
    return "\n".join(out).rstrip() + "\n"


def format_purchase_voucher(
    purchase: object, settings: dict[str, str], symbol: str, *, is_reprint: bool = False
) -> str:
    """Render a purchase voucher from a ``purchases.Purchase`` model."""
    width = columns_for(settings)
    thin = "-" * width
    thick = "=" * width
    name = (settings.get("restaurant_name") or "ForgePOS Restaurant").strip()

    out: list[str] = [thick]
    out.extend(_center(part, width) for part in _wrap(name, width))
    out.append(_center("PURCHASE VOUCHER", width))
    out.append(thick)
    if is_reprint:
        out.append(_center("*** REPRINT ***", width))
        out.append(thin)
    out.extend(_detail_line("Purchase", getattr(purchase, "purchase_no", ""), width))
    out.extend(
        _detail_line("Supplier", getattr(purchase, "supplier_name", "") or "-", width)
    )
    invoice_ref = str(getattr(purchase, "invoice_ref", "") or "")
    if invoice_ref:
        out.extend(_detail_line("Invoice Ref", invoice_ref, width))
    posted = getattr(purchase, "posted_at", None) or getattr(purchase, "created_at", "")
    out.extend(_detail_line("Date", posted, width))
    paid_from = str(getattr(purchase, "paid_from", "cash") or "cash")
    out.extend(
        _detail_line(
            "Paid Via", PAID_FROM_LABELS.get(paid_from, paid_from.title()), width
        )
    )
    status = str(getattr(purchase, "status", "posted"))
    out.extend(_detail_line("Status", "VOID" if status == "void" else "Posted", width))
    if status == "void":
        reason = str(getattr(purchase, "void_reason", "") or "")
        if reason:
            out.extend(_detail_line("Void reason", reason, width))
    out.append(thin)

    for item in getattr(purchase, "items", ()) or ():
        unit = str(getattr(item, "unit", "") or "").strip()
        quantity = item.quantity
        label = (
            f"{quantity} {unit} x {item.description}"
            if unit
            else f"{quantity} x {item.description}"
        )
        out.extend(_item_line(label, _money(item.line_total_paisa, symbol), width))
        if item.quantity > 1:
            out.extend(
                _indented(f"@ {_money(item.unit_cost_paisa, symbol)} each", "    ", width)
            )
    out.append(thin)
    out.extend(_item_line("Total", _money(purchase.total_paisa, symbol), width))
    out.extend(_item_line("Paid", _money(purchase.paid_paisa, symbol), width))
    due = int(getattr(purchase, "total_paisa", 0)) - int(getattr(purchase, "paid_paisa", 0))
    if due > 0:
        out.extend(_item_line("Balance Payable", _money(due, symbol), width))
    notes = str(getattr(purchase, "notes", "") or "")
    if notes:
        out.append(thin)
        for part in _wrap(f"Notes: {notes}", width):
            out.append(part)
    out.append(thick)
    return "\n".join(out).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Service models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PrintJob:
    id: int
    job_type: str
    printer_name: str
    copies: int
    is_reprint: bool
    status: str
    error: str
    order_id: int | None
    reference_type: str
    reference_id: int | None
    created_at: str
    title: str = ""
    text: str = ""

    @property
    def status_label(self) -> str:
        return PRINT_STATUS_LABELS.get(self.status, self.status.title())

    @property
    def job_type_label(self) -> str:
        return {
            "customer": "Customer receipt",
            "kitchen": "Kitchen slip",
            "purchase": "Purchase voucher",
            "report": "Report",
        }.get(self.job_type, self.job_type.title())


@dataclass(frozen=True)
class PrintOutcome:
    jobs: tuple[PrintJob, ...] = ()

    @property
    def printed(self) -> tuple[PrintJob, ...]:
        return tuple(job for job in self.jobs if job.status == "printed")

    @property
    def previews(self) -> tuple[PrintJob, ...]:
        return tuple(job for job in self.jobs if job.status == "preview")

    @property
    def failures(self) -> tuple[PrintJob, ...]:
        return tuple(job for job in self.jobs if job.status == "failed")

    @property
    def has_failures(self) -> bool:
        return bool(self.failures)

    def combined_text(self) -> str:
        return "\n\n".join(job.text for job in self.jobs if job.text)


def _actor_fields(actor: object) -> tuple[int | None, str | None]:
    return getattr(actor, "id", None), getattr(actor, "username", None)


GdiWriter = Callable[..., None]


class PrintService:
    def __init__(
        self,
        db: Database,
        audit: AuditRepository | None = None,
        settings: SettingsService | None = None,
        writer: Writer | None = None,
        gdi_writer: GdiWriter | None = None,
    ) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)
        self._settings = settings or SettingsService(db, self._audit)
        self._writer: Writer = writer or windows_raw_print
        self._gdi_writer: GdiWriter = gdi_writer or windows_gdi_print
        self._orders = OrderService(db, self._audit, self._settings)

    # ------------------------------------------------------------------ helpers
    def available_printers(self) -> list[str]:
        return list_windows_printers()

    def resolve_transport(self, printer_name: str, configured: str = "auto") -> str:
        """Return ``raw`` (ESC/POS) or ``gdi`` (Windows driver) for a printer."""
        option = str(configured or "auto").strip().lower()
        if option in ("raw", "gdi"):
            return option
        detected = detect_printer_transport(printer_name)
        return detected or "raw"

    def _symbol(self) -> str:
        return self._settings.get("currency_symbol") or "Rs."

    def _log_job(
        self,
        *,
        job_type: str,
        order_id: int | None,
        reference_type: str,
        reference_id: int | None,
        printer_name: str,
        copies: int,
        is_reprint: bool,
        status: str,
        error: str,
        actor: object,
        created_at: str,
    ) -> int:
        actor_id, _ = _actor_fields(actor)
        with closing(self._db.connect()) as conn:
            with conn:
                cursor = conn.execute(
                    """
                    INSERT INTO print_jobs
                        (order_id, job_type, reference_type, reference_id, printer_name,
                         copies, is_reprint, status, error, created_by, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        order_id,
                        job_type,
                        reference_type,
                        reference_id,
                        printer_name,
                        copies,
                        1 if is_reprint else 0,
                        status,
                        error[:500],
                        actor_id,
                        created_at,
                    ),
                )
                return int(cursor.lastrowid)

    def _dispatch(
        self,
        *,
        job_type: str,
        title: str,
        text: str,
        printer_name: str,
        copies: int,
        order_id: int | None,
        reference_type: str,
        reference_id: int | None,
        actor: object,
        is_reprint: bool,
        cut: bool,
        logo_path: str | os.PathLike[str] | None = None,
        receipt_width: str = "80",
        print_transport: str = "auto",
    ) -> PrintJob:
        printer = " ".join(str(printer_name or "").split())
        try:
            copies = max(1, min(int(copies or 1), 9))
        except (TypeError, ValueError):
            copies = 1
        status, error = "preview", ""
        if printer:
            try:
                transport = self.resolve_transport(printer, print_transport)
                if transport == "gdi":
                    self._gdi_writer(
                        printer,
                        text,
                        (title or "ForgePOS")[:100],
                        copies,
                        logo_path=logo_path,
                        receipt_width=str(receipt_width or "80"),
                    )
                else:
                    logo = build_logo_raster(logo_path) if logo_path else b""
                    data = build_escpos(text, cut=cut, logo=logo)
                    self._writer(printer, data, (title or "ForgePOS")[:60], copies)
                status = "printed"
            except Exception as exc:  # printer problems never propagate
                status = "failed"
                error = str(exc) or exc.__class__.__name__
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        job_id = self._log_job(
            job_type=job_type,
            order_id=order_id,
            reference_type=reference_type,
            reference_id=reference_id,
            printer_name=printer,
            copies=copies,
            is_reprint=is_reprint,
            status=status,
            error=error,
            actor=actor,
            created_at=created_at,
        )
        if status == "failed":
            actor_id, actor_name = _actor_fields(actor)
            self._audit.log(
                "print.failed",
                user_id=actor_id,
                username=actor_name,
                entity_type="print_job",
                entity_id=job_id,
                detail=f"type={job_type}, printer={printer}, error={error}",
            )
        return PrintJob(
            id=job_id,
            job_type=job_type,
            printer_name=printer,
            copies=copies,
            is_reprint=is_reprint,
            status=status,
            error=error,
            order_id=order_id,
            reference_type=reference_type,
            reference_id=reference_id,
            created_at=created_at,
            title=title,
            text=text,
        )

    # ------------------------------------------------------------------- orders
    def print_order(
        self,
        actor: object,
        order_id: int,
        *,
        mode: str | None = None,
        is_reprint: bool = False,
        copies: int = 1,
    ) -> PrintOutcome:
        """Print a completed sale's receipt and/or kitchen slip.

        A first print needs ``pos.use``; a reprint needs ``sales.view``.
        ``mode`` defaults to the ``print_mode`` setting (customer/kitchen/both).
        """
        require_permission(actor, "sales.view" if is_reprint else "pos.use")
        order = self._orders.get_order(order_id)
        if order.status != "completed":
            raise ForgeError("Only completed sales can be printed.")

        settings = self._settings.get_all()
        chosen = str(mode if mode is not None else settings.get("print_mode", "both")).strip().lower()
        if chosen not in PRINT_MODES:
            raise ForgeError("Print mode must be customer, kitchen or both.")
        symbol = settings.get("currency_symbol") or "Rs."
        reference = order.invoice_no or order.order_no or f"Sale {order.id}"
        prefix = "Reprint " if is_reprint else ""
        jobs: list[PrintJob] = []

        if chosen in ("customer", "both"):
            text = format_receipt(order, settings, symbol, is_reprint=is_reprint)
            jobs.append(
                self._dispatch(
                    job_type="customer",
                    title=f"{prefix}Receipt {reference}",
                    text=text,
                    printer_name=str(settings.get("receipt_printer", "")),
                    copies=copies,
                    order_id=order.id,
                    reference_type="order",
                    reference_id=order.id,
                    actor=actor,
                    is_reprint=is_reprint,
                    cut=True,
                    logo_path=stored_logo_path(settings),
                    receipt_width=str(settings.get("receipt_width", "80")),
                    print_transport=str(settings.get("print_transport", "auto")),
                )
            )
        if chosen in ("kitchen", "both"):
            text = format_kitchen_slip(order, settings, symbol, is_reprint=is_reprint)
            jobs.append(
                self._dispatch(
                    job_type="kitchen",
                    title=f"{prefix}Kitchen {order.order_no or reference}",
                    text=text,
                    printer_name=str(settings.get("kitchen_printer", "")),
                    copies=copies,
                    order_id=order.id,
                    reference_type="order",
                    reference_id=order.id,
                    actor=actor,
                    is_reprint=is_reprint,
                    cut=True,
                    receipt_width=str(settings.get("receipt_width", "80")),
                    print_transport=str(settings.get("print_transport", "auto")),
                )
            )
        return PrintOutcome(tuple(jobs))

    def print_kitchen_slip(
        self,
        actor: object,
        order_id: int,
        *,
        is_reprint: bool = False,
        copies: int = 1,
    ) -> PrintJob:
        """Send a kitchen slip for a saved (open or completed) order to the kitchen.

        Used right after saving a dine-in order to send it to the kitchen before
        payment. A first print needs ``pos.use``; a reprint needs ``sales.view``.
        Cancelled orders cannot be printed.
        """
        require_permission(actor, "sales.view" if is_reprint else "pos.use")
        order = self._orders.get_order(order_id)
        if order.status == "cancelled":
            raise ForgeError("Cancelled orders cannot be sent to the kitchen.")
        settings = self._settings.get_all()
        symbol = settings.get("currency_symbol") or "Rs."
        reference = order.order_no or order.invoice_no or f"Order {order.id}"
        text = format_kitchen_slip(order, settings, symbol, is_reprint=is_reprint)
        prefix = "Reprint " if is_reprint else ""
        return self._dispatch(
            job_type="kitchen",
            title=f"{prefix}Kitchen {reference}",
            text=text,
            printer_name=str(settings.get("kitchen_printer", "")),
            copies=copies,
            order_id=order.id,
            reference_type="order",
            reference_id=order.id,
            actor=actor,
            is_reprint=is_reprint,
            cut=True,
            receipt_width=str(settings.get("receipt_width", "80")),
            print_transport=str(settings.get("print_transport", "auto")),
        )

    # ----------------------------------------------------------------- purchases
    def print_purchase(self, actor: object, purchase_id: int, *, is_reprint: bool = False) -> PrintJob:
        """Print a purchase voucher to the receipt printer (or preview)."""
        require_permission(actor, "purchases.manage")
        from forgepos.modules.purchases import PurchaseService  # local import avoids a cycle

        purchase = PurchaseService(self._db, self._audit).get_purchase(purchase_id)
        settings = self._settings.get_all()
        text = format_purchase_voucher(
            purchase, settings, settings.get("currency_symbol") or "Rs.", is_reprint=is_reprint
        )
        prefix = "Reprint " if is_reprint else ""
        return self._dispatch(
            job_type="purchase",
            title=f"{prefix}Purchase {purchase.purchase_no}",
            text=text,
            printer_name=str(settings.get("receipt_printer", "")),
            copies=1,
            order_id=None,
            reference_type="purchase",
            reference_id=purchase.id,
            actor=actor,
            is_reprint=is_reprint,
            cut=True,
            receipt_width=str(settings.get("receipt_width", "80")),
            print_transport=str(settings.get("print_transport", "auto")),
        )

    # -------------------------------------------------------------------- reports
    def print_report(self, actor: object, title: str, text: str) -> PrintJob:
        """Print a report to the receipt printer (or keep it as a preview)."""
        require_permission(actor, "reports.view")
        settings = self._settings.get_all()
        clean_title = " ".join(str(title or "Report").split()) or "Report"
        body = str(text or "").rstrip() + "\n"
        return self._dispatch(
            job_type="report",
            title=clean_title[:60],
            text=body,
            printer_name=str(settings.get("receipt_printer", "")),
            copies=1,
            order_id=None,
            reference_type="report",
            reference_id=None,
            actor=actor,
            is_reprint=False,
            cut=True,
            receipt_width=str(settings.get("receipt_width", "80")),
            print_transport=str(settings.get("print_transport", "auto")),
        )

    def print_test_page(self, actor: object, printer_name: str) -> PrintJob:
        """Print a short test slip to ``printer_name``. Requires ``settings.manage``."""
        require_permission(actor, "settings.manage")
        printer = " ".join(str(printer_name or "").split())
        if not printer:
            raise ForgeError("Enter or select a printer name to test.")
        settings = self._settings.get_all()
        width = columns_for(settings)
        thin = "-" * width
        thick = "=" * width
        transport = self.resolve_transport(
            printer, str(settings.get("print_transport", "auto"))
        )
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lines = [thick, _center("ForgePOS", width), _center("Printer Test Page", width), thick]
        lines.extend(_detail_line("Printer", printer, width))
        lines.extend(
            _detail_line(
                "Method",
                "Windows printer driver" if transport == "gdi" else "Thermal ESC/POS",
                width,
            )
        )
        lines.extend(_detail_line("Date", now, width))
        lines.extend(
            [
                thin,
                _center("If you can read this,", width),
                _center("receipts will print here.", width),
                thick,
            ]
        )
        return self._dispatch(
            job_type="report",
            title="Printer Test Page",
            text="\n".join(lines) + "\n",
            printer_name=printer,
            copies=1,
            order_id=None,
            reference_type="test",
            reference_id=None,
            actor=actor,
            is_reprint=False,
            cut=True,
            receipt_width=str(settings.get("receipt_width", "80")),
            print_transport=str(settings.get("print_transport", "auto")),
        )

    # -------------------------------------------------------------------- history
    def list_jobs(self, *, order_id: int | None = None, limit: int = 50) -> list[PrintJob]:
        limit = max(1, min(int(limit), 500))
        sql = "SELECT * FROM print_jobs"
        params: list[object] = []
        if order_id is not None:
            sql += " WHERE order_id = ?"
            params.append(int(order_id))
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with closing(self._db.connect()) as conn:
            rows: list[Row] = conn.execute(sql, params).fetchall()
        return [self._job_from_row(row) for row in rows]

    @staticmethod
    def _job_from_row(row: Row) -> PrintJob:
        return PrintJob(
            id=int(row["id"]),
            job_type=str(row["job_type"]),
            printer_name=str(row["printer_name"]),
            copies=int(row["copies"]),
            is_reprint=bool(row["is_reprint"]),
            status=str(row["status"]),
            error=str(row["error"]),
            order_id=int(row["order_id"]) if row["order_id"] is not None else None,
            reference_type=str(row["reference_type"]),
            reference_id=int(row["reference_id"]) if row["reference_id"] is not None else None,
            created_at=str(row["created_at"]),
        )
