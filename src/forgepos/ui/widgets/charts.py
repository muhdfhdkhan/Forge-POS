"""Lightweight Canvas charts for the dashboard and reports (stdlib only).

``ChartCanvas`` renders a single series as a vertical bar chart, line chart,
donut chart or horizontal bar chart. ``chart_spec_for`` turns a
``ReportResult`` into a chart specification using a small per-report mapping,
so every report can show a relevant diagram without changing its text/CSV/PDF
output.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Mapping
from dataclasses import dataclass
from tkinter import font as tkfont

from forgepos.core.money import format_money
from forgepos.ui.theme import COLORS

CHART_COLORS: tuple[str, ...] = (
    "#176B45",  # primary green
    "#315B78",  # secondary blue
    "#C9822B",  # amber
    "#6B5B95",  # muted purple
    "#3E8E9A",  # teal
    "#B43B35",  # muted red
    "#8A6D3B",  # bronze
    "#5D7F4E",  # olive
)

GRID_COLOR = "#E4EAF0"
TRACK_COLOR = "#EEF3F7"

# report key -> (chart kind, label column key, value column key)
REPORT_CHART_COLUMNS: dict[str, tuple[str, str, str]] = {
    "daily_sales": ("bar", "day", "total"),
    "sales_by_order_type": ("donut", "order_type", "total"),
    "sales_by_product": ("hbar", "product", "gross"),
    "sales_by_category": ("donut", "category", "gross"),
    "sales_by_cashier": ("bar", "cashier", "total"),
    "payment_methods": ("donut", "method", "amount"),
    "discounts": ("bar", "invoice", "discount"),
    "purchases": ("hbar", "supplier", "total"),
    "purchase_items": ("hbar", "item", "line_total"),
    "supplier_balances": ("hbar", "supplier", "balance"),
    "stock_on_hand": ("hbar", "product", "stock_value"),
    "low_stock": ("hbar", "product", "stock_qty"),
    "customer_balances": ("hbar", "customer", "balance"),
    "employee_advances": ("hbar", "employee", "balance"),
    "expenses": ("donut", "category", "amount"),
    "customer_ledger": ("line", "date", "balance"),
    "employee_ledger": ("line", "date", "balance"),
}


@dataclass(frozen=True)
class ChartSpec:
    """A single chart series ready for ``ChartCanvas``."""

    kind: str  # bar | line | donut | hbar
    labels: tuple[str, ...]
    values: tuple[float, ...]
    unit: str = "money"  # money | int | percent | number
    title: str = ""
    symbol: str = "Rs."

    @property
    def has_data(self) -> bool:
        return any(value > 0 for value in self.values)


def _number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.replace(",", "").strip())
        except ValueError:
            return None
    return None


def _unit_for(column: object) -> str:
    kind = str(getattr(column, "kind", "text"))
    if kind in ("money", "int", "percent"):
        return kind
    return "number"


def chart_spec_for(report: object) -> ChartSpec | None:
    """Build the chart spec for a report result, or ``None`` if it has no chart.

    Reports with many ranked rows are aggregated by label and limited to the
    top entries so the canvas stays readable. Rows with non-numeric or
    non-positive values are skipped.
    """
    key = str(getattr(report, "key", ""))
    mapping = REPORT_CHART_COLUMNS.get(key)
    if mapping is None:
        return None
    kind, label_key, value_key = mapping
    rows = tuple(getattr(report, "rows", ()) or ())
    columns = {str(getattr(col, "key", "")): col for col in getattr(report, "columns", ()) or ()}
    value_column = columns.get(value_key)
    unit = _unit_for(value_column)
    symbol = str(getattr(report, "symbol", "Rs.") or "Rs.")

    pairs: list[tuple[str, float]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        raw_value = _number(row.get(value_key))  # type: ignore[arg-type]
        if raw_value is None or raw_value <= 0:
            continue
        label = str(row.get(label_key) or "—").strip() or "—"
        pairs.append((label, raw_value))
    if not pairs:
        return None

    if kind in ("donut", "hbar"):
        grouped: dict[str, float] = {}
        for label, value in pairs:
            grouped[label] = grouped.get(label, 0.0) + value
        ordered = sorted(grouped.items(), key=lambda item: (-item[1], item[0].lower()))
        if kind == "donut" and len(ordered) > 6:
            head = ordered[:5]
            other = sum(value for _label, value in ordered[5:])
            ordered = head + [("Other", other)]
        elif kind == "hbar" and len(ordered) > 10:
            ordered = ordered[:10]
        labels = tuple(label for label, _value in ordered)
        values = tuple(value for _label, value in ordered)
    else:
        if kind == "bar" and len(pairs) > 14:
            pairs = pairs[-14:]
        elif kind == "line" and len(pairs) > 24:
            pairs = pairs[-24:]
        labels = tuple(label for label, _value in pairs)
        values = tuple(value for _label, value in pairs)

    return ChartSpec(
        kind=kind,
        labels=labels,
        values=values,
        unit=unit,
        title=str(getattr(report, "title", "") or ""),
        symbol=symbol,
    )


def _compact_number(value: float, unit: str) -> str:
    if unit == "money":
        rupees = value / 100.0
        magnitude = abs(rupees)
        if magnitude >= 10_000_000:
            return f"{rupees / 10_000_000:.1f}Cr"
        if magnitude >= 100_000:
            return f"{rupees / 1_000:.0f}k"
        if magnitude >= 10_000:
            return f"{rupees / 1_000:.1f}k"
        if magnitude >= 100 or rupees == int(rupees):
            return f"{rupees:,.0f}"
        return f"{rupees:,.2f}"
    if unit == "int":
        return f"{int(round(value)):,}"
    if unit == "percent":
        return f"{value:.1f}%"
    if value == int(value):
        return f"{int(value):,}"
    return f"{value:,.2f}"


def _full_number(value: float, unit: str, symbol: str) -> str:
    if unit == "money":
        return format_money(int(round(value)), symbol)
    if unit == "int":
        return f"{int(round(value)):,}"
    if unit == "percent":
        return f"{value:.1f}%"
    if value == int(value):
        return f"{int(value):,}"
    return f"{value:,.2f}"


def _nice_ceiling(value: float) -> float:
    """Round a positive maximum up to a clean 1/2/5 grid value."""
    if value <= 0:
        return 1.0
    exponent = 0
    scaled = value
    while scaled >= 10:
        scaled /= 10.0
        exponent += 1
    while scaled < 1:
        scaled *= 10.0
        exponent -= 1
    if scaled <= 1:
        nice = 1.0
    elif scaled <= 2:
        nice = 2.0
    elif scaled <= 2.5:
        nice = 2.5
    elif scaled <= 5:
        nice = 5.0
    else:
        nice = 10.0
    return nice * (10.0**exponent)


def _truncate_to_width(text: str, font: tkfont.Font, max_width: int) -> str:
    if max_width <= 8:
        return ""
    if font.measure(text) <= max_width:
        return text
    ellipsis = "…"
    trimmed = text
    while len(trimmed) > 1 and font.measure(trimmed + ellipsis) > max_width:
        trimmed = trimmed[:-1]
    return trimmed.rstrip() + ellipsis if trimmed else "…"


class ChartCanvas(tk.Canvas):
    """A responsive Canvas chart; call ``set_spec`` to change the data."""

    def __init__(self, parent: tk.Misc, *, height: int = 190, **kwargs: object) -> None:
        super().__init__(
            parent,
            bg=COLORS["workspace"],
            highlightthickness=0,
            bd=0,
            height=height,
            **kwargs,
        )
        self._spec: ChartSpec | None = None
        self._font = tkfont.Font(family="Segoe UI", size=8)
        self._font_bold = tkfont.Font(family="Segoe UI", size=8, weight="bold")
        self._font_label = tkfont.Font(family="Segoe UI", size=9)
        self._font_empty = tkfont.Font(family="Segoe UI", size=9)
        self.bind("<Configure>", lambda _event: self._draw())

    def set_spec(self, spec: ChartSpec | None) -> None:
        self._spec = spec
        self._draw()

    @property
    def spec(self) -> ChartSpec | None:
        return self._spec

    # ----------------------------------------------------------------- drawing
    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        height = self.winfo_height()
        if width < 30 or height < 30:
            return
        spec = self._spec
        if spec is None or not spec.labels or not spec.has_data:
            self.create_text(
                width / 2,
                height / 2,
                text="No data to chart yet",
                fill=COLORS["muted"],
                font=self._font_empty,
            )
            return
        if spec.kind == "donut":
            self._draw_donut(spec, width, height)
        elif spec.kind == "hbar":
            self._draw_hbar(spec, width, height)
        elif spec.kind == "line":
            self._draw_vertical(spec, width, height, line=True)
        else:
            self._draw_vertical(spec, width, height, line=False)

    def _draw_vertical(
        self, spec: ChartSpec, width: int, height: int, *, line: bool
    ) -> None:
        left, right, top, bottom = 54.0, 12.0, 20.0, 26.0
        plot_w = max(1.0, width - left - right)
        plot_h = max(1.0, height - top - bottom)
        baseline = top + plot_h
        ymax = _nice_ceiling(max(spec.values))

        # Grid lines and y-axis labels.
        for step in range(4, -1, -1):
            y = top + plot_h * (step / 4.0)
            self.create_line(left, y, width - right, y, fill=GRID_COLOR)
            tick = _compact_number(ymax * step / 4.0, spec.unit)
            self.create_text(
                left - 6,
                y,
                text=tick,
                anchor="e",
                fill=COLORS["muted"],
                font=self._font,
            )
        self.create_line(left, baseline, width - right, baseline, fill=COLORS["border"])

        count = len(spec.values)
        max_slot = 92.0
        if line:
            if count == 1:
                xs = [left + plot_w / 2.0]
            else:
                xs = [left + plot_w * (index / (count - 1)) for index in range(count)]
        else:
            slot = min(max_slot, plot_w / count)
            offset = (plot_w - slot * count) / 2.0
            xs = [left + offset + slot * (index + 0.5) for index in range(count)]
            slot_width = slot

        def y_for(value: float) -> float:
            return baseline - (value / ymax) * plot_h

        if line:
            points: list[float] = []
            for x, value in zip(xs, spec.values):
                points.extend([x, y_for(value)])
            if count > 1:
                area = [xs[0], baseline, *points, xs[-1], baseline]
                self.create_polygon(area, fill="#DDEFE3", outline="")
                self.create_line(*points, fill=COLORS["primary"], width=2, smooth=False)
            for index, (x, value) in enumerate(zip(xs, spec.values)):
                y = y_for(value)
                self.create_oval(
                    x - 3.5, y - 3.5, x + 3.5, y + 3.5,
                    fill=COLORS["primary"], outline=COLORS["white"], width=1,
                )
                show_value = count <= 8 or index in (0, count - 1)
                if not show_value and value == max(spec.values):
                    show_value = True
                if show_value:
                    self.create_text(
                        x,
                        max(9.0, y - 9),
                        text=_compact_number(value, spec.unit),
                        fill=COLORS["text"],
                        font=self._font,
                    )
        else:
            bar_width = max(4.0, min(48.0, slot_width * 0.62))
            for index, (x, value) in enumerate(zip(xs, spec.values)):
                y = y_for(value)
                self.create_rectangle(
                    x - bar_width / 2.0,
                    y,
                    x + bar_width / 2.0,
                    baseline - 1,
                    fill=COLORS["primary"],
                    outline="",
                )
                if slot_width >= 26 or count <= 14:
                    self.create_text(
                        x,
                        max(9.0, y - 8),
                        text=_compact_number(value, spec.unit),
                        fill=COLORS["text"],
                        font=self._font,
                    )

        # X labels.
        label_step = 1
        slot_width = min(max_slot, plot_w / count) if not line else (
            plot_w / max(1, count - 1) if count > 1 else plot_w
        )
        if slot_width < 34:
            label_step = 2 if slot_width >= 20 else max(1, int(34 / max(1.0, slot_width)) + 1)
        for index, (x, label) in enumerate(zip(xs, spec.labels)):
            if index % label_step:
                continue
            available = int(max(24, (slot_width if not line else slot_width) * label_step)) - 4
            text = _truncate_to_width(label, self._font, available)
            if text:
                self.create_text(
                    x,
                    baseline + 13,
                    text=text,
                    fill=COLORS["muted"],
                    font=self._font,
                )

    def _draw_donut(self, spec: ChartSpec, width: int, height: int) -> None:
        total = sum(spec.values)
        size = max(70.0, min(height - 20.0, width * 0.44))
        cx = 16.0 + size / 2.0
        cy = height / 2.0
        outer = size / 2.0
        thickness = max(12.0, outer * 0.38)
        bbox = (cx - outer, cy - outer, cx + outer, cy + outer)

        positive = [value for value in spec.values if value > 0]
        start = 90.0
        for index, value in enumerate(spec.values):
            if value <= 0:
                continue
            extent = -359.9 if len(positive) == 1 else -360.0 * (value / total)
            self.create_arc(
                *bbox,
                start=start,
                extent=extent,
                style="arc",
                outline=CHART_COLORS[index % len(CHART_COLORS)],
                width=thickness,
            )
            start += extent
        self.create_text(
            cx, cy - 7, text=_compact_number(total, spec.unit),
            fill=COLORS["text"], font=self._font_bold,
        )
        self.create_text(
            cx, cy + 9, text="Total", fill=COLORS["muted"], font=self._font
        )

        # Legend on the right.
        legend_left = cx + outer + 18.0
        legend_width = max(60.0, width - legend_left - 8.0)
        count = len(spec.labels)
        row_h = min(26.0, max(15.0, (height - 16.0) / max(1, count)))
        start_y = cy - (row_h * count) / 2.0 + row_h / 2.0
        for index, (label, value) in enumerate(zip(spec.labels, spec.values)):
            y = start_y + row_h * index
            color = CHART_COLORS[index % len(CHART_COLORS)]
            self.create_rectangle(
                legend_left, y - 4.5, legend_left + 9, y + 4.5, fill=color, outline=""
            )
            value_text = _full_number(value, spec.unit, spec.symbol)
            value_width = self._font.measure(value_text)
            self.create_text(
                width - 8, y, text=value_text, anchor="e",
                fill=COLORS["text"], font=self._font_bold,
            )
            label_width = int(legend_width - value_width - 24)
            label_text = _truncate_to_width(label, self._font_label, max(10, label_width))
            if label_text:
                self.create_text(
                    legend_left + 15, y, text=label_text, anchor="w",
                    fill=COLORS["muted"], font=self._font_label,
                )

    def _draw_hbar(self, spec: ChartSpec, width: int, height: int) -> None:
        count = len(spec.values)
        value_texts = [_compact_number(value, spec.unit) for value in spec.values]
        value_col = max(self._font.measure(text) for text in value_texts) + 14
        label_col = min(max(78.0, width * 0.34), max(60.0, width - value_col - 50.0))
        bar_left = label_col + 10.0
        bar_right = width - value_col - 6.0
        if bar_right - bar_left < 20:
            bar_left = label_col * 0.7
            bar_right = width - value_col - 2.0
        plot_h = max(1.0, height - 12.0)
        row_h = plot_h / count
        bar_h = max(4.0, min(20.0, row_h * 0.58))
        top = 6.0

        max_value = max(spec.values)
        for index, (label, value) in enumerate(zip(spec.labels, spec.values)):
            row_top = top + row_h * index
            cy = row_top + row_h / 2.0
            text = _truncate_to_width(label, self._font_label, int(label_col) - 2)
            if text:
                self.create_text(
                    label_col, cy, text=text, anchor="e",
                    fill=COLORS["muted"], font=self._font_label,
                )
            self.create_rectangle(
                bar_left, cy - bar_h / 2.0, bar_right, cy + bar_h / 2.0,
                fill=TRACK_COLOR, outline="",
            )
            filled = max(2.0, (bar_right - bar_left) * (value / max_value))
            self.create_rectangle(
                bar_left, cy - bar_h / 2.0, bar_left + filled, cy + bar_h / 2.0,
                fill=CHART_COLORS[index % len(CHART_COLORS)], outline="",
            )
            self.create_text(
                width - 4, cy, text=value_texts[index], anchor="e",
                fill=COLORS["text"], font=self._font_bold,
            )
