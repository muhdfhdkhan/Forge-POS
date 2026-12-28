"""Receipts, kitchen slips, purchase vouchers and report printing.

How printing works:

* Templates render plain text for 80 mm (48 columns) or 58 mm (32 columns)
  thermal printers straight from the saved sale/settings, so a reprint always
  shows the recorded snapshot.
* ``build_escpos`` wraps the text in ESC/POS commands (initialise, optional
  cut). Printers that use a different command set can still print the text.
* On Windows the bytes are spooled RAW to the named printer through
  ``winspool.drv`` (pywin32 is not required). When no printer name is
  configured the job is recorded as ``preview`` and the rendered text is
  returned for on-screen preview.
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


def windows_raw_print(printer_name: str, data: bytes, title: str = "ForgePOS", copies: int = 1) -> None:
    """Send raw printer bytes to a Windows printer queue. Raises ForgeError."""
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
                try:
                    if not winspool.StartPagePrinter(handle):
                        raise ForgeError(
                            f"Could not start a page on '{name}' "
                            f"(Windows error {ctypes.get_last_error()})."
                        )
                    written = wintypes.DWORD(0)
                    buffer = ctypes.create_string_buffer(data, len(data))
                    ok = winspool.WritePrinter(
                        handle, buffer, len(data), ctypes.byref(written)
                    )
                    if not ok or written.value != len(data):
                        raise ForgeError(
                            f"The printer '{name}' did not accept the whole job "
                            f"(Windows error {ctypes.get_last_error()})."
                        )
                finally:
                    winspool.EndPagePrinter(handle)
                    winspool.EndDocPrinter(handle)
        finally:
            winspool.ClosePrinter(handle)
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


def build_escpos(text: str, *, cut: bool = True, logo: bytes = b"") -> bytes:
    """Wrap rendered text in ESC/POS commands (init, optional logo, CP437 text, feed, cut)."""
    body = str(text).replace("\r\n", "\n").replace("\r", "\n")
    if not body.endswith("\n"):
        body += "\n"
    data = _ESC_INIT + (logo or b"") + body.encode("cp437", errors="replace") + _ESC_FEED
    if cut:
        data += _ESC_CUT
    return data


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

    out: list[str] = [_center(name, width)]
    if address:
        out.extend(_center(part, width) for part in _wrap(address, width))
    if phone:
        out.append(_center(f"Tel: {phone}", width))
    out.append(thick)
    if is_reprint:
        out.append(_center("*** REPRINT ***", width))
        out.append(thin)
    out.append(f"Invoice: {order.invoice_no or order.display_ref}")
    out.append(f"Order:   {order.order_no or '-'}")
    out.append(f"Date:    {order.completed_at or order.created_at}")
    out.append(f"Type:    {order.order_type_label}")
    if order.table_name:
        out.append(f"Table:   {order.table_name}")
    out.append(f"Customer: {order.customer_display}")
    if order.customer_phone:
        out.append(f"Phone:   {order.customer_phone}")
    if order.delivery_address:
        out.append("Address:")
        out.extend(_indented(order.delivery_address, "  ", width))
    out.append(f"Cashier: {order.cashier_name or '-'}")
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
                        "Cash received", _money(payment.received_paisa, symbol), width
                    )
                )
                out.extend(
                    _item_line("Change", _money(payment.change_paisa, symbol), width)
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
    out.append(f"Order: {order.order_no or order.display_ref}")
    type_line = f"Type:  {order.order_type_label}"
    if order.table_name:
        type_line += f"  Table: {order.table_name}"
    out.append(type_line)
    out.append(f"Time:  {order.completed_at or order.created_at}")
    if order.customer_display and order.customer_display != "Walk-in Customer":
        out.append(f"Guest: {order.customer_display}")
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

    out: list[str] = [_center(name, width), _center("PURCHASE VOUCHER", width), thick]
    if is_reprint:
        out.append(_center("*** REPRINT ***", width))
        out.append(thin)
    out.append(f"Purchase: {getattr(purchase, 'purchase_no', '')}")
    out.append(f"Supplier: {getattr(purchase, 'supplier_name', '')}")
    invoice_ref = str(getattr(purchase, "invoice_ref", "") or "")
    if invoice_ref:
        out.append(f"Invoice Ref: {invoice_ref}")
    posted = getattr(purchase, "posted_at", None) or getattr(purchase, "created_at", "")
    out.append(f"Date:    {posted}")
    paid_from = str(getattr(purchase, "paid_from", "cash") or "cash")
    out.append(f"Paid Via: {PAID_FROM_LABELS.get(paid_from, paid_from.title())}")
    status = str(getattr(purchase, "status", "posted"))
    out.append(f"Status:  {'VOID' if status == 'void' else 'Posted'}")
    if status == "void":
        reason = str(getattr(purchase, "void_reason", "") or "")
        if reason:
            for part in _wrap(f"Void reason: {reason}", width):
                out.append(part)
    out.append(thin)

    for item in getattr(purchase, "items", ()) or ():
        unit = str(getattr(item, "unit", "") or "")
        label = f"{item.quantity} {unit} x {item.description}".replace("  ", " ")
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


class PrintService:
    def __init__(
        self,
        db: Database,
        audit: AuditRepository | None = None,
        settings: SettingsService | None = None,
        writer: Writer | None = None,
    ) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)
        self._settings = settings or SettingsService(db, self._audit)
        self._writer: Writer = writer or windows_raw_print
        self._orders = OrderService(db, self._audit, self._settings)

    # ------------------------------------------------------------------ helpers
    def available_printers(self) -> list[str]:
        return list_windows_printers()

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
    ) -> PrintJob:
        printer = " ".join(str(printer_name or "").split())
        try:
            copies = max(1, min(int(copies or 1), 9))
        except (TypeError, ValueError):
            copies = 1
        status, error = "preview", ""
        if printer:
            logo = build_logo_raster(logo_path) if logo_path else b""
            data = build_escpos(text, cut=cut, logo=logo)
            try:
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
        )

    # -------------------------------------------------------------------- reports
    def print_report(self, actor: object, title: str, text: str) -> PrintJob:
        """Print a report to the receipt printer (or keep it as a preview)."""
        require_permission(actor, "reports.view")
        clean_title = " ".join(str(title or "Report").split()) or "Report"
        body = str(text or "").rstrip() + "\n"
        return self._dispatch(
            job_type="report",
            title=clean_title[:60],
            text=body,
            printer_name=str(self._settings.get_all().get("receipt_printer", "")),
            copies=1,
            order_id=None,
            reference_type="report",
            reference_id=None,
            actor=actor,
            is_reprint=False,
            cut=True,
        )

    def print_test_page(self, actor: object, printer_name: str) -> PrintJob:
        """Print a short test slip to ``printer_name``. Requires ``settings.manage``."""
        require_permission(actor, "settings.manage")
        printer = " ".join(str(printer_name or "").split())
        if not printer:
            raise ForgeError("Enter or select a printer name to test.")
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lines = [
            "=" * 32,
            _center("ForgePOS", 32),
            _center("Printer Test Page", 32),
            "=" * 32,
            f"Printer: {printer}",
            f"Date:    {now}",
            "-" * 32,
            _center("If you can read this,", 32),
            _center("receipts will print here.", 32),
            "=" * 32,
        ]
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
