"""Tests for report chart specifications (no Tk window needed)."""

from __future__ import annotations

from types import SimpleNamespace

from forgepos.modules.reports import ReportColumn, ReportResult
from forgepos.ui.widgets.charts import ChartSpec, chart_spec_for


def make_report(key: str, columns: tuple[ReportColumn, ...], rows: tuple[dict, ...]) -> ReportResult:
    return ReportResult(
        key=key,
        title="Test Report",
        generated_at="2026-12-28 10:00:00",
        filters=(),
        columns=columns,
        rows=rows,
        symbol="Rs.",
    )


def test_chart_spec_maps_known_reports_and_ignores_unknown_or_empty() -> None:
    unknown = make_report(
        "voided_sales",
        (ReportColumn("total", "Total", "money"),),
        ({"total": 1000},),
    )
    assert chart_spec_for(unknown) is None

    empty = make_report(
        "sales_by_category",
        (ReportColumn("category", "Category"), ReportColumn("gross", "Gross", "money")),
        (),
    )
    assert chart_spec_for(empty) is None

    zero_only = make_report(
        "payment_methods",
        (ReportColumn("method", "Method"), ReportColumn("amount", "Amount", "money")),
        ({"method": "Cash", "amount": 0}, {"method": "Card", "amount": 0}),
    )
    assert chart_spec_for(zero_only) is None


def test_chart_spec_for_hbar_ranks_aggregates_and_limits_rows() -> None:
    columns = (
        ReportColumn("product", "Product"),
        ReportColumn("gross", "Gross", "money"),
    )
    rows = tuple(
        {"product": f"Item {index}", "gross": (10 - index) * 10000}
        for index in range(12)
    ) + ({"product": "Item 0", "gross": 5000}, {"product": "Item 11", "gross": 1000})
    spec = chart_spec_for(make_report("sales_by_product", columns, rows))
    assert isinstance(spec, ChartSpec)
    assert spec.kind == "hbar"
    assert spec.unit == "money"
    assert len(spec.labels) == 10
    assert spec.labels[0] == "Item 0" and spec.values[0] == 105000
    assert spec.values[-1] == 10000  # negative rows are skipped; top 10 kept
    assert list(spec.values) == sorted(spec.values, reverse=True)
    assert "Item 11" not in spec.labels


def test_chart_spec_for_donut_groups_the_tail_as_other() -> None:
    category_columns = (
        ReportColumn("category", "Category"),
        ReportColumn("gross", "Gross", "money"),
    )
    category_rows = tuple(
        {"category": f"Cat {index}", "gross": (10 - index) * 1000}
        for index in range(8)
    ) + ({"category": "Cat 0", "gross": 500}, {"category": "Cat 7", "gross": 100})
    donut = chart_spec_for(make_report("sales_by_category", category_columns, category_rows))
    assert donut is not None and donut.kind == "donut"
    # Cat 0..7 totals: 10500, 9000, 8000, 7000, 6000, 5000, 4000, 3100.
    assert donut.labels == ("Cat 0", "Cat 1", "Cat 2", "Cat 3", "Cat 4", "Other")
    assert donut.values == (10500.0, 9000.0, 8000.0, 7000.0, 6000.0, 12100.0)
    assert round(sum(donut.values)) == 52600


def test_chart_spec_for_line_and_bar_reports_keep_order_and_units() -> None:
    ledger = make_report(
        "customer_ledger",
        (
            ReportColumn("date", "Date"),
            ReportColumn("balance", "Balance", "money"),
        ),
        (
            {"date": "2026-12-01", "balance": 0},
            {"date": "2026-12-02", "balance": 50000},
            {"date": "2026-12-03", "balance": 25000},
        ),
    )
    line = chart_spec_for(ledger)
    assert line is not None
    assert line.kind == "line"
    assert line.labels == ("2026-12-02", "2026-12-03")
    assert line.values == (50000.0, 25000.0)

    daily = make_report(
        "daily_sales",
        (
            ReportColumn("day", "Date"),
            ReportColumn("total", "Net Sales", "money"),
        ),
        (
            {"day": "2026-12-01", "total": 100000},
            {"day": "2026-12-02", "total": 150000},
        ),
    )
    bar = chart_spec_for(daily)
    assert bar is not None
    assert bar.kind == "bar" and bar.unit == "money"
    assert bar.labels == ("2026-12-01", "2026-12-02")
    assert bar.values == (100000.0, 150000.0)

    low_stock = make_report(
        "low_stock",
        (
            ReportColumn("product", "Product"),
            ReportColumn("stock_qty", "Stock Qty", "int"),
        ),
        ({"product": "Pizza", "stock_qty": 2},),
    )
    hbar = chart_spec_for(low_stock)
    assert hbar is not None
    assert hbar.kind == "hbar" and hbar.unit == "int"
    assert hbar.values == (2.0,)


def test_chart_spec_handles_non_numeric_values_gracefully() -> None:
    report = SimpleNamespace(
        key="sales_by_cashier",
        title="Cashiers",
        symbol="Rs.",
        columns=(
            SimpleNamespace(key="cashier", kind="text"),
            SimpleNamespace(key="total", kind="money"),
        ),
        rows=(
            {"cashier": "Ali", "total": "not-a-number"},
            {"cashier": "Sara", "total": 25000},
        ),
    )
    spec = chart_spec_for(report)
    assert spec is not None
    assert spec.labels == ("Sara",)
    assert spec.values == (25000.0,)
