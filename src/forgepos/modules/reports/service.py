"""Sales, purchase, stock, udhaar, expense and register reports with exports.

Every report is built from recorded transactions only (never from cached
totals), so historical reports stay accurate while the register is closed.
Each report returns a :class:`ReportResult` that can be rendered as plain text
for the screen or a thermal printer, or exported to CSV, PDF or Excel.

All report methods require the ``reports.view`` permission. Exports are
audited as ``report.exported``.
"""

from __future__ import annotations

import csv
import io
import textwrap
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from sqlite3 import Row
from typing import Iterable
from xml.sax.saxutils import escape as _xml_escape

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.core.money import format_amount, format_money
from forgepos.modules.auth.permissions import require_permission
from forgepos.modules.expenses import EXPENSE_CATEGORIES, EXPENSE_PAID_FROM_LABELS
from forgepos.modules.settings import SettingsService

ORDER_TYPE_LABELS: dict[str, str] = {
    "takeaway": "Takeaway",
    "delivery": "Delivery",
    "dine_in": "Dine-in",
}
PAYMENT_METHOD_LABELS: dict[str, str] = {
    "cash": "Cash",
    "card": "Card",
    "bank": "Bank Transfer",
    "credit": "Credit (Udhaar)",
}
PAID_FROM_LABELS: dict[str, str] = {
    "cash": "Cash",
    "bank": "Bank",
    "credit": "Supplier Credit (Payable)",
}
PURCHASE_STATUS_LABELS: dict[str, str] = {"posted": "Posted", "void": "Void"}
CUSTOMER_ENTRY_LABELS: dict[str, str] = {
    "opening": "Opening balance",
    "credit_sale": "Credit sale",
    "payment": "Payment received",
    "adjustment": "Adjustment",
    "reopen": "Sale reopened",
}
EMPLOYEE_ENTRY_LABELS: dict[str, str] = {
    "advance": "Advance paid",
    "repayment": "Repayment received",
    "adjustment": "Adjustment",
}
ROLE_LABELS: dict[str, str] = {
    "admin": "Administrator",
    "manager": "Manager",
    "cashier": "Cashier",
    "kitchen": "Kitchen Staff",
    "accountant": "Accountant",
}
MOVEMENT_REASON_LABELS: dict[str, str] = {
    "opening": "Opening",
    "sale": "Sale",
    "purchase": "Purchase",
    "adjustment": "Adjustment",
}
SHIFT_STATUS_LABELS: dict[str, str] = {
    "open": "Open",
    "closed": "Closed",
    "auto_closed": "Auto-closed",
}
LOW_STOCK_THRESHOLD = 5


# --------------------------------------------------------------------- models
@dataclass(frozen=True)
class ReportColumn:
    """One report column. ``kind`` controls formatting and alignment."""

    key: str
    label: str
    kind: str = "text"  # text | money | int | percent
    align: str = ""  # "" = automatic by kind


@dataclass(frozen=True)
class ReportDefinition:
    """Describes a report for menus and filter forms."""

    key: str
    label: str
    description: str
    date_mode: str = "range"  # range | none
    requires: str = ""  # "" | customer | employee
    filters: tuple[str, ...] = ()


REPORT_DEFINITIONS: tuple[ReportDefinition, ...] = (
    ReportDefinition(
        "daily_sales",
        "Daily Sales Summary",
        "Day-by-day sales totals with payment method breakdown.",
        filters=("order_type", "user_id", "customer_id", "payment_method"),
    ),
    ReportDefinition(
        "sales_by_order_type",
        "Sales by Order Type",
        "Takeaway, delivery and dine-in sales comparison.",
        filters=("user_id", "customer_id", "payment_method"),
    ),
    ReportDefinition(
        "sales_by_product",
        "Sales by Product",
        "Quantity sold, gross sales, share and estimated margin per product.",
        filters=(
            "order_type",
            "user_id",
            "customer_id",
            "payment_method",
            "category_id",
            "product_id",
        ),
    ),
    ReportDefinition(
        "sales_by_category",
        "Sales by Category",
        "Quantity and gross sales grouped by product category.",
        filters=("order_type", "user_id", "customer_id", "payment_method", "category_id"),
    ),
    ReportDefinition(
        "sales_by_cashier",
        "Sales by Cashier",
        "Orders taken and net sales per staff account.",
        filters=("order_type", "customer_id", "payment_method"),
    ),
    ReportDefinition(
        "payment_methods",
        "Payment Method Summary",
        "Amount collected through each payment method.",
        filters=("order_type", "user_id", "customer_id", "payment_method"),
    ),
    ReportDefinition(
        "discounts",
        "Discount Report",
        "Completed sales that received a discount.",
        filters=("order_type", "user_id", "customer_id", "payment_method"),
    ),
    ReportDefinition(
        "voided_sales",
        "Voided / Cancelled Sales",
        "Voided completed sales and cancelled open orders with reasons.",
        filters=("order_type", "user_id"),
    ),
    ReportDefinition(
        "purchases",
        "Purchase Summary",
        "Purchases recorded in the period with paid and payable amounts.",
        filters=("supplier_id", "include_void"),
    ),
    ReportDefinition(
        "purchase_items",
        "Purchase Detail (Items)",
        "Line items from posted purchases in the period.",
        filters=("supplier_id", "product_id"),
    ),
    ReportDefinition(
        "supplier_balances",
        "Supplier Balances",
        "Amounts payable to suppliers from posted purchases.",
        date_mode="none",
    ),
    ReportDefinition(
        "stock_on_hand",
        "Stock on Hand",
        "Current stock quantity and selling value for every product.",
        date_mode="none",
        filters=("category_id", "threshold"),
    ),
    ReportDefinition(
        "stock_movements",
        "Stock Movements",
        "Inventory ledger entries for the period.",
        filters=("product_id", "category_id"),
    ),
    ReportDefinition(
        "low_stock",
        "Low Stock",
        "Active products at or below the reorder threshold.",
        date_mode="none",
        filters=("category_id", "threshold"),
    ),
    ReportDefinition(
        "customer_balances",
        "Customer Outstanding Credit",
        "Customers with an outstanding udhaar balance.",
        date_mode="none",
        filters=("only_with_balance",),
    ),
    ReportDefinition(
        "customer_ledger",
        "Customer Ledger",
        "Credit sales, payments and adjustments for one customer.",
        requires="customer",
    ),
    ReportDefinition(
        "employee_advances",
        "Employee Advances",
        "Outstanding advance balances for staff accounts.",
        date_mode="none",
        filters=("only_with_balance",),
    ),
    ReportDefinition(
        "employee_ledger",
        "Employee Advance Ledger",
        "Advances, repayments and adjustments for one employee.",
        requires="employee",
    ),
    ReportDefinition(
        "profit_loss",
        "Profit & Loss",
        "Sales revenue, estimated cost of goods sold, operating expenses and net profit for the period.",
    ),
    ReportDefinition(
        "expenses",
        "Expense Summary",
        "Recorded business expenses for the period.",
        filters=("expense_category", "expense_paid_from"),
    ),
    ReportDefinition(
        "shifts",
        "Register Shifts & Variance",
        "Register opening, expected and counted cash with differences.",
    ),
)
REPORT_BY_KEY: dict[str, ReportDefinition] = {item.key: item for item in REPORT_DEFINITIONS}


def _column_align(column: ReportColumn) -> str:
    if column.align in ("left", "right", "center"):
        return column.align
    return "right" if column.kind in ("money", "int", "percent") else "left"


def _truncate(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= 2:
        return text[:width]
    return text[: width - 2] + ".."


def _align_text(text: str, width: int, align: str) -> str:
    if align == "right":
        return text.rjust(width)
    if align == "center":
        return text.center(width)
    return text.ljust(width)


def _table_natural_width(
    columns: tuple[ReportColumn, ...],
    formatted_rows: list[list[str]],
    width: int,
) -> int:
    gap = 2 if width >= 70 else 1
    total = gap * (len(columns) - 1)
    for idx, col in enumerate(columns):
        longest = len(col.label)
        for row in formatted_rows:
            longest = max(longest, len(row[idx]))
        total += longest
    return total


def _render_cards(
    columns: tuple[ReportColumn, ...],
    formatted_rows: list[list[str]],
    width: int,
) -> list[str]:
    lines: list[str] = []
    for index, row in enumerate(formatted_rows):
        if index:
            lines.append("")
        start = 0
        if columns and columns[0].kind == "text":
            lines.append(_truncate(row[0], width))
            start = 1
        for col_index in range(start, len(columns)):
            text = f"{columns[col_index].label}: {row[col_index]}"
            wrapped = textwrap.wrap(text, width=max(8, width - 2)) or [""]
            for part in wrapped:
                lines.append("  " + part)
    return lines


def _render_table(
    columns: tuple[ReportColumn, ...],
    formatted_rows: list[list[str]],
    width: int,
) -> list[str]:
    if not columns:
        return []
    gap = 2 if width >= 70 else 1
    min_widths = {"text": 3, "int": 2, "money": 5, "percent": 4}
    minimums = [min_widths.get(col.kind, 3) for col in columns]
    widths: list[int] = []
    for idx, col in enumerate(columns):
        longest = len(col.label)
        for row in formatted_rows:
            longest = max(longest, len(row[idx]))
        widths.append(max(longest, minimums[idx]))

    def total_width() -> int:
        return sum(widths) + gap * (len(columns) - 1)

    # Shrink the widest columns first, keeping each at its minimum.
    while total_width() > width:
        candidates = [
            (widths[i] - minimums[i], i)
            for i in range(len(columns))
            if widths[i] > minimums[i]
        ]
        if not candidates:
            break
        _, idx = max(candidates)
        widths[idx] -= 1
    # If the report still does not fit, allow columns below their minimum.
    while total_width() > width:
        candidates = [(widths[i], i) for i in range(len(columns)) if widths[i] > 1]
        if not candidates:
            break
        _, idx = max(candidates)
        widths[idx] -= 1

    aligns = [_column_align(col) for col in columns]
    lines: list[str] = []
    header_cells = [
        _align_text(_truncate(col.label, widths[i]), widths[i], aligns[i])
        for i, col in enumerate(columns)
    ]
    lines.append((" " * gap).join(header_cells).rstrip())
    lines.append("-" * min(width, max(total_width(), 1)))
    for row in formatted_rows:
        cells = [
            _align_text(_truncate(row[i], widths[i]), widths[i], aligns[i])
            for i in range(len(columns))
        ]
        lines.append((" " * gap).join(cells).rstrip())
    return lines


@dataclass(frozen=True)
class ReportResult:
    """A generated report ready for preview, printing or export."""

    key: str
    title: str
    generated_at: str
    filters: tuple[tuple[str, str], ...]
    columns: tuple[ReportColumn, ...]
    rows: tuple[dict[str, object], ...]
    summary: tuple[tuple[str, str], ...] = ()
    notes: tuple[str, ...] = ()
    symbol: str = "Rs."
    restaurant_name: str = ""

    # ------------------------------------------------------------- formatting
    def format_cell(self, column: ReportColumn, value: object) -> str:
        if value is None:
            return "-"
        if column.kind == "money":
            return format_money(int(value), self.symbol)
        if column.kind == "int":
            return str(int(value))
        if column.kind == "percent":
            return f"{float(value):.1f}%"
        return str(value)

    def _csv_cell(self, column: ReportColumn, value: object) -> str:
        if value is None:
            return ""
        if column.kind == "money":
            return format_amount(int(value)).replace(",", "")
        if column.kind == "int":
            return str(int(value))
        if column.kind == "percent":
            return f"{float(value):.1f}"
        return str(value)

    def display_rows(self) -> list[list[str]]:
        return [
            [self.format_cell(col, row.get(col.key)) for col in self.columns]
            for row in self.rows
        ]

    # ------------------------------------------------------------------- text
    def to_text(self, width: int = 96) -> str:
        width = max(32, int(width))
        lines: list[str] = []
        if self.restaurant_name:
            lines.append(self.restaurant_name)
        lines.append(self.title)
        lines.append(f"Generated: {self.generated_at}")
        for label, value in self.filters:
            lines.append(f"{label}: {value}")
        lines.append("=" * width)
        if self.rows:
            formatted = self.display_rows()
            if _table_natural_width(self.columns, formatted, width) > width:
                lines.extend(_render_cards(self.columns, formatted, width))
            else:
                lines.extend(_render_table(self.columns, formatted, width))
        else:
            lines.append("No records found for the selected filters.")
        lines.append("-" * width)
        for label, value in self.summary:
            lines.append(f"{label}: {value}")
        if self.notes:
            lines.append("")
            for note in self.notes:
                lines.append(f"Note: {note}")
        return "\n".join(lines) + "\n"

    # -------------------------------------------------------------------- csv
    def to_csv_text(self) -> str:
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow([col.label for col in self.columns])
        for row in self.rows:
            writer.writerow([self._csv_cell(col, row.get(col.key)) for col in self.columns])
        if self.summary:
            writer.writerow([])
            for label, value in self.summary:
                writer.writerow([label, value])
        return buffer.getvalue()

    def write_csv(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8-sig", newline="") as handle:
            handle.write(self.to_csv_text())
        return target

    # -------------------------------------------------------------------- pdf
    def write_pdf(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
            from reportlab.lib.units import mm
            from reportlab.platypus import (
                Paragraph,
                SimpleDocTemplate,
                Spacer,
                Table,
                TableStyle,
            )
        except Exception as exc:  # pragma: no cover - dependency guard
            raise ForgeError(
                "PDF export needs the reportlab package. Install it with: pip install reportlab"
            ) from exc

        pagesize = landscape(A4) if len(self.columns) > 5 else A4
        doc = SimpleDocTemplate(
            str(target),
            pagesize=pagesize,
            leftMargin=12 * mm,
            rightMargin=12 * mm,
            topMargin=12 * mm,
            bottomMargin=12 * mm,
            title=self.title,
            author=self.restaurant_name or "ForgePOS",
        )
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            "ReportTitle",
            parent=styles["Title"],
            fontSize=15,
            leading=19,
            alignment=0,
            spaceAfter=4,
        )
        meta_style = ParagraphStyle(
            "ReportMeta",
            parent=styles["Normal"],
            fontSize=8.5,
            leading=11,
            textColor=colors.HexColor("#444444"),
        )
        story: list[object] = []
        if self.restaurant_name:
            story.append(
                Paragraph(
                    _xml_escape(self.restaurant_name),
                    ParagraphStyle(
                        "ReportRestaurant",
                        parent=styles["Normal"],
                        fontSize=10,
                        leading=12,
                        textColor=colors.HexColor("#555555"),
                    ),
                )
            )
        story.append(Paragraph(_xml_escape(self.title), title_style))
        story.append(Paragraph(_xml_escape(f"Generated: {self.generated_at}"), meta_style))
        for label, value in self.filters:
            story.append(Paragraph(_xml_escape(f"{label}: {value}"), meta_style))
        story.append(Spacer(1, 6))

        display = self.display_rows()
        if not display:
            story.append(
                Paragraph("No records found for the selected filters.", meta_style)
            )
        else:
            available = pagesize[0] - 24 * mm
            header = [col.label for col in self.columns]
            natural: list[float] = []
            for idx, col in enumerate(self.columns):
                longest = max([len(header[idx])] + [len(row[idx]) for row in display])
                natural.append(max(longest * 5.0 + 8, 28.0))
            total = sum(natural)
            if total > available:
                scale = available / total
                widths = [max(width * scale, 24.0) for width in natural]
                if sum(widths) > available:
                    widths = [width * (available / sum(widths)) for width in widths]
            else:
                widths = natural

            def fit(text: str, cell_width: float) -> str:
                max_chars = max(1, int((cell_width - 4) / 5.0))
                return _truncate(text, max_chars)

            table_data = [header] + [
                [fit(cell, widths[i]) for i, cell in enumerate(row)] for row in display
            ]
            table = Table(table_data, colWidths=widths, repeatRows=1)
            table_style = [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F2937")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#CBD5E1")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ]
            for row_idx in range(1, len(table_data)):
                if row_idx % 2 == 0:
                    table_style.append(
                        ("BACKGROUND", (0, row_idx), (-1, row_idx), colors.HexColor("#F1F5F9"))
                    )
            for col_idx, col in enumerate(self.columns):
                align = _column_align(col)
                if align in ("right", "center"):
                    table_style.append(
                        ("ALIGN", (col_idx, 0), (col_idx, -1), align.upper())
                    )
            table.setStyle(TableStyle(table_style))
            story.append(table)

        if self.summary:
            story.append(Spacer(1, 8))
            for label, value in self.summary:
                story.append(
                    Paragraph(
                        f"<b>{_xml_escape(label)}:</b> {_xml_escape(value)}", meta_style
                    )
                )
        if self.notes:
            story.append(Spacer(1, 6))
            for note in self.notes:
                story.append(Paragraph(_xml_escape(f"Note: {note}"), meta_style))
        doc.build(story)
        return target

    # ------------------------------------------------------------------ excel
    def write_xlsx(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Alignment, Font, PatternFill
            from openpyxl.utils import get_column_letter
        except Exception as exc:  # pragma: no cover - dependency guard
            raise ForgeError(
                "Excel export needs the openpyxl package. Install it with: pip install openpyxl"
            ) from exc

        workbook = Workbook()
        sheet = workbook.active
        safe_title = "".join(
            ch for ch in self.title if ch not in "[]:*?/\\"
        )[:31].strip() or "Report"
        sheet.title = safe_title
        sheet["A1"] = self.title
        sheet["A1"].font = Font(bold=True, size=14)
        row_idx = 2
        sheet.cell(row=row_idx, column=1, value=f"Generated: {self.generated_at}")
        row_idx += 1
        for label, value in self.filters:
            sheet.cell(row=row_idx, column=1, value=f"{label}: {value}")
            row_idx += 1
        row_idx += 1
        header_row = row_idx
        for col_idx, col in enumerate(self.columns, start=1):
            cell = sheet.cell(row=header_row, column=col_idx, value=col.label)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F2937")
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for offset, row in enumerate(self.rows, start=1):
            for col_idx, col in enumerate(self.columns, start=1):
                value = row.get(col.key)
                cell = sheet.cell(row=header_row + offset, column=col_idx)
                if value is None:
                    cell.value = ""
                elif col.kind == "money":
                    cell.value = int(value) / 100
                    cell.number_format = "#,##0.00"
                elif col.kind == "int":
                    cell.value = int(value)
                    cell.number_format = "#,##0"
                elif col.kind == "percent":
                    cell.value = float(value)
                    cell.number_format = '0.0"%"'
                else:
                    cell.value = str(value)
                align = _column_align(col)
                if align in ("right", "center"):
                    cell.alignment = Alignment(horizontal=align)
        last_data_row = header_row + len(self.rows)
        if self.rows:
            sheet.auto_filter.ref = (
                f"A{header_row}:{get_column_letter(len(self.columns))}{last_data_row}"
            )
        sheet.freeze_panes = sheet.cell(row=header_row + 1, column=1)
        for col_idx, col in enumerate(self.columns, start=1):
            longest = len(col.label)
            for row in self.rows:
                longest = max(longest, len(self.format_cell(col, row.get(col.key))))
            sheet.column_dimensions[get_column_letter(col_idx)].width = min(
                max(longest + 2, 10), 45
            )
        row_idx = last_data_row + 2
        for label, value in self.summary:
            sheet.cell(row=row_idx, column=1, value=label).font = Font(bold=True)
            sheet.cell(row=row_idx, column=2, value=value)
            row_idx += 1
        if self.notes:
            row_idx += 1
            for note in self.notes:
                sheet.cell(row=row_idx, column=1, value=f"Note: {note}")
                row_idx += 1
        workbook.save(str(target))
        return target

    def write(self, path: str | Path) -> Path:
        target = Path(path)
        suffix = target.suffix.lower()
        if suffix == ".csv":
            return self.write_csv(target)
        if suffix == ".pdf":
            return self.write_pdf(target)
        if suffix == ".xlsx":
            return self.write_xlsx(target)
        raise ForgeError("Choose a .csv, .pdf or .xlsx file to export the report.")


# ------------------------------------------------------------------- helpers
def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _validate_date(value: object, label: str) -> str | None:
    text = _text(value)
    if not text:
        return None
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise ForgeError(f"{label} must use the YYYY-MM-DD format.") from exc
    return text


def _validate_range(date_from: object, date_to: object) -> tuple[str | None, str | None]:
    start = _validate_date(date_from, "From date")
    end = _validate_date(date_to, "To date")
    if start and end and start > end:
        raise ForgeError("From date cannot be after To date.")
    return start, end


def _optional_id(value: object, message: str) -> int | None:
    if value in (None, "", 0, "0"):
        return None
    if isinstance(value, bool):
        raise ForgeError(message)
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ForgeError(message) from exc
    if number <= 0:
        raise ForgeError(message)
    return number


def _threshold(value: object, default: int = LOW_STOCK_THRESHOLD) -> int:
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        raise ForgeError("Stock threshold must be a whole number of 0 or more.")
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ForgeError("Stock threshold must be a whole number of 0 or more.") from exc
    if number < 0:
        raise ForgeError("Stock threshold must be a whole number of 0 or more.")
    return number


def _flag(value: object, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    return default


def _short_datetime(value: object) -> str:
    text = _text(value)
    return text[:16] if len(text) >= 16 else text


def _period_filters(
    start: str | None, end: str | None, extra: Iterable[tuple[str, str]] = ()
) -> tuple[tuple[str, str], ...]:
    filters: list[tuple[str, str]] = []
    if start and end:
        filters.append(("Period", f"{start} to {end}"))
    elif start:
        filters.append(("From", start))
    elif end:
        filters.append(("To", end))
    else:
        filters.append(("Period", "All time"))
    filters.extend(extra)
    return tuple(filters)


class ReportService:
    """Builds reports from recorded transactions and exports them."""

    def __init__(
        self,
        db: Database,
        audit: AuditRepository | None = None,
        settings: SettingsService | None = None,
        register: object | None = None,
    ) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)
        self._settings = settings or SettingsService(db, self._audit)
        self._register = register

    # ----------------------------------------------------------------- helpers
    def _symbol(self) -> str:
        return self._settings.get("currency_symbol") or "Rs."

    def _restaurant_name(self) -> str:
        return self._settings.get("restaurant_name") or "ForgePOS"

    def _result(
        self,
        key: str,
        title: str,
        filters: Iterable[tuple[str, str]],
        columns: Iterable[ReportColumn],
        rows: Iterable[dict[str, object]],
        summary: Iterable[tuple[str, str]] = (),
        notes: Iterable[str] = (),
    ) -> ReportResult:
        return ReportResult(
            key=key,
            title=title,
            generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            filters=tuple(filters),
            columns=tuple(columns),
            rows=tuple(rows),
            summary=tuple(summary),
            notes=tuple(notes),
            symbol=self._symbol(),
            restaurant_name=self._restaurant_name(),
        )

    def _lookup(self, sql: str, params: tuple, message: str) -> Row:
        with closing(self._db.connect()) as conn:
            row = conn.execute(sql, params).fetchone()
        if row is None:
            raise ForgeError(message)
        return row

    def _user_row(self, user_id: object) -> Row:
        uid = _optional_id(user_id, "Select a valid user.")
        if uid is None:
            raise ForgeError("Select a valid user.")
        return self._lookup(
            "SELECT id, username, full_name FROM users WHERE id = ?",
            (uid,),
            "Select a valid user.",
        )

    def _customer_row(self, customer_id: object) -> Row:
        cid = _optional_id(customer_id, "Select a valid customer.")
        if cid is None:
            raise ForgeError("Select a customer.")
        return self._lookup(
            "SELECT id, name FROM customers WHERE id = ?",
            (cid,),
            "Select a valid customer.",
        )

    def _supplier_row(self, supplier_id: object) -> Row:
        sid = _optional_id(supplier_id, "Select a valid supplier.")
        if sid is None:
            raise ForgeError("Select a valid supplier.")
        return self._lookup(
            "SELECT id, name FROM suppliers WHERE id = ?",
            (sid,),
            "Select a valid supplier.",
        )

    def _category_row(self, category_id: object) -> Row:
        cid = _optional_id(category_id, "Select a valid category.")
        if cid is None:
            raise ForgeError("Select a valid category.")
        return self._lookup(
            "SELECT id, name FROM categories WHERE id = ?",
            (cid,),
            "Select a valid category.",
        )

    def _product_row(self, product_id: object) -> Row:
        pid = _optional_id(product_id, "Select a valid product.")
        if pid is None:
            raise ForgeError("Select a valid product.")
        return self._lookup(
            "SELECT id, name FROM products WHERE id = ?",
            (pid,),
            "Select a valid product.",
        )

    def _order_where(
        self,
        *,
        date_from: object = None,
        date_to: object = None,
        order_type: object = None,
        user_id: object = None,
        customer_id: object = None,
        payment_method: object = None,
        alias: str = "o",
    ) -> tuple[str, list[object], str | None, str | None, list[tuple[str, str]]]:
        start, end = _validate_range(date_from, date_to)
        clauses = [f"{alias}.status = 'completed'"]
        params: list[object] = []
        extra: list[tuple[str, str]] = []
        if start:
            clauses.append(f"date({alias}.completed_at) >= ?")
            params.append(start)
        if end:
            clauses.append(f"date({alias}.completed_at) <= ?")
            params.append(end)
        if order_type not in (None, ""):
            code = _text(order_type).lower()
            if code not in ORDER_TYPE_LABELS:
                raise ForgeError("Select a valid order type.")
            clauses.append(f"{alias}.order_type = ?")
            params.append(code)
            extra.append(("Order type", ORDER_TYPE_LABELS[code]))
        if user_id not in (None, "", 0, "0"):
            user = self._user_row(user_id)
            clauses.append(f"{alias}.created_by = ?")
            params.append(int(user["id"]))
            extra.append(("Cashier", str(user["full_name"] or user["username"])))
        if customer_id not in (None, "", 0, "0"):
            customer = self._customer_row(customer_id)
            clauses.append(f"{alias}.customer_id = ?")
            params.append(int(customer["id"]))
            extra.append(("Customer", str(customer["name"])))
        if payment_method not in (None, ""):
            method = _text(payment_method).lower()
            if method not in PAYMENT_METHOD_LABELS:
                raise ForgeError("Select a valid payment method.")
            clauses.append(
                f"EXISTS (SELECT 1 FROM payments fp WHERE fp.order_id = {alias}.id "
                "AND fp.method = ?)"
            )
            params.append(method)
            extra.append(("Payment method", PAYMENT_METHOD_LABELS[method]))
        return " AND ".join(clauses), params, start, end, extra

    # ------------------------------------------------------------ sales reports
    def daily_sales(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
        order_type: object = None,
        user_id: object = None,
        customer_id: object = None,
        payment_method: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        where, params, start, end, extra = self._order_where(
            date_from=date_from,
            date_to=date_to,
            order_type=order_type,
            user_id=user_id,
            customer_id=customer_id,
            payment_method=payment_method,
        )
        with closing(self._db.connect()) as conn:
            day_rows = conn.execute(
                f"""
                SELECT date(o.completed_at) AS day,
                       COUNT(*) AS orders,
                       COALESCE(SUM(o.subtotal_paisa), 0) AS subtotal,
                       COALESCE(SUM(o.discount_paisa), 0) AS discount,
                       COALESCE(SUM(o.tax_paisa), 0) AS tax,
                       COALESCE(SUM(o.delivery_charge_paisa), 0) AS delivery,
                       COALESCE(SUM(o.total_paisa), 0) AS total
                FROM orders o
                WHERE {where}
                GROUP BY date(o.completed_at)
                ORDER BY day
                """,
                params,
            ).fetchall()
            pay_rows = conn.execute(
                f"""
                SELECT date(o.completed_at) AS day, p.method AS method,
                       COALESCE(SUM(p.amount_paisa), 0) AS amount
                FROM orders o
                JOIN payments p ON p.order_id = o.id
                WHERE {where}
                GROUP BY date(o.completed_at), p.method
                """,
                params,
            ).fetchall()
        pay_map = {
            (str(row["day"]), str(row["method"])): int(row["amount"]) for row in pay_rows
        }
        rows: list[dict[str, object]] = []
        totals = {
            "orders": 0,
            "subtotal": 0,
            "discount": 0,
            "tax": 0,
            "delivery": 0,
            "total": 0,
            "cash": 0,
            "card": 0,
            "bank": 0,
            "credit": 0,
        }
        for row in day_rows:
            day = str(row["day"])
            orders = int(row["orders"])
            total = int(row["total"])
            entry: dict[str, object] = {
                "day": day,
                "orders": orders,
                "subtotal": int(row["subtotal"]),
                "discount": int(row["discount"]),
                "tax": int(row["tax"]),
                "delivery": int(row["delivery"]),
                "total": total,
                "cash": pay_map.get((day, "cash"), 0),
                "card": pay_map.get((day, "card"), 0),
                "bank": pay_map.get((day, "bank"), 0),
                "credit": pay_map.get((day, "credit"), 0),
                "avg_sale": total // orders if orders else 0,
            }
            rows.append(entry)
            for key in totals:
                totals[key] += int(entry[key])  # type: ignore[arg-type]
        symbol = self._symbol()
        avg_sale = totals["total"] // totals["orders"] if totals["orders"] else 0
        columns = (
            ReportColumn("day", "Date"),
            ReportColumn("orders", "Orders", "int"),
            ReportColumn("subtotal", "Subtotal", "money"),
            ReportColumn("discount", "Discount", "money"),
            ReportColumn("tax", "Tax", "money"),
            ReportColumn("delivery", "Delivery", "money"),
            ReportColumn("total", "Net Sales", "money"),
            ReportColumn("cash", "Cash", "money"),
            ReportColumn("card", "Card", "money"),
            ReportColumn("bank", "Bank", "money"),
            ReportColumn("credit", "Credit", "money"),
            ReportColumn("avg_sale", "Avg Sale", "money"),
        )
        summary = (
            ("Orders", str(totals["orders"])),
            ("Subtotal", format_money(totals["subtotal"], symbol)),
            ("Discounts", format_money(totals["discount"], symbol)),
            ("Tax", format_money(totals["tax"], symbol)),
            ("Delivery", format_money(totals["delivery"], symbol)),
            ("Net Sales", format_money(totals["total"], symbol)),
            ("Cash", format_money(totals["cash"], symbol)),
            ("Card", format_money(totals["card"], symbol)),
            ("Bank", format_money(totals["bank"], symbol)),
            ("Credit", format_money(totals["credit"], symbol)),
            ("Average Sale", format_money(avg_sale, symbol)),
        )
        return self._result(
            "daily_sales",
            "Daily Sales Summary",
            _period_filters(start, end, extra),
            columns,
            rows,
            summary,
        )

    def sales_by_order_type(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
        user_id: object = None,
        customer_id: object = None,
        payment_method: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        where, params, start, end, extra = self._order_where(
            date_from=date_from,
            date_to=date_to,
            user_id=user_id,
            customer_id=customer_id,
            payment_method=payment_method,
        )
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT o.order_type AS order_type, COUNT(*) AS orders,
                       COALESCE(SUM(o.subtotal_paisa), 0) AS subtotal,
                       COALESCE(SUM(o.discount_paisa), 0) AS discount,
                       COALESCE(SUM(o.tax_paisa), 0) AS tax,
                       COALESCE(SUM(o.delivery_charge_paisa), 0) AS delivery,
                       COALESCE(SUM(o.total_paisa), 0) AS total
                FROM orders o
                WHERE {where}
                GROUP BY o.order_type
                """,
                params,
            ).fetchall()
            qty_rows = conn.execute(
                f"""
                SELECT o.order_type AS order_type, COALESCE(SUM(oi.quantity), 0) AS qty
                FROM orders o
                JOIN order_items oi ON oi.order_id = o.id
                WHERE {where}
                GROUP BY o.order_type
                """,
                params,
            ).fetchall()
        by_type = {str(row["order_type"]): row for row in grouped}
        qty_by_type = {str(row["order_type"]): int(row["qty"]) for row in qty_rows}
        grand_total = sum(int(row["total"]) for row in grouped)
        rows: list[dict[str, object]] = []
        total_orders = 0
        total_items = 0
        for code, label in ORDER_TYPE_LABELS.items():
            row = by_type.get(code)
            if row is None:
                continue
            orders = int(row["orders"])
            total = int(row["total"])
            items = qty_by_type.get(code, 0)
            total_orders += orders
            total_items += items
            rows.append(
                {
                    "order_type": label,
                    "orders": orders,
                    "items": items,
                    "subtotal": int(row["subtotal"]),
                    "discount": int(row["discount"]),
                    "tax": int(row["tax"]),
                    "delivery": int(row["delivery"]),
                    "total": total,
                    "share_pct": (total / grand_total * 100.0) if grand_total else 0.0,
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("order_type", "Order Type"),
            ReportColumn("orders", "Orders", "int"),
            ReportColumn("items", "Items", "int"),
            ReportColumn("subtotal", "Subtotal", "money"),
            ReportColumn("discount", "Discount", "money"),
            ReportColumn("tax", "Tax", "money"),
            ReportColumn("delivery", "Delivery", "money"),
            ReportColumn("total", "Net Sales", "money"),
            ReportColumn("share_pct", "Share %", "percent"),
        )
        summary = (
            ("Orders", str(total_orders)),
            ("Items", str(total_items)),
            ("Net Sales", format_money(grand_total, symbol)),
        )
        return self._result(
            "sales_by_order_type",
            "Sales by Order Type",
            _period_filters(start, end, extra),
            columns,
            rows,
            summary,
        )

    def sales_by_product(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
        order_type: object = None,
        user_id: object = None,
        customer_id: object = None,
        payment_method: object = None,
        category_id: object = None,
        product_id: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        where, params, start, end, extra = self._order_where(
            date_from=date_from,
            date_to=date_to,
            order_type=order_type,
            user_id=user_id,
            customer_id=customer_id,
            payment_method=payment_method,
        )
        category = self._category_row(category_id) if category_id not in (None, "", 0, "0") else None
        product = self._product_row(product_id) if product_id not in (None, "", 0, "0") else None
        if category is not None:
            where += " AND p.category_id = ?"
            params.append(int(category["id"]))
            extra.append(("Category", str(category["name"])))
        if product is not None:
            where += " AND oi.product_id = ?"
            params.append(int(product["id"]))
            extra.append(("Product", str(product["name"])))
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT oi.product_id AS product_id,
                       oi.product_name AS product_name,
                       oi.sku AS sku,
                       COALESCE(c.name, 'Uncategorised') AS category_name,
                       SUM(oi.quantity) AS qty,
                       SUM(oi.line_total_paisa) AS gross
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                LEFT JOIN products p ON p.id = oi.product_id
                LEFT JOIN categories c ON c.id = p.category_id
                WHERE {where}
                GROUP BY oi.product_id, oi.product_name, oi.sku,
                         COALESCE(c.name, 'Uncategorised')
                ORDER BY gross DESC, oi.product_name COLLATE NOCASE
                """,
                params,
            ).fetchall()
            cost_rows = conn.execute(
                """
                SELECT pi.product_id AS product_id, pi.unit_cost_paisa AS unit_cost
                FROM purchase_items pi
                JOIN purchases pu ON pu.id = pi.purchase_id
                WHERE pu.status = 'posted' AND pi.product_id IS NOT NULL
                ORDER BY COALESCE(pu.posted_at, pu.created_at) DESC, pu.id DESC, pi.id DESC
                """
            ).fetchall()
        cost_map: dict[int, int] = {}
        for row in cost_rows:
            pid = int(row["product_id"])
            if pid not in cost_map:
                cost_map[pid] = int(row["unit_cost"])
        grand_total = sum(int(row["gross"]) for row in grouped)
        rows: list[dict[str, object]] = []
        total_qty = 0
        total_gross = 0
        total_cost = 0
        total_margin = 0
        costed_gross = 0
        for row in grouped:
            qty = int(row["qty"])
            gross = int(row["gross"])
            pid = int(row["product_id"]) if row["product_id"] is not None else None
            unit_cost = cost_map.get(pid) if pid is not None else None
            if unit_cost is not None:
                est_cost: int | None = qty * unit_cost
                est_margin: int | None = gross - est_cost
                margin_pct: float | None = (est_margin / gross * 100.0) if gross else 0.0
                total_cost += est_cost
                total_margin += est_margin
                costed_gross += gross
            else:
                est_cost = None
                est_margin = None
                margin_pct = None
            total_qty += qty
            total_gross += gross
            rows.append(
                {
                    "product": str(row["product_name"]),
                    "sku": str(row["sku"]),
                    "category": str(row["category_name"]),
                    "qty": qty,
                    "gross": gross,
                    "share_pct": (gross / grand_total * 100.0) if grand_total else 0.0,
                    "est_cost": est_cost,
                    "est_margin": est_margin,
                    "margin_pct": margin_pct,
                }
            )
        symbol = self._symbol()
        margin_pct_total = (total_margin / costed_gross * 100.0) if costed_gross else None
        columns = (
            ReportColumn("product", "Product"),
            ReportColumn("sku", "SKU"),
            ReportColumn("category", "Category"),
            ReportColumn("qty", "Qty", "int"),
            ReportColumn("gross", "Gross Sales", "money"),
            ReportColumn("share_pct", "Share %", "percent"),
            ReportColumn("est_cost", "Est. Cost", "money"),
            ReportColumn("est_margin", "Est. Margin", "money"),
            ReportColumn("margin_pct", "Margin %", "percent"),
        )
        summary = (
            ("Quantity Sold", str(total_qty)),
            ("Gross Sales", format_money(total_gross, symbol)),
            ("Estimated Cost", format_money(total_cost, symbol)),
            ("Estimated Margin", format_money(total_margin, symbol)),
            (
                "Estimated Margin %",
                f"{margin_pct_total:.1f}%" if margin_pct_total is not None else "-",
            ),
        )
        notes = (
            "Estimated cost uses the latest purchase unit cost for products with purchase history.",
        )
        return self._result(
            "sales_by_product",
            "Sales by Product",
            _period_filters(start, end, extra),
            columns,
            rows,
            summary,
            notes,
        )

    def sales_by_category(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
        order_type: object = None,
        user_id: object = None,
        customer_id: object = None,
        payment_method: object = None,
        category_id: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        where, params, start, end, extra = self._order_where(
            date_from=date_from,
            date_to=date_to,
            order_type=order_type,
            user_id=user_id,
            customer_id=customer_id,
            payment_method=payment_method,
        )
        category = self._category_row(category_id) if category_id not in (None, "", 0, "0") else None
        if category is not None:
            where += " AND p.category_id = ?"
            params.append(int(category["id"]))
            extra.append(("Category", str(category["name"])))
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT COALESCE(c.id, 0) AS category_id,
                       COALESCE(c.name, 'Uncategorised') AS category_name,
                       SUM(oi.quantity) AS qty,
                       SUM(oi.line_total_paisa) AS gross
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                LEFT JOIN products p ON p.id = oi.product_id
                LEFT JOIN categories c ON c.id = p.category_id
                WHERE {where}
                GROUP BY COALESCE(c.id, 0), COALESCE(c.name, 'Uncategorised')
                ORDER BY gross DESC, category_name COLLATE NOCASE
                """,
                params,
            ).fetchall()
        grand_total = sum(int(row["gross"]) for row in grouped)
        rows: list[dict[str, object]] = []
        total_qty = 0
        for row in grouped:
            qty = int(row["qty"])
            gross = int(row["gross"])
            total_qty += qty
            rows.append(
                {
                    "category": str(row["category_name"]),
                    "qty": qty,
                    "gross": gross,
                    "share_pct": (gross / grand_total * 100.0) if grand_total else 0.0,
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("category", "Category"),
            ReportColumn("qty", "Qty", "int"),
            ReportColumn("gross", "Gross Sales", "money"),
            ReportColumn("share_pct", "Share %", "percent"),
        )
        summary = (
            ("Quantity Sold", str(total_qty)),
            ("Gross Sales", format_money(grand_total, symbol)),
        )
        return self._result(
            "sales_by_category",
            "Sales by Category",
            _period_filters(start, end, extra),
            columns,
            rows,
            summary,
        )

    def sales_by_cashier(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
        order_type: object = None,
        customer_id: object = None,
        payment_method: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        where, params, start, end, extra = self._order_where(
            date_from=date_from,
            date_to=date_to,
            order_type=order_type,
            customer_id=customer_id,
            payment_method=payment_method,
        )
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT o.created_by AS user_id,
                       COALESCE(u.username, '') AS username,
                       COALESCE(u.full_name, '') AS full_name,
                       COUNT(*) AS orders,
                       COALESCE(SUM(o.subtotal_paisa), 0) AS subtotal,
                       COALESCE(SUM(o.discount_paisa), 0) AS discount,
                       COALESCE(SUM(o.total_paisa), 0) AS total
                FROM orders o
                LEFT JOIN users u ON u.id = o.created_by
                WHERE {where}
                GROUP BY o.created_by, u.username, u.full_name
                ORDER BY total DESC, username COLLATE NOCASE
                """,
                params,
            ).fetchall()
        rows: list[dict[str, object]] = []
        total_orders = 0
        total_sales = 0
        for row in grouped:
            orders = int(row["orders"])
            total = int(row["total"])
            total_orders += orders
            total_sales += total
            display = str(row["full_name"] or row["username"] or f"User #{row['user_id']}")
            rows.append(
                {
                    "cashier": display,
                    "username": str(row["username"]),
                    "orders": orders,
                    "subtotal": int(row["subtotal"]),
                    "discount": int(row["discount"]),
                    "total": total,
                    "avg_sale": total // orders if orders else 0,
                }
            )
        symbol = self._symbol()
        avg_sale = total_sales // total_orders if total_orders else 0
        columns = (
            ReportColumn("cashier", "Cashier"),
            ReportColumn("username", "Username"),
            ReportColumn("orders", "Orders", "int"),
            ReportColumn("subtotal", "Subtotal", "money"),
            ReportColumn("discount", "Discounts", "money"),
            ReportColumn("total", "Net Sales", "money"),
            ReportColumn("avg_sale", "Avg Sale", "money"),
        )
        summary = (
            ("Orders", str(total_orders)),
            ("Net Sales", format_money(total_sales, symbol)),
            ("Average Sale", format_money(avg_sale, symbol)),
        )
        return self._result(
            "sales_by_cashier",
            "Sales by Cashier",
            _period_filters(start, end, extra),
            columns,
            rows,
            summary,
        )

    def payment_methods(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
        order_type: object = None,
        user_id: object = None,
        customer_id: object = None,
        payment_method: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        where, params, start, end, extra = self._order_where(
            date_from=date_from,
            date_to=date_to,
            order_type=order_type,
            user_id=user_id,
            customer_id=customer_id,
            payment_method=payment_method,
        )
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT p.method AS method, COUNT(*) AS payments,
                       COALESCE(SUM(p.amount_paisa), 0) AS amount
                FROM payments p
                JOIN orders o ON o.id = p.order_id
                WHERE {where}
                GROUP BY p.method
                """,
                params,
            ).fetchall()
        by_method = {str(row["method"]): row for row in grouped}
        if payment_method not in (None, ""):
            methods = [_text(payment_method).lower()]
        else:
            methods = list(PAYMENT_METHOD_LABELS)
        grand_total = sum(int(by_method[m]["amount"]) for m in methods if m in by_method)
        rows: list[dict[str, object]] = []
        total_payments = 0
        for method in methods:
            row = by_method.get(method)
            count = int(row["payments"]) if row is not None else 0
            amount = int(row["amount"]) if row is not None else 0
            total_payments += count
            rows.append(
                {
                    "method": PAYMENT_METHOD_LABELS[method],
                    "payments": count,
                    "amount": amount,
                    "share_pct": (amount / grand_total * 100.0) if grand_total else 0.0,
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("method", "Payment Method"),
            ReportColumn("payments", "Payments", "int"),
            ReportColumn("amount", "Amount", "money"),
            ReportColumn("share_pct", "Share %", "percent"),
        )
        summary = (
            ("Payments", str(total_payments)),
            ("Total Collected", format_money(grand_total, symbol)),
        )
        return self._result(
            "payment_methods",
            "Payment Method Summary",
            _period_filters(start, end, extra),
            columns,
            rows,
            summary,
        )

    def discounts(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
        order_type: object = None,
        user_id: object = None,
        customer_id: object = None,
        payment_method: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        where, params, start, end, extra = self._order_where(
            date_from=date_from,
            date_to=date_to,
            order_type=order_type,
            user_id=user_id,
            customer_id=customer_id,
            payment_method=payment_method,
        )
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT o.invoice_no AS invoice_no, o.completed_at AS completed_at,
                       o.order_type AS order_type, o.subtotal_paisa AS subtotal,
                       o.discount_paisa AS discount, o.total_paisa AS total,
                       COALESCE(u.username, '') AS cashier
                FROM orders o
                LEFT JOIN users u ON u.id = o.created_by
                WHERE {where} AND o.discount_paisa > 0
                ORDER BY o.completed_at DESC, o.id DESC
                """,
                params,
            ).fetchall()
        rows: list[dict[str, object]] = []
        total_discount = 0
        total_sales = 0
        for row in grouped:
            subtotal = int(row["subtotal"])
            discount = int(row["discount"])
            total = int(row["total"])
            total_discount += discount
            total_sales += total
            rows.append(
                {
                    "invoice": str(row["invoice_no"] or ""),
                    "date": _short_datetime(row["completed_at"]),
                    "cashier": str(row["cashier"]),
                    "order_type": ORDER_TYPE_LABELS.get(
                        str(row["order_type"]), str(row["order_type"])
                    ),
                    "subtotal": subtotal,
                    "discount": discount,
                    "total": total,
                    "discount_pct": (discount / subtotal * 100.0) if subtotal else 0.0,
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("invoice", "Invoice"),
            ReportColumn("date", "Date"),
            ReportColumn("cashier", "Cashier"),
            ReportColumn("order_type", "Type"),
            ReportColumn("subtotal", "Subtotal", "money"),
            ReportColumn("discount", "Discount", "money"),
            ReportColumn("total", "Total", "money"),
            ReportColumn("discount_pct", "Discount %", "percent"),
        )
        summary = (
            ("Discounted Orders", str(len(rows))),
            ("Total Discounts", format_money(total_discount, symbol)),
            ("Sales Value", format_money(total_sales, symbol)),
        )
        return self._result(
            "discounts",
            "Discount Report",
            _period_filters(start, end, extra),
            columns,
            rows,
            summary,
        )

    def voided_sales(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
        order_type: object = None,
        user_id: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        start, end = _validate_range(date_from, date_to)
        clauses = ["o.status = 'cancelled'"]
        params: list[object] = []
        extra: list[tuple[str, str]] = []
        if start:
            clauses.append("date(COALESCE(o.cancelled_at, o.updated_at, o.created_at)) >= ?")
            params.append(start)
        if end:
            clauses.append("date(COALESCE(o.cancelled_at, o.updated_at, o.created_at)) <= ?")
            params.append(end)
        if order_type not in (None, ""):
            code = _text(order_type).lower()
            if code not in ORDER_TYPE_LABELS:
                raise ForgeError("Select a valid order type.")
            clauses.append("o.order_type = ?")
            params.append(code)
            extra.append(("Order type", ORDER_TYPE_LABELS[code]))
        if user_id not in (None, "", 0, "0"):
            user = self._user_row(user_id)
            clauses.append("o.created_by = ?")
            params.append(int(user["id"]))
            extra.append(("Cashier", str(user["full_name"] or user["username"])))
        where = " AND ".join(clauses)
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT o.id AS id,
                       COALESCE(o.invoice_no, o.order_no, 'ORD-' || printf('%05d', o.id)) AS reference,
                       COALESCE(o.cancelled_at, o.updated_at, o.created_at) AS cancelled_at,
                       o.order_type AS order_type, o.total_paisa AS total,
                       o.invoice_no AS invoice_no, o.cancel_reason AS cancel_reason,
                       COALESCE(u.username, '') AS cashier
                FROM orders o
                LEFT JOIN users u ON u.id = o.created_by
                WHERE {where}
                ORDER BY cancelled_at DESC, o.id DESC
                """,
                params,
            ).fetchall()
            reopened_sql = "SELECT COUNT(*) FROM audit_logs WHERE action = 'sale.reopened'"
            reopened_params: list[object] = []
            if start:
                reopened_sql += " AND date(created_at) >= ?"
                reopened_params.append(start)
            if end:
                reopened_sql += " AND date(created_at) <= ?"
                reopened_params.append(end)
            reopened_count = int(conn.execute(reopened_sql, reopened_params).fetchone()[0])
        rows: list[dict[str, object]] = []
        voided_count = 0
        cancelled_count = 0
        total_value = 0
        for row in grouped:
            is_voided = row["invoice_no"] is not None
            if is_voided:
                voided_count += 1
            else:
                cancelled_count += 1
            total = int(row["total"])
            total_value += total
            rows.append(
                {
                    "reference": str(row["reference"]),
                    "date": _short_datetime(row["cancelled_at"]),
                    "order_type": ORDER_TYPE_LABELS.get(
                        str(row["order_type"]), str(row["order_type"])
                    ),
                    "cashier": str(row["cashier"]),
                    "total": total,
                    "status": "Voided sale" if is_voided else "Cancelled order",
                    "reason": str(row["cancel_reason"]),
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("reference", "Reference"),
            ReportColumn("date", "Date"),
            ReportColumn("order_type", "Type"),
            ReportColumn("cashier", "Cashier"),
            ReportColumn("total", "Total", "money"),
            ReportColumn("status", "Status"),
            ReportColumn("reason", "Reason"),
        )
        summary = (
            ("Voided Sales", str(voided_count)),
            ("Cancelled Orders", str(cancelled_count)),
            ("Total Value", format_money(total_value, symbol)),
        )
        notes = (
            f"Reopened sales in period: {reopened_count} "
            "(reopened sales return to the POS and are not listed as voided).",
        )
        return self._result(
            "voided_sales",
            "Voided / Cancelled Sales",
            _period_filters(start, end, extra),
            columns,
            rows,
            summary,
            notes,
        )

    # --------------------------------------------------------- purchase reports
    def purchases(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
        supplier_id: object = None,
        include_void: object = False,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        start, end = _validate_range(date_from, date_to)
        clauses = ["1 = 1"]
        params: list[object] = []
        extra: list[tuple[str, str]] = []
        if start:
            clauses.append("date(COALESCE(p.posted_at, p.created_at)) >= ?")
            params.append(start)
        if end:
            clauses.append("date(COALESCE(p.posted_at, p.created_at)) <= ?")
            params.append(end)
        if supplier_id not in (None, "", 0, "0"):
            supplier = self._supplier_row(supplier_id)
            clauses.append("p.supplier_id = ?")
            params.append(int(supplier["id"]))
            extra.append(("Supplier", str(supplier["name"])))
        show_void = _flag(include_void)
        if not show_void:
            clauses.append("p.status = 'posted'")
        else:
            extra.append(("Include voided", "Yes"))
        where = " AND ".join(clauses)
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT p.*, COALESCE(s.name, p.supplier_name) AS supplier_display
                FROM purchases p
                LEFT JOIN suppliers s ON s.id = p.supplier_id
                WHERE {where}
                ORDER BY COALESCE(p.posted_at, p.created_at) DESC, p.id DESC
                """,
                params,
            ).fetchall()
        rows: list[dict[str, object]] = []
        posted_count = 0
        total_value = 0
        paid_value = 0
        due_value = 0
        for row in grouped:
            total = int(row["total_paisa"])
            paid = int(row["paid_paisa"])
            due = total - paid
            if row["status"] == "posted":
                posted_count += 1
                total_value += total
                paid_value += paid
                due_value += due
            rows.append(
                {
                    "purchase_no": str(row["purchase_no"] or f"PUR-{int(row['id']):05d}"),
                    "date": _short_datetime(row["posted_at"] or row["created_at"]),
                    "supplier": str(row["supplier_display"]),
                    "invoice_ref": str(row["invoice_ref"]),
                    "paid_from": PAID_FROM_LABELS.get(
                        str(row["paid_from"]), str(row["paid_from"]).title()
                    ),
                    "total": total,
                    "paid": paid,
                    "due": due,
                    "status": PURCHASE_STATUS_LABELS.get(
                        str(row["status"]), str(row["status"]).title()
                    ),
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("purchase_no", "Purchase No"),
            ReportColumn("date", "Date"),
            ReportColumn("supplier", "Supplier"),
            ReportColumn("invoice_ref", "Invoice Ref"),
            ReportColumn("paid_from", "Paid From"),
            ReportColumn("total", "Total", "money"),
            ReportColumn("paid", "Paid", "money"),
            ReportColumn("due", "Due", "money"),
            ReportColumn("status", "Status"),
        )
        summary = (
            ("Posted Purchases", str(posted_count)),
            ("Total Purchases", format_money(total_value, symbol)),
            ("Paid", format_money(paid_value, symbol)),
            ("Balance Due", format_money(due_value, symbol)),
        )
        notes: list[str] = []
        if show_void:
            notes.append("Voided purchases are listed but excluded from totals.")
        return self._result(
            "purchases",
            "Purchase Summary",
            _period_filters(start, end, extra),
            columns,
            rows,
            summary,
            notes,
        )

    def purchase_items(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
        supplier_id: object = None,
        product_id: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        start, end = _validate_range(date_from, date_to)
        clauses = ["p.status = 'posted'"]
        params: list[object] = []
        extra: list[tuple[str, str]] = []
        if start:
            clauses.append("date(COALESCE(p.posted_at, p.created_at)) >= ?")
            params.append(start)
        if end:
            clauses.append("date(COALESCE(p.posted_at, p.created_at)) <= ?")
            params.append(end)
        if supplier_id not in (None, "", 0, "0"):
            supplier = self._supplier_row(supplier_id)
            clauses.append("p.supplier_id = ?")
            params.append(int(supplier["id"]))
            extra.append(("Supplier", str(supplier["name"])))
        if product_id not in (None, "", 0, "0"):
            product = self._product_row(product_id)
            clauses.append("pi.product_id = ?")
            params.append(int(product["id"]))
            extra.append(("Product", str(product["name"])))
        where = " AND ".join(clauses)
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT p.purchase_no AS purchase_no,
                       COALESCE(p.posted_at, p.created_at) AS posted_at,
                       COALESCE(s.name, p.supplier_name) AS supplier_display,
                       pi.description AS description, pi.quantity AS quantity,
                       pi.unit AS unit, pi.unit_cost_paisa AS unit_cost,
                       pi.line_total_paisa AS line_total
                FROM purchase_items pi
                JOIN purchases p ON p.id = pi.purchase_id
                LEFT JOIN suppliers s ON s.id = p.supplier_id
                WHERE {where}
                ORDER BY COALESCE(p.posted_at, p.created_at) DESC, p.id DESC, pi.id
                """,
                params,
            ).fetchall()
        rows: list[dict[str, object]] = []
        total_qty = 0
        total_value = 0
        for row in grouped:
            qty = int(row["quantity"])
            line_total = int(row["line_total"])
            total_qty += qty
            total_value += line_total
            rows.append(
                {
                    "purchase_no": str(row["purchase_no"] or ""),
                    "date": _short_datetime(row["posted_at"]),
                    "supplier": str(row["supplier_display"]),
                    "item": str(row["description"]),
                    "qty": qty,
                    "unit": str(row["unit"]),
                    "unit_cost": int(row["unit_cost"]),
                    "line_total": line_total,
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("purchase_no", "Purchase No"),
            ReportColumn("date", "Date"),
            ReportColumn("supplier", "Supplier"),
            ReportColumn("item", "Item"),
            ReportColumn("qty", "Qty", "int"),
            ReportColumn("unit", "Unit"),
            ReportColumn("unit_cost", "Unit Cost", "money"),
            ReportColumn("line_total", "Line Total", "money"),
        )
        summary = (
            ("Lines", str(len(rows))),
            ("Total Quantity", str(total_qty)),
            ("Total", format_money(total_value, symbol)),
        )
        return self._result(
            "purchase_items",
            "Purchase Detail (Items)",
            _period_filters(start, end, extra),
            columns,
            rows,
            summary,
            ("Voided purchases are excluded.",),
        )

    def supplier_balances(self, actor: object) -> ReportResult:
        require_permission(actor, "reports.view")
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                """
                SELECT COALESCE(s.id, 0) AS supplier_id,
                       COALESCE(s.name, p.supplier_name) AS supplier_name,
                       COALESCE(s.contact_person, '') AS contact_person,
                       COALESCE(s.phone, '') AS phone,
                       COUNT(p.id) AS purchases,
                       COALESCE(SUM(p.total_paisa), 0) AS total,
                       COALESCE(SUM(p.paid_paisa), 0) AS paid
                FROM purchases p
                LEFT JOIN suppliers s ON s.id = p.supplier_id
                WHERE p.status = 'posted'
                GROUP BY COALESCE(s.id, 0), COALESCE(s.name, p.supplier_name)
                ORDER BY (COALESCE(SUM(p.total_paisa), 0) - COALESCE(SUM(p.paid_paisa), 0)) DESC,
                         supplier_name COLLATE NOCASE
                """
            ).fetchall()
        rows: list[dict[str, object]] = []
        total_purchased = 0
        total_paid = 0
        for row in grouped:
            total = int(row["total"])
            paid = int(row["paid"])
            total_purchased += total
            total_paid += paid
            rows.append(
                {
                    "supplier": str(row["supplier_name"]),
                    "contact": str(row["contact_person"]),
                    "phone": str(row["phone"]),
                    "purchases": int(row["purchases"]),
                    "total": total,
                    "paid": paid,
                    "balance": total - paid,
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("supplier", "Supplier"),
            ReportColumn("contact", "Contact"),
            ReportColumn("phone", "Phone"),
            ReportColumn("purchases", "Purchases", "int"),
            ReportColumn("total", "Total Purchased", "money"),
            ReportColumn("paid", "Paid", "money"),
            ReportColumn("balance", "Balance Due", "money"),
        )
        summary = (
            ("Suppliers", str(len(rows))),
            ("Total Purchased", format_money(total_purchased, symbol)),
            ("Paid", format_money(total_paid, symbol)),
            ("Balance Due", format_money(total_purchased - total_paid, symbol)),
        )
        return self._result(
            "supplier_balances",
            "Supplier Balances",
            (("Period", "All time"),),
            columns,
            rows,
            summary,
            ("Balances include posted purchases only; supplier credit purchases remain payable until voided.",),
        )

    # ------------------------------------------------------------ stock reports
    def stock_on_hand(
        self,
        actor: object,
        *,
        category_id: object = None,
        threshold: object = LOW_STOCK_THRESHOLD,
        include_inactive: object = False,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        limit = _threshold(threshold)
        clauses = ["p.made_to_order = 0"]
        params: list[object] = []
        extra: list[tuple[str, str]] = [("Low stock at or below", str(limit))]
        if not _flag(include_inactive):
            clauses.append("p.is_active = 1")
        else:
            extra.append(("Include inactive", "Yes"))
        if category_id not in (None, "", 0, "0"):
            category = self._category_row(category_id)
            clauses.append("p.category_id = ?")
            params.append(int(category["id"]))
            extra.append(("Category", str(category["name"])))
        where = " AND ".join(clauses)
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT p.id AS id, p.sku AS sku, p.name AS name,
                       COALESCE(c.name, 'Uncategorised') AS category_name,
                       p.stock_quantity AS stock_quantity, p.price_paisa AS price_paisa
                FROM products p
                LEFT JOIN categories c ON c.id = p.category_id
                WHERE {where}
                ORDER BY p.name COLLATE NOCASE
                """,
                params,
            ).fetchall()
        rows: list[dict[str, object]] = []
        total_units = 0
        total_value = 0
        for row in grouped:
            qty = int(row["stock_quantity"])
            price = int(row["price_paisa"])
            value = qty * price
            total_units += qty
            total_value += value
            if qty <= 0:
                status = "Out of stock"
            elif qty <= limit:
                status = "Low stock"
            else:
                status = "In stock"
            rows.append(
                {
                    "product": str(row["name"]),
                    "sku": str(row["sku"]),
                    "category": str(row["category_name"]),
                    "stock_qty": qty,
                    "price": price,
                    "stock_value": value,
                    "status": status,
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("product", "Product"),
            ReportColumn("sku", "SKU"),
            ReportColumn("category", "Category"),
            ReportColumn("stock_qty", "Stock Qty", "int"),
            ReportColumn("price", "Price", "money"),
            ReportColumn("stock_value", "Stock Value", "money"),
            ReportColumn("status", "Status"),
        )
        summary = (
            ("Products", str(len(rows))),
            ("Total Units", str(total_units)),
            ("Stock Value", format_money(total_value, symbol)),
        )
        return self._result(
            "stock_on_hand",
            "Stock on Hand",
            (("Period", "Current"), *extra),
            columns,
            rows,
            summary,
            ("Stock value is calculated at the current selling price.",),
        )

    def stock_movements(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
        product_id: object = None,
        category_id: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        start, end = _validate_range(date_from, date_to)
        clauses = ["1 = 1"]
        params: list[object] = []
        extra: list[tuple[str, str]] = []
        if start:
            clauses.append("date(m.created_at) >= ?")
            params.append(start)
        if end:
            clauses.append("date(m.created_at) <= ?")
            params.append(end)
        if product_id not in (None, "", 0, "0"):
            product = self._product_row(product_id)
            clauses.append("m.product_id = ?")
            params.append(int(product["id"]))
            extra.append(("Product", str(product["name"])))
        if category_id not in (None, "", 0, "0"):
            category = self._category_row(category_id)
            clauses.append("p.category_id = ?")
            params.append(int(category["id"]))
            extra.append(("Category", str(category["name"])))
        where = " AND ".join(clauses)
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT m.created_at AS created_at, m.change_qty AS change_qty,
                       m.quantity_after AS quantity_after, m.reason AS reason,
                       m.reference_type AS reference_type, m.reference_id AS reference_id,
                       m.note AS note, p.name AS product_name, p.sku AS sku,
                       COALESCE(u.username, '') AS username
                FROM inventory_movements m
                JOIN products p ON p.id = m.product_id
                LEFT JOIN users u ON u.id = m.user_id
                WHERE {where}
                ORDER BY m.created_at DESC, m.id DESC
                """,
                params,
            ).fetchall()
        rows: list[dict[str, object]] = []
        units_in = 0
        units_out = 0
        for row in grouped:
            change = int(row["change_qty"])
            if change > 0:
                units_in += change
            else:
                units_out += -change
            reference = str(row["reference_type"] or "")
            if reference and row["reference_id"] is not None:
                reference = f"{reference} #{row['reference_id']}"
            rows.append(
                {
                    "date": _short_datetime(row["created_at"]),
                    "product": str(row["product_name"]),
                    "change": change,
                    "after": int(row["quantity_after"]),
                    "reason": MOVEMENT_REASON_LABELS.get(
                        str(row["reason"]), str(row["reason"]).title()
                    ),
                    "reference": reference,
                    "user": str(row["username"]),
                    "note": str(row["note"]),
                }
            )
        columns = (
            ReportColumn("date", "Date"),
            ReportColumn("product", "Product"),
            ReportColumn("change", "Change", "int"),
            ReportColumn("after", "After", "int"),
            ReportColumn("reason", "Reason"),
            ReportColumn("reference", "Reference"),
            ReportColumn("user", "User"),
            ReportColumn("note", "Note"),
        )
        summary = (
            ("Movements", str(len(rows))),
            ("Units In", str(units_in)),
            ("Units Out", str(units_out)),
        )
        return self._result(
            "stock_movements",
            "Stock Movements",
            _period_filters(start, end, extra),
            columns,
            rows,
            summary,
        )

    def low_stock(
        self,
        actor: object,
        *,
        threshold: object = LOW_STOCK_THRESHOLD,
        category_id: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        limit = _threshold(threshold)
        clauses = ["p.is_active = 1", "p.made_to_order = 0", "p.stock_quantity <= ?"]
        params: list[object] = [limit]
        extra: list[tuple[str, str]] = [("Threshold", str(limit))]
        if category_id not in (None, "", 0, "0"):
            category = self._category_row(category_id)
            clauses.append("p.category_id = ?")
            params.append(int(category["id"]))
            extra.append(("Category", str(category["name"])))
        where = " AND ".join(clauses)
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT p.sku AS sku, p.name AS name,
                       COALESCE(c.name, 'Uncategorised') AS category_name,
                       p.stock_quantity AS stock_quantity
                FROM products p
                LEFT JOIN categories c ON c.id = p.category_id
                WHERE {where}
                ORDER BY p.stock_quantity ASC, p.name COLLATE NOCASE
                """,
                params,
            ).fetchall()
        rows: list[dict[str, object]] = []
        out_of_stock = 0
        for row in grouped:
            qty = int(row["stock_quantity"])
            if qty <= 0:
                out_of_stock += 1
            rows.append(
                {
                    "product": str(row["name"]),
                    "sku": str(row["sku"]),
                    "category": str(row["category_name"]),
                    "stock_qty": qty,
                    "threshold": limit,
                    "status": "Out of stock" if qty <= 0 else "Low stock",
                }
            )
        columns = (
            ReportColumn("product", "Product"),
            ReportColumn("sku", "SKU"),
            ReportColumn("category", "Category"),
            ReportColumn("stock_qty", "Stock Qty", "int"),
            ReportColumn("threshold", "Threshold", "int"),
            ReportColumn("status", "Status"),
        )
        summary = (
            ("Products", str(len(rows))),
            ("Out of Stock", str(out_of_stock)),
        )
        return self._result(
            "low_stock",
            "Low Stock",
            (("Period", "Current"), *extra),
            columns,
            rows,
            summary,
            (f"Shows active products with stock at or below {limit}.",),
        )

    # ----------------------------------------------------------- udhaar reports
    def customer_balances(
        self, actor: object, *, only_with_balance: object = True
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        only_positive = _flag(only_with_balance, default=True)
        clauses = ["c.is_default = 0"]
        if only_positive:
            clauses.append("c.balance_paisa > 0")
        where = " AND ".join(clauses)
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT c.id AS id, c.name AS name, c.phone AS phone,
                       c.balance_paisa AS balance_paisa,
                       (SELECT MAX(l.created_at) FROM customer_ledger l
                        WHERE l.customer_id = c.id) AS last_entry_at
                FROM customers c
                WHERE {where}
                ORDER BY c.balance_paisa DESC, c.name COLLATE NOCASE
                """
            ).fetchall()
        rows: list[dict[str, object]] = []
        total_balance = 0
        for row in grouped:
            balance = int(row["balance_paisa"])
            total_balance += balance
            rows.append(
                {
                    "customer": str(row["name"]),
                    "phone": str(row["phone"]),
                    "balance": balance,
                    "last_entry": _short_datetime(row["last_entry_at"]),
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("customer", "Customer"),
            ReportColumn("phone", "Phone"),
            ReportColumn("balance", "Balance", "money"),
            ReportColumn("last_entry", "Last Entry"),
        )
        summary = (
            ("Customers", str(len(rows))),
            ("Total Receivable", format_money(total_balance, symbol)),
        )
        extra = [] if only_positive else [("Include zero balances", "Yes")]
        return self._result(
            "customer_balances",
            "Customer Outstanding Credit",
            (("Period", "Current"), *extra),
            columns,
            rows,
            summary,
            ("Walk-in Customer is excluded from udhaar balances.",),
        )

    def customer_ledger(
        self,
        actor: object,
        *,
        customer_id: object = None,
        date_from: object = None,
        date_to: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        customer = self._customer_row(customer_id)
        start, end = _validate_range(date_from, date_to)
        clauses = ["l.customer_id = ?"]
        params: list[object] = [int(customer["id"])]
        if start:
            clauses.append("date(l.created_at) >= ?")
            params.append(start)
        if end:
            clauses.append("date(l.created_at) <= ?")
            params.append(end)
        where = " AND ".join(clauses)
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT l.*, COALESCE(u.username, '') AS created_by_name
                FROM customer_ledger l
                LEFT JOIN users u ON u.id = l.created_by
                WHERE {where}
                ORDER BY l.id ASC
                """,
                params,
            ).fetchall()
            current = conn.execute(
                "SELECT balance_paisa FROM customers WHERE id = ?", (int(customer["id"]),)
            ).fetchone()
        rows: list[dict[str, object]] = []
        total_debit = 0
        total_credit = 0
        closing_balance = int(current["balance_paisa"]) if current is not None else 0
        for row in grouped:
            amount = int(row["amount_paisa"])
            debit = amount if amount > 0 else 0
            credit = -amount if amount < 0 else 0
            total_debit += debit
            total_credit += credit
            closing_balance = int(row["balance_after_paisa"])
            rows.append(
                {
                    "date": _short_datetime(row["created_at"]),
                    "entry_type": CUSTOMER_ENTRY_LABELS.get(
                        str(row["entry_type"]), str(row["entry_type"]).replace("_", " ").title()
                    ),
                    "note": str(row["note"]),
                    "debit": debit,
                    "credit": credit,
                    "balance": int(row["balance_after_paisa"]),
                    "user": str(row["created_by_name"]),
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("date", "Date"),
            ReportColumn("entry_type", "Type"),
            ReportColumn("note", "Note"),
            ReportColumn("debit", "Debit", "money"),
            ReportColumn("credit", "Credit", "money"),
            ReportColumn("balance", "Balance", "money"),
            ReportColumn("user", "User"),
        )
        summary = (
            ("Total Debit", format_money(total_debit, symbol)),
            ("Total Credit", format_money(total_credit, symbol)),
            ("Closing Balance", format_money(closing_balance, symbol)),
        )
        return self._result(
            "customer_ledger",
            "Customer Ledger",
            _period_filters(start, end, (("Customer", str(customer["name"])),)),
            columns,
            rows,
            summary,
            ("Balance is the running udhaar balance after each entry.",),
        )

    def employee_advances(
        self, actor: object, *, only_with_balance: object = True
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        only_positive = _flag(only_with_balance, default=True)
        clauses = ["(u.is_active = 1 OR u.advance_balance_paisa > 0)"]
        if only_positive:
            clauses.append("u.advance_balance_paisa > 0")
        where = " AND ".join(clauses)
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT u.id AS id, u.username AS username, u.full_name AS full_name,
                       u.role AS role, u.advance_balance_paisa AS advance_balance_paisa
                FROM users u
                WHERE {where}
                ORDER BY u.advance_balance_paisa DESC, u.full_name COLLATE NOCASE
                """
            ).fetchall()
        rows: list[dict[str, object]] = []
        total_advance = 0
        for row in grouped:
            balance = int(row["advance_balance_paisa"])
            total_advance += balance
            rows.append(
                {
                    "employee": str(row["full_name"] or row["username"]),
                    "username": str(row["username"]),
                    "role": ROLE_LABELS.get(str(row["role"]), str(row["role"]).title()),
                    "balance": balance,
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("employee", "Employee"),
            ReportColumn("username", "Username"),
            ReportColumn("role", "Role"),
            ReportColumn("balance", "Advance Balance", "money"),
        )
        summary = (
            ("Employees", str(len(rows))),
            ("Total Advances", format_money(total_advance, symbol)),
        )
        extra = [] if only_positive else [("Include zero balances", "Yes")]
        return self._result(
            "employee_advances",
            "Employee Advances",
            (("Period", "Current"), *extra),
            columns,
            rows,
            summary,
            ("Employee advances are separate from customer udhaar.",),
        )

    def employee_ledger(
        self,
        actor: object,
        *,
        user_id: object = None,
        date_from: object = None,
        date_to: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        user = self._user_row(user_id)
        start, end = _validate_range(date_from, date_to)
        clauses = ["l.user_id = ?"]
        params: list[object] = [int(user["id"])]
        if start:
            clauses.append("date(l.created_at) >= ?")
            params.append(start)
        if end:
            clauses.append("date(l.created_at) <= ?")
            params.append(end)
        where = " AND ".join(clauses)
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT l.*, COALESCE(u.username, '') AS created_by_name
                FROM employee_ledger l
                LEFT JOIN users u ON u.id = l.created_by
                WHERE {where}
                ORDER BY l.id ASC
                """,
                params,
            ).fetchall()
            current = conn.execute(
                "SELECT advance_balance_paisa FROM users WHERE id = ?", (int(user["id"]),)
            ).fetchone()
        rows: list[dict[str, object]] = []
        total_advance = 0
        total_repayment = 0
        closing_balance = int(current["advance_balance_paisa"]) if current is not None else 0
        for row in grouped:
            amount = int(row["amount_paisa"])
            advance = amount if amount > 0 else 0
            repayment = -amount if amount < 0 else 0
            total_advance += advance
            total_repayment += repayment
            closing_balance = int(row["balance_after_paisa"])
            rows.append(
                {
                    "date": _short_datetime(row["created_at"]),
                    "entry_type": EMPLOYEE_ENTRY_LABELS.get(
                        str(row["entry_type"]), str(row["entry_type"]).replace("_", " ").title()
                    ),
                    "note": str(row["note"]),
                    "advance": advance,
                    "repayment": repayment,
                    "balance": int(row["balance_after_paisa"]),
                    "user": str(row["created_by_name"]),
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("date", "Date"),
            ReportColumn("entry_type", "Type"),
            ReportColumn("note", "Note"),
            ReportColumn("advance", "Advance", "money"),
            ReportColumn("repayment", "Repayment", "money"),
            ReportColumn("balance", "Balance", "money"),
            ReportColumn("user", "User"),
        )
        summary = (
            ("Total Advances", format_money(total_advance, symbol)),
            ("Total Repayments", format_money(total_repayment, symbol)),
            ("Closing Balance", format_money(closing_balance, symbol)),
        )
        display = str(user["full_name"] or user["username"])
        return self._result(
            "employee_ledger",
            "Employee Advance Ledger",
            _period_filters(start, end, (("Employee", display),)),
            columns,
            rows,
            summary,
            ("Balance is the outstanding advance after each entry.",),
        )

    # ------------------------------------------------------- profit & loss
    def profit_loss(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
    ) -> ReportResult:
        """Profit & Loss statement: net sales, estimated COGS, expenses, net profit."""
        require_permission(actor, "reports.view")
        start, end = _validate_range(date_from, date_to)
        order_clauses = ["o.status = 'completed'"]
        order_params: list[object] = []
        if start:
            order_clauses.append("date(o.completed_at) >= ?")
            order_params.append(start)
        if end:
            order_clauses.append("date(o.completed_at) <= ?")
            order_params.append(end)
        order_where = " AND ".join(order_clauses)
        expense_clauses = ["e.status = 'posted'"]
        expense_params: list[object] = []
        if start:
            expense_clauses.append("date(e.created_at) >= ?")
            expense_params.append(start)
        if end:
            expense_clauses.append("date(e.created_at) <= ?")
            expense_params.append(end)
        expense_where = " AND ".join(expense_clauses)

        with closing(self._db.connect()) as conn:
            sales = conn.execute(
                f"""
                SELECT COUNT(*) AS orders,
                       COALESCE(SUM(o.subtotal_paisa), 0) AS gross_sales,
                       COALESCE(SUM(o.discount_paisa), 0) AS discounts,
                       COALESCE(SUM(o.delivery_charge_paisa), 0) AS delivery,
                       COALESCE(SUM(o.tax_paisa), 0) AS tax,
                       COALESCE(SUM(o.total_paisa), 0) AS total
                FROM orders o
                WHERE {order_where}
                """,
                order_params,
            ).fetchone()
            sold_items = conn.execute(
                f"""
                SELECT oi.product_id AS product_id, SUM(oi.quantity) AS qty
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                WHERE {order_where}
                GROUP BY oi.product_id
                """,
                order_params,
            ).fetchall()
            cost_rows = conn.execute(
                """
                SELECT pi.product_id AS product_id, pi.unit_cost_paisa AS unit_cost
                FROM purchase_items pi
                JOIN purchases pu ON pu.id = pi.purchase_id
                WHERE pu.status = 'posted' AND pi.product_id IS NOT NULL
                ORDER BY COALESCE(pu.posted_at, pu.created_at) DESC, pu.id DESC, pi.id DESC
                """
            ).fetchall()
            expense_rows = conn.execute(
                f"""
                SELECT e.category AS category,
                       COUNT(*) AS entries,
                       COALESCE(SUM(e.amount_paisa), 0) AS total
                FROM expenses e
                WHERE {expense_where}
                GROUP BY e.category
                """,
                expense_params,
            ).fetchall()

        cost_map: dict[int, int] = {}
        for row in cost_rows:
            pid = int(row["product_id"])
            if pid not in cost_map:
                cost_map[pid] = int(row["unit_cost"])
        cost_of_goods = 0
        uncosted_qty = 0
        for row in sold_items:
            qty = int(row["qty"])
            pid = int(row["product_id"]) if row["product_id"] is not None else None
            unit_cost = cost_map.get(pid) if pid is not None else None
            if unit_cost is None:
                uncosted_qty += qty
            else:
                cost_of_goods += qty * unit_cost

        orders = int(sales["orders"])
        gross_sales = int(sales["gross_sales"])
        discounts = int(sales["discounts"])
        delivery = int(sales["delivery"])
        tax = int(sales["tax"])
        net_sales = gross_sales - discounts + delivery
        gross_profit = net_sales - cost_of_goods

        expenses_by_category: dict[str, int] = {}
        for row in expense_rows:
            amount = int(row["total"])
            if amount:
                expenses_by_category[str(row["category"])] = amount
        ordered_categories = [
            category for category in EXPENSE_CATEGORIES if category in expenses_by_category
        ]
        ordered_categories += sorted(
            category
            for category in expenses_by_category
            if category not in EXPENSE_CATEGORIES
        )
        total_expenses = sum(expenses_by_category.values())
        net_profit = gross_profit - total_expenses
        margin_pct = (net_profit / net_sales * 100.0) if net_sales else None

        rows: list[dict[str, object]] = [
            {"section": "Revenue", "line": "Gross Sales", "amount": gross_sales},
            {"section": "Revenue", "line": "Less: Discounts", "amount": -discounts},
            {"section": "Revenue", "line": "Delivery Charges", "amount": delivery},
            {"section": "Revenue", "line": "Net Sales", "amount": net_sales},
            {
                "section": "Cost of Sales",
                "line": "Cost of Goods Sold (estimated)",
                "amount": -cost_of_goods,
            },
            {"section": "Cost of Sales", "line": "Gross Profit", "amount": gross_profit},
        ]
        for category in ordered_categories:
            rows.append(
                {
                    "section": "Operating Expenses",
                    "line": category,
                    "amount": -expenses_by_category[category],
                }
            )
        rows.append(
            {
                "section": "Operating Expenses",
                "line": "Total Operating Expenses",
                "amount": -total_expenses,
            }
        )
        rows.append({"section": "Result", "line": "Net Profit / (Loss)", "amount": net_profit})

        symbol = self._symbol()
        columns = (
            ReportColumn("section", "Section"),
            ReportColumn("line", "Line Item"),
            ReportColumn("amount", "Amount", "money"),
        )
        summary = (
            ("Completed Sales", str(orders)),
            ("Gross Sales", format_money(gross_sales, symbol)),
            ("Discounts", format_money(discounts, symbol)),
            ("Net Sales", format_money(net_sales, symbol)),
            ("Cost of Goods Sold (Estimated)", format_money(cost_of_goods, symbol)),
            ("Gross Profit", format_money(gross_profit, symbol)),
            ("Total Operating Expenses", format_money(total_expenses, symbol)),
            ("Net Profit / (Loss)", format_money(net_profit, symbol)),
            (
                "Net Profit Margin",
                f"{margin_pct:.1f}%" if margin_pct is not None else "-",
            ),
            ("Sales Tax Collected (not revenue)", format_money(tax, symbol)),
        )
        notes: list[str] = [
            "Net Sales = Gross Sales - Discounts + Delivery Charges; sales tax collected is excluded from revenue.",
            "Cost of Goods Sold is estimated using the latest posted purchase unit cost for products with purchase history.",
            "Operating expenses are posted entries from the Expenses module; voided expenses are excluded.",
        ]
        if uncosted_qty:
            notes.append(
                f"{uncosted_qty} sold unit(s) had no purchase cost on record and are not included in Cost of Goods Sold."
            )
        return self._result(
            "profit_loss",
            "Profit & Loss",
            _period_filters(start, end),
            columns,
            rows,
            summary,
            notes,
        )

    # ---------------------------------------------------------- expense reports
    def expenses(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
        category: object = None,
        paid_from: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        start, end = _validate_range(date_from, date_to)
        clauses = ["e.status = 'posted'"]
        params: list[object] = []
        extra: list[tuple[str, str]] = []
        if start:
            clauses.append("date(e.created_at) >= ?")
            params.append(start)
        if end:
            clauses.append("date(e.created_at) <= ?")
            params.append(end)
        if category not in (None, ""):
            clean_category = _text(category)
            if clean_category not in EXPENSE_CATEGORIES:
                raise ForgeError("Select a valid expense category.")
            clauses.append("e.category = ?")
            params.append(clean_category)
            extra.append(("Category", clean_category))
        if paid_from not in (None, ""):
            method = _text(paid_from).lower()
            if method not in EXPENSE_PAID_FROM_LABELS:
                raise ForgeError("Paid from must be cash or bank.")
            clauses.append("e.paid_from = ?")
            params.append(method)
            extra.append(("Paid from", EXPENSE_PAID_FROM_LABELS[method]))
        where = " AND ".join(clauses)
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT e.*, COALESCE(u.username, '') AS created_by_name
                FROM expenses e
                LEFT JOIN users u ON u.id = e.created_by
                WHERE {where}
                ORDER BY e.created_at DESC, e.id DESC
                """,
                params,
            ).fetchall()
        rows: list[dict[str, object]] = []
        total = 0
        cash_total = 0
        bank_total = 0
        for row in grouped:
            amount = int(row["amount_paisa"])
            total += amount
            if row["paid_from"] == "cash":
                cash_total += amount
            else:
                bank_total += amount
            rows.append(
                {
                    "date": _short_datetime(row["created_at"]),
                    "category": str(row["category"]),
                    "description": str(row["description"]),
                    "payee": str(row["payee"]),
                    "paid_from": EXPENSE_PAID_FROM_LABELS.get(
                        str(row["paid_from"]), str(row["paid_from"]).title()
                    ),
                    "amount": amount,
                    "user": str(row["created_by_name"]),
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("date", "Date"),
            ReportColumn("category", "Category"),
            ReportColumn("description", "Description"),
            ReportColumn("payee", "Payee"),
            ReportColumn("paid_from", "Paid From"),
            ReportColumn("amount", "Amount", "money"),
            ReportColumn("user", "User"),
        )
        summary = (
            ("Expenses", str(len(rows))),
            ("Total", format_money(total, symbol)),
            ("Cash", format_money(cash_total, symbol)),
            ("Bank", format_money(bank_total, symbol)),
        )
        return self._result(
            "expenses",
            "Expense Summary",
            _period_filters(start, end, extra),
            columns,
            rows,
            summary,
            ("Voided expenses are excluded from this report.",),
        )

    # ------------------------------------------------------------ shift reports
    def shifts(
        self,
        actor: object,
        *,
        date_from: object = None,
        date_to: object = None,
    ) -> ReportResult:
        require_permission(actor, "reports.view")
        start, end = _validate_range(date_from, date_to)
        clauses = ["1 = 1"]
        params: list[object] = []
        if start:
            clauses.append("date(s.opened_at) >= ?")
            params.append(start)
        if end:
            clauses.append("date(s.opened_at) <= ?")
            params.append(end)
        where = " AND ".join(clauses)
        with closing(self._db.connect()) as conn:
            grouped = conn.execute(
                f"""
                SELECT s.*,
                       COALESCE(ou.username, '') AS opened_by_name,
                       COALESCE(cu.username, '') AS closed_by_name
                FROM shifts s
                LEFT JOIN users ou ON ou.id = s.opened_by
                LEFT JOIN users cu ON cu.id = s.closed_by
                WHERE {where}
                ORDER BY s.opened_at DESC, s.id DESC
                """,
                params,
            ).fetchall()
            cash_rows = conn.execute(
                "SELECT shift_id, COALESCE(SUM(amount_paisa), 0) AS total "
                "FROM cash_movements GROUP BY shift_id"
            ).fetchall()
        cash_by_shift = {int(row["shift_id"]): int(row["total"]) for row in cash_rows}
        rows: list[dict[str, object]] = []
        total_opening = 0
        total_expected = 0
        total_counted = 0
        total_difference = 0
        variance_count = 0
        for row in grouped:
            shift_id = int(row["id"])
            opening = int(row["opening_cash_paisa"])
            if row["expected_cash_paisa"] is not None:
                expected = int(row["expected_cash_paisa"])
            elif row["status"] == "open":
                expected = opening + cash_by_shift.get(shift_id, 0)
            else:
                expected = opening + cash_by_shift.get(shift_id, 0)
            counted = (
                int(row["counted_cash_paisa"])
                if row["counted_cash_paisa"] is not None
                else None
            )
            difference = (
                int(row["difference_paisa"]) if row["difference_paisa"] is not None else None
            )
            total_opening += opening
            total_expected += expected
            if counted is not None:
                total_counted += counted
            if difference is not None:
                total_difference += difference
                if difference != 0:
                    variance_count += 1
            rows.append(
                {
                    "shift": f"#{shift_id}",
                    "opened": _short_datetime(row["opened_at"]),
                    "opened_by": str(row["opened_by_name"]),
                    "closed": _short_datetime(row["closed_at"]),
                    "closed_by": str(row["closed_by_name"]),
                    "opening_cash": opening,
                    "expected_cash": expected,
                    "counted_cash": counted,
                    "difference": difference,
                    "status": SHIFT_STATUS_LABELS.get(
                        str(row["status"]), str(row["status"]).replace("_", " ").title()
                    ),
                }
            )
        symbol = self._symbol()
        columns = (
            ReportColumn("shift", "Shift"),
            ReportColumn("opened", "Opened"),
            ReportColumn("opened_by", "Opened By"),
            ReportColumn("closed", "Closed"),
            ReportColumn("closed_by", "Closed By"),
            ReportColumn("opening_cash", "Opening Cash", "money"),
            ReportColumn("expected_cash", "Expected Cash", "money"),
            ReportColumn("counted_cash", "Counted Cash", "money"),
            ReportColumn("difference", "Difference", "money"),
            ReportColumn("status", "Status"),
        )
        summary = (
            ("Shifts", str(len(rows))),
            ("Opening Cash", format_money(total_opening, symbol)),
            ("Expected Cash", format_money(total_expected, symbol)),
            ("Counted Cash", format_money(total_counted, symbol)),
            ("Total Difference", format_money(total_difference, symbol)),
            ("Shifts with Variance", str(variance_count)),
        )
        return self._result(
            "shifts",
            "Register Shifts & Variance",
            _period_filters(start, end),
            columns,
            rows,
            summary,
            ("Open shifts show expected cash from recorded cash movements.",),
        )

    # ------------------------------------------------------------- dispatch/export
    def run(self, actor: object, key: str, **filters: object) -> ReportResult:
        """Run any report by key, passing only the filters it understands."""
        require_permission(actor, "reports.view")
        definition = REPORT_BY_KEY.get(_text(key))
        if definition is None:
            raise ForgeError("Select a valid report.")
        kwargs: dict[str, object] = {}
        if definition.date_mode == "range":
            for name in ("date_from", "date_to"):
                if name in filters:
                    kwargs[name] = filters[name]
        for name in definition.filters:
            if name in filters:
                target = {
                    "expense_category": "category",
                    "expense_paid_from": "paid_from",
                }.get(name, name)
                kwargs[target] = filters[name]
        if definition.requires == "customer" and "customer_id" in filters:
            kwargs["customer_id"] = filters["customer_id"]
        if definition.requires == "employee" and "user_id" in filters:
            kwargs["user_id"] = filters["user_id"]
        return getattr(self, definition.key)(actor, **kwargs)

    def export_report(self, actor: object, report: ReportResult, path: str | Path) -> Path:
        """Write a generated report to CSV, PDF or Excel and audit the export."""
        require_permission(actor, "reports.view")
        if not isinstance(report, ReportResult):
            raise ForgeError("Generate a report before exporting it.")
        raw_path = _text(path)
        if not raw_path:
            raise ForgeError("Choose a file to export the report to.")
        target = Path(raw_path)
        suffix = target.suffix.lower()
        if suffix not in (".csv", ".pdf", ".xlsx"):
            raise ForgeError("Choose a .csv, .pdf or .xlsx file to export the report.")
        written = report.write(target)
        actor_id = getattr(actor, "id", None)
        actor_name = getattr(actor, "username", None)
        self._audit.log(
            "report.exported",
            user_id=actor_id,
            username=actor_name,
            entity_type="report",
            entity_id=report.key,
            detail=f"format={suffix.lstrip('.')}, file={written.name}",
        )
        return written
