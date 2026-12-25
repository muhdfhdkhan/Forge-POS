"""Tests for register shifts: opening, cash reconciliation, closing and auto-close."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime
from types import SimpleNamespace

import pytest

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.modules.register import RegisterService
from forgepos.modules.settings import SettingsService


@pytest.fixture()
def register(db: Database, audit: AuditRepository) -> RegisterService:
    return RegisterService(db, audit, SettingsService(db, audit))


def restricted_actor() -> SimpleNamespace:
    return SimpleNamespace(id=903, username="cashier1", role="cashier", permissions=frozenset())


def active_actor(admin) -> SimpleNamespace:
    return SimpleNamespace(id=admin.id, username=admin.username, role="cashier", permissions=frozenset({"shifts.manage"}))


def add_movement(db: Database, shift_id: int, movement_type: str, amount_paisa: int, *, user_id: int | None = None) -> None:
    with closing(db.connect()) as conn:
        with conn:
            conn.execute(
                "INSERT INTO cash_movements (shift_id, movement_type, amount_paisa, note, created_by) VALUES (?, ?, ?, ?, ?)",
                (shift_id, movement_type, amount_paisa, f"test {movement_type}", user_id),
            )


# -------------------------------------------------------------------- opening
def test_open_shift_records_opening_cash_and_audit(register: RegisterService, admin, audit_actions) -> None:
    shift = register.open_shift(active_actor(admin), 500000)
    assert shift.status == "open"
    assert shift.is_open is True
    assert shift.status_label == "Open"
    assert shift.opened_by == admin.id
    assert shift.opened_by_name == "Administrator"
    assert shift.opening_cash_paisa == 500000
    assert shift.closed_at is None
    assert shift.opened_at
    assert register.get_open_shift().id == shift.id
    assert audit_actions()[-1] == "shift.opened"


def test_open_shift_requires_permission(register: RegisterService) -> None:
    with pytest.raises(PermissionDenied):
        register.open_shift(restricted_actor(), 0)
    assert register.get_open_shift() is None


def test_open_shift_validates_opening_cash(register: RegisterService, admin) -> None:
    actor = active_actor(admin)
    for bad in (-1, "abc", True, None):
        with pytest.raises(ForgeError, match="Opening cash must be zero or more"):
            register.open_shift(actor, bad)
    with pytest.raises(ForgeError, match="Opening cash must be zero or more"):
        register.open_shift(actor, "-5")


def test_only_one_open_shift_is_allowed(register: RegisterService, admin) -> None:
    register.open_shift(active_actor(admin), 10000)
    with pytest.raises(ForgeError, match="already open"):
        register.open_shift(active_actor(admin), 20000)
    assert len(register.list_shifts()) == 1


# ------------------------------------------------------------- expected cash
def test_expected_cash_is_opening_plus_recorded_movements(register: RegisterService, admin, db: Database) -> None:
    shift = register.open_shift(active_actor(admin), 500000)
    add_movement(db, shift.id, "sale", 120000)
    add_movement(db, shift.id, "sale", 30500)
    add_movement(db, shift.id, "expense", -20000)
    add_movement(db, shift.id, "withdrawal", -100000)

    assert register.expected_cash(shift.id) == 500000 + 120000 + 30500 - 20000 - 100000
    assert register.cash_sales_total(shift.id) == 150500
    rows = register.list_cash_movements(shift.id)
    assert [row.type_label for row in rows] == ["Cash sale", "Cash sale", "Expense", "Cash out"]
    assert register.get_shift(shift.id).opening_cash_paisa == 500000


# -------------------------------------------------------------------- closing
def test_close_shift_with_matching_cash(register: RegisterService, admin, db: Database, audit_actions) -> None:
    shift = register.open_shift(active_actor(admin), 500000)
    add_movement(db, shift.id, "sale", 120000)

    closed = register.close_shift(active_actor(admin), 620000)
    assert closed.status == "closed"
    assert closed.status_label == "Closed"
    assert closed.is_open is False
    assert closed.closed_by == admin.id
    assert closed.closed_by_name == "Administrator"
    assert closed.closed_at is not None
    assert closed.expected_cash_paisa == 620000
    assert closed.counted_cash_paisa == 620000
    assert closed.difference_paisa == 0
    assert closed.close_reason == "manual"
    assert closed.closing_note == ""
    assert register.get_open_shift() is None
    assert audit_actions()[-1] == "shift.closed"
    assert register.list_shifts()[0].id == shift.id


def test_close_shift_with_variance_requires_note(register: RegisterService, admin, db: Database) -> None:
    shift = register.open_shift(active_actor(admin), 500000)
    add_movement(db, shift.id, "sale", 100000)

    # Short by 500.00 without a note -> refused, shift stays open.
    with pytest.raises(ForgeError, match="Enter a note explaining the difference"):
        register.close_shift(active_actor(admin), 550000)
    assert register.get_open_shift().id == shift.id

    closed = register.close_shift(active_actor(admin), 550000, note="  Rs. 500 short, cashier to cover  ")
    assert closed.status == "closed"
    assert closed.expected_cash_paisa == 600000
    assert closed.counted_cash_paisa == 550000
    assert closed.difference_paisa == -50000
    assert closed.closing_note == "Rs. 500 short, cashier to cover"


def test_overage_also_requires_note(register: RegisterService, admin) -> None:
    register.open_shift(active_actor(admin), 10000)
    with pytest.raises(ForgeError, match="note"):
        register.close_shift(active_actor(admin), 10500)
    closed = register.close_shift(active_actor(admin), 10500, note="Extra coin found")
    assert closed.difference_paisa == 500
    assert closed.closing_note == "Extra coin found"


def test_close_shift_without_open_shift_raises(register: RegisterService, admin) -> None:
    with pytest.raises(ForgeError, match="No register shift is open"):
        register.close_shift(active_actor(admin), 0)


def test_close_shift_requires_permission_and_valid_count(register: RegisterService, admin) -> None:
    register.open_shift(active_actor(admin), 10000)
    with pytest.raises(PermissionDenied):
        register.close_shift(restricted_actor(), 10000)
    with pytest.raises(ForgeError, match="Counted cash must be zero or more"):
        register.close_shift(active_actor(admin), -1)
    assert register.get_open_shift() is not None

    register.close_shift(active_actor(admin), 10000)
    with pytest.raises(ForgeError, match="No register shift is open"):
        register.close_shift(active_actor(admin), 10000)


# ----------------------------------------------------------------- auto-close
def configure_auto_close(db: Database, audit: AuditRepository, admin, *, closing="23:00", grace=15) -> None:
    SettingsService(db, audit).update(
        admin,
        {"auto_close_enabled": "1", "closing_time": closing, "auto_close_grace_minutes": grace},
    )


def set_opened_at(db: Database, shift_id: int, value: datetime) -> None:
    with closing(db.connect()) as conn:
        with conn:
            conn.execute(
                "UPDATE shifts SET opened_at = ? WHERE id = ?",
                (value.strftime("%Y-%m-%d %H:%M:%S"), shift_id),
            )


def test_auto_close_does_nothing_when_disabled(register: RegisterService, admin, db: Database) -> None:
    shift = register.open_shift(active_actor(admin), 50000)
    set_opened_at(db, shift.id, datetime(2026, 3, 1, 9, 0, 0))
    assert register.check_auto_close(datetime(2026, 3, 1, 23, 59, 0)) is None
    assert register.get_open_shift().id == shift.id


def test_auto_close_respects_closing_time_and_grace(
    register: RegisterService, admin, db: Database, audit: AuditRepository
) -> None:
    configure_auto_close(db, audit, admin, closing="23:00", grace=15)
    shift = register.open_shift(active_actor(admin), 50000)
    add_movement(db, shift.id, "sale", 25000)
    set_opened_at(db, shift.id, datetime(2026, 3, 1, 10, 0, 0))

    # Before closing time, and during the grace period -> still open.
    assert register.check_auto_close(datetime(2026, 3, 1, 22, 59, 59)) is None
    assert register.check_auto_close(datetime(2026, 3, 1, 23, 14, 59)) is None
    assert register.get_open_shift().id == shift.id

    # Grace period elapsed -> auto-closed without inventing a counted amount.
    closed = register.check_auto_close(datetime(2026, 3, 1, 23, 15, 0))
    assert closed is not None
    assert closed.status == "auto_closed"
    assert closed.status_label == "Auto-closed"
    assert closed.is_open is False
    assert closed.closed_at == "2026-03-01 23:15:00"
    assert closed.expected_cash_paisa == 75000
    assert closed.counted_cash_paisa is None
    assert closed.difference_paisa is None
    assert closed.closed_by is None
    assert closed.closed_by_name == ""
    assert closed.close_reason == "auto"
    assert "not entered" in closed.closing_note
    assert register.get_open_shift() is None
    assert register.check_auto_close(datetime(2026, 3, 1, 23, 30, 0)) is None


def test_auto_close_writes_system_audit_event(
    register: RegisterService, admin, db: Database, audit: AuditRepository, audit_rows
) -> None:
    configure_auto_close(db, audit, admin, closing="23:00", grace=0)
    shift = register.open_shift(active_actor(admin), 10000)
    set_opened_at(db, shift.id, datetime(2026, 3, 1, 9, 0, 0))

    register.check_auto_close(datetime(2026, 3, 1, 23, 0, 0))
    row = audit_rows()[-1]
    assert row["action"] == "shift.auto_closed"
    assert row["username"] == "system"
    assert row["user_id"] is None
    assert row["entity_type"] == "shift"
    assert row["entity_id"] == str(shift.id)
    assert "expected=100.00" in row["detail"]


def test_shift_opened_after_cutoff_is_not_auto_closed(
    register: RegisterService, admin, db: Database, audit: AuditRepository
) -> None:
    configure_auto_close(db, audit, admin, closing="23:00", grace=0)
    shift = register.open_shift(active_actor(admin), 10000)
    set_opened_at(db, shift.id, datetime(2026, 3, 1, 23, 10, 0))

    assert register.check_auto_close(datetime(2026, 3, 1, 23, 20, 0)) is None
    assert register.get_open_shift().id == shift.id

    # The following day's cutoff does close it.
    closed = register.check_auto_close(datetime(2026, 3, 2, 23, 0, 0))
    assert closed is not None
    assert closed.status == "auto_closed"


def test_auto_close_without_open_shift_is_a_noop(
    register: RegisterService, admin, db: Database, audit: AuditRepository
) -> None:
    configure_auto_close(db, audit, admin, closing="23:00", grace=0)
    assert register.check_auto_close(datetime(2026, 3, 1, 23, 30, 0)) is None


def test_new_shift_can_open_after_auto_close(
    register: RegisterService, admin, db: Database, audit: AuditRepository
) -> None:
    configure_auto_close(db, audit, admin, closing="23:00", grace=0)
    first = register.open_shift(active_actor(admin), 10000)
    set_opened_at(db, first.id, datetime(2026, 3, 1, 9, 0, 0))
    register.check_auto_close(datetime(2026, 3, 1, 23, 0, 0))

    second = register.open_shift(active_actor(admin), 20000)
    assert second.id != first.id
    assert register.list_shifts()[0].id == second.id  # open shift listed first
    statuses = {shift.id: shift.status for shift in register.list_shifts()}
    assert statuses == {first.id: "auto_closed", second.id: "open"}


def test_shift_history_keeps_previous_closed_shifts(register: RegisterService, admin) -> None:
    first = register.open_shift(active_actor(admin), 10000)
    closed_first = register.close_shift(active_actor(admin), 10000)
    second = register.open_shift(active_actor(admin), 20000)

    history = register.list_shifts()
    assert [shift.id for shift in history] == [second.id, first.id]
    assert closed_first.status == "closed"
    assert history[1].status == "closed"
    with pytest.raises(ForgeError, match="not found"):
        register.get_shift(9999)
