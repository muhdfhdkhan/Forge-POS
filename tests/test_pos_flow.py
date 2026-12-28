"""Tests for POS table lookup and kitchen slip status helpers (no Tk window)."""

from __future__ import annotations

from types import SimpleNamespace

from forgepos.modules.orders import TableInfo
from forgepos.ui.pages.pos_page import (
    find_table_by_number,
    format_order_time,
    table_number_key,
)
from forgepos.ui.widgets import kitchen_print_status

TABLES = [
    TableInfo(id=1, name="T-01", capacity=4, is_active=True),
    TableInfo(id=2, name="T-02", capacity=4, is_active=True),
    TableInfo(
        id=3,
        name="T-03",
        capacity=4,
        is_active=True,
        open_order_id=42,
        open_order_no="ORD-00042",
    ),
]


def test_typed_table_numbers_normalise_to_table_names() -> None:
    assert table_number_key("3") == "T-03"
    assert table_number_key("03") == "T-03"
    assert table_number_key("T-3") == "T-03"
    assert table_number_key("t3") == "T-03"
    assert table_number_key("T-03") == "T-03"
    assert table_number_key("Table 3") == "T-03"
    assert table_number_key("  table   03 ") == "T-03"
    assert table_number_key("#3") == "T-03"
    assert table_number_key("") is None
    assert table_number_key("patio") is None


def test_find_table_by_number_matches_names_and_numbers() -> None:
    assert find_table_by_number(TABLES, "1").id == 1
    assert find_table_by_number(TABLES, "t-02").id == 2
    assert find_table_by_number(TABLES, "Table 03").name == "T-03"
    occupied = find_table_by_number(TABLES, "3")
    assert occupied is not None and occupied.is_occupied
    assert occupied.open_order_no == "ORD-00042"
    assert find_table_by_number(TABLES, "9") is None
    assert find_table_by_number(TABLES, " ") is None
    # Exact custom table names still match even without a number.
    custom = [TableInfo(id=7, name="Patio A", capacity=6, is_active=True)]
    assert find_table_by_number(custom, "patio a").id == 7


def test_kitchen_print_status_messages() -> None:
    order = SimpleNamespace(order_no="ORD-00007", display_ref="ORD-00007")
    printed = SimpleNamespace(status="printed", printer_name="Kitchen 80mm", error="")
    message, is_error = kitchen_print_status(order, printed)
    assert not is_error and "ORD-00007" in message and "Kitchen 80mm" in message

    preview = SimpleNamespace(status="preview", printer_name="", error="")
    message, is_error = kitchen_print_status(order, preview)
    assert not is_error and "Settings > Printing" in message

    failed = SimpleNamespace(status="failed", printer_name="Kitchen 80mm", error="offline")
    message, is_error = kitchen_print_status(order, failed)
    assert is_error and "offline" in message


def test_format_order_time_renders_short_times() -> None:
    assert format_order_time("2026-12-28 21:05:30") == "9:05 PM"
    assert format_order_time("2026-12-28 09:05") == "9:05 AM"
    assert format_order_time("2026-12-28T14:30:00") == "2:30 PM"
    assert format_order_time("") == "—"
    assert format_order_time(None) == "—"
    assert format_order_time("not a date") == "not a date"
