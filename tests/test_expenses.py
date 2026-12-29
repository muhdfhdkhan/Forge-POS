"""Tests for the dedicated expenses module: record, edit, void and listing."""

from __future__ import annotations

from contextlib import closing
from types import SimpleNamespace

import pytest

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.modules.expenses import (
    EXPENSE_CATEGORIES,
    EXPENSE_STATUS_LABELS,
    Expense,
    ExpenseService,
)
from forgepos.modules.register import RegisterService
from forgepos.modules.settings import SettingsService

OPENING_CASH = 500000  # Rs. 5,000.00


class Shop:
    def __init__(self, db: Database, audit: AuditRepository, admin, *, open_shift: bool = True) -> None:
        self.db = db
        self.audit = audit
        self.admin = admin
        self.settings = SettingsService(db, audit)
        self.register = RegisterService(db, audit, self.settings)
        self.expenses = ExpenseService(db, audit)
        self.shift = self.register.open_shift(admin, OPENING_CASH) if open_shift else None

    def rows(self, sql: str, params: tuple = ()) -> list[dict]:
        with closing(self.db.connect()) as conn:
            return [dict(row) for row in conn.execute(sql, params)]

    def movements(self, reference_id: int) -> list[dict]:
        return self.rows(
            "SELECT * FROM cash_movements WHERE reference_type LIKE 'expense%' AND reference_id = ? ORDER BY id",
            (reference_id,),
        )


@pytest.fixture()
def shop(db: Database, audit: AuditRepository, admin) -> Shop:
    return Shop(db, audit, admin)


def actor_with(*permissions: str, actor_id: int = 981) -> SimpleNamespace:
    return SimpleNamespace(
        id=actor_id, username="limited", role="cashier", permissions=frozenset(permissions)
    )


def test_module_exports_and_record_expense(shop: Shop, audit_actions) -> None:
    assert "Rent" in EXPENSE_CATEGORIES
    assert EXPENSE_STATUS_LABELS == {"posted": "Posted", "void": "Void"}
    expense = shop.expenses.record_expense(
        shop.admin,
        category="Gas",
        description="Cylinder refill",
        amount_paisa=180000,
        paid_from="cash",
        payee="Gas Depot",
        notes="Morning delivery",
    )
    assert isinstance(expense, Expense)
    assert expense.status == "posted"
    assert expense.status_label == "Posted"
    assert not expense.is_void
    assert expense.shift_id == shop.shift.id
    assert expense.created_by_name == "admin"
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH - 180000
    movements = shop.movements(expense.id)
    assert len(movements) == 1
    assert movements[0]["movement_type"] == "expense"
    assert movements[0]["amount_paisa"] == -180000
    assert audit_actions()[-1] == "expense.recorded"
    assert shop.expenses.get_expense(expense.id) == expense


def test_edit_cash_amount_updates_drawer_movement(shop: Shop, audit_actions) -> None:
    expense = shop.expenses.record_expense(
        shop.admin, category="Electricity", description="Bill", amount_paisa=20000
    )
    updated = shop.expenses.update_expense(
        shop.admin,
        expense.id,
        category="Electricity",
        description="Corrected bill",
        amount_paisa=25000,
        paid_from="cash",
        payee="WAPDA",
        notes="Corrected",
    )
    assert updated.amount_paisa == 25000
    assert updated.description == "Corrected bill"
    assert updated.payee == "WAPDA"
    assert updated.notes == "Corrected"
    assert updated.updated_at
    movements = shop.movements(expense.id)
    assert len(movements) == 1
    assert movements[0]["amount_paisa"] == -25000
    assert "Corrected bill" in movements[0]["note"]
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH - 25000
    assert audit_actions()[-1] == "expense.updated"

    # Omitted fields stay unchanged (partial edit).
    renamed = shop.expenses.update_expense(shop.admin, expense.id, description="Bill v2")
    assert renamed.amount_paisa == 25000
    assert renamed.category == "Electricity"
    assert renamed.payee == "WAPDA"


def test_edit_bank_to_cash_requires_open_shift_and_writes_movement(db: Database, audit: AuditRepository, admin) -> None:
    closed = Shop(db, audit, admin, open_shift=False)
    expense = closed.expenses.record_expense(
        closed.admin, category="Rent", description="Shop rent", amount_paisa=100000, paid_from="bank"
    )
    assert closed.movements(expense.id) == []
    with pytest.raises(ForgeError, match="Open a register shift before changing an expense to cash"):
        closed.expenses.update_expense(closed.admin, expense.id, paid_from="cash")
    closed.register.open_shift(closed.admin, 300000)
    changed = closed.expenses.update_expense(closed.admin, expense.id, paid_from="cash")
    assert changed.paid_from == "cash"
    assert changed.shift_id is not None
    movements = closed.movements(expense.id)
    assert len(movements) == 1
    assert movements[0]["movement_type"] == "expense"
    assert movements[0]["amount_paisa"] == -100000
    assert closed.register.expected_cash(changed.shift_id) == 300000 - 100000


def test_edit_cash_to_bank_removes_drawer_movement_and_closed_shift_is_protected(
    shop: Shop,
) -> None:
    cash = shop.expenses.record_expense(
        shop.admin, category="Internet", description="Fiber", amount_paisa=30000
    )
    bank = shop.expenses.update_expense(shop.admin, cash.id, paid_from="bank")
    assert bank.paid_from == "bank" and bank.shift_id is None
    assert shop.movements(cash.id) == []
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH

    closed_cash = shop.expenses.record_expense(
        shop.admin, category="Transport", description="Fuel", amount_paisa=12000
    )
    shop.register.close_shift(shop.admin, shop.register.expected_cash(shop.shift.id), "Close")
    with pytest.raises(ForgeError, match="Cash expenses from a closed register shift cannot be changed"):
        shop.expenses.update_expense(shop.admin, closed_cash.id, amount_paisa=15000)
    with pytest.raises(ForgeError, match="Cash expenses from a closed register shift cannot be changed"):
        shop.expenses.update_expense(shop.admin, closed_cash.id, paid_from="bank")
    # Non-cash fields remain editable after the shift closes.
    relabelled = shop.expenses.update_expense(shop.admin, closed_cash.id, description="Fuel top-up")
    assert relabelled.description == "Fuel top-up"
    assert relabelled.amount_paisa == 12000


def test_void_cash_expense_refunds_open_shift_and_keeps_history(shop: Shop, audit_actions) -> None:
    expense = shop.expenses.record_expense(
        shop.admin, category="Repairs", description="Oven repair", amount_paisa=45000
    )
    shop.register.close_shift(shop.admin, shop.register.expected_cash(shop.shift.id), "Close")
    with pytest.raises(ForgeError, match="Open a register shift before voiding a cash expense"):
        shop.expenses.void_expense(shop.admin, expense.id, "Warranty job")
    new_shift = shop.register.open_shift(shop.admin, 200000)

    voided = shop.expenses.void_expense(shop.admin, expense.id, "Warranty job")
    assert voided.status == "void"
    assert voided.status_label == "Void"
    assert voided.is_void
    assert voided.void_reason == "Warranty job"
    assert voided.voided_by == shop.admin.id
    assert voided.voided_by_name == "admin"
    assert voided.voided_at
    row = shop.rows("SELECT * FROM expenses WHERE id = ?", (expense.id,))[0]
    assert row["status"] == "void"
    assert row["void_reason"] == "Warranty job"
    movements = shop.movements(expense.id)
    assert len(movements) == 2
    original, refund = movements
    assert original["shift_id"] == shop.shift.id
    assert original["movement_type"] == "expense"
    assert original["amount_paisa"] == -45000
    assert refund["shift_id"] == new_shift.id
    assert refund["movement_type"] == "deposit"
    assert refund["reference_type"] == "expense_void"
    assert refund["amount_paisa"] == 45000
    assert shop.register.expected_cash(new_shift.id) == 200000 + 45000
    assert audit_actions()[-1] == "expense.voided"


def test_void_bank_expense_touches_no_cash_and_void_is_final(shop: Shop, audit_actions) -> None:
    expense = shop.expenses.record_expense(
        shop.admin, category="Rent", description="Rent", amount_paisa=60000, paid_from="bank"
    )
    with pytest.raises(ForgeError, match="Enter a reason for voiding"):
        shop.expenses.void_expense(shop.admin, expense.id, "  ")
    voided = shop.expenses.void_expense(shop.admin, expense.id, "Paid from another account")
    assert voided.status == "void"
    assert shop.movements(expense.id) == []
    with pytest.raises(ForgeError, match="already void"):
        shop.expenses.void_expense(shop.admin, expense.id, "Again")
    with pytest.raises(ForgeError, match="Voided expenses cannot be edited"):
        shop.expenses.update_expense(shop.admin, expense.id, description="Try edit")
    assert audit_actions().count("expense.voided") == 1
    assert audit_actions().count("expense.updated") == 0


def test_list_expenses_status_filters_and_validation(shop: Shop) -> None:
    posted = shop.expenses.record_expense(
        shop.admin, category="Gas", description="Cylinder", amount_paisa=280000
    )
    voided = shop.expenses.record_expense(
        shop.admin, category="Internet", description="Fiber", amount_paisa=350000, paid_from="bank"
    )
    shop.expenses.void_expense(shop.admin, voided.id, "Wrong month")
    assert [item.id for item in shop.expenses.list_expenses(shop.admin)] == [posted.id]
    assert [item.id for item in shop.expenses.list_expenses(shop.admin, status="posted")] == [posted.id]
    assert [item.id for item in shop.expenses.list_expenses(shop.admin, status="void")] == [voided.id]
    assert {item.id for item in shop.expenses.list_expenses(shop.admin, status="all")} == {
        posted.id,
        voided.id,
    }
    assert [
        item.id
        for item in shop.expenses.list_expenses(shop.admin, status="all", search="wrong month")
    ] == [voided.id]
    with pytest.raises(ForgeError, match="Status must be posted, void or all"):
        shop.expenses.list_expenses(shop.admin, status="deleted")


def test_expense_permissions_and_validation(shop: Shop) -> None:
    limited = actor_with("sales.view")
    with pytest.raises(PermissionDenied):
        shop.expenses.record_expense(
            limited, category="Gas", description="x", amount_paisa=1000
        )
    with pytest.raises(PermissionDenied):
        shop.expenses.list_expenses(limited)
    with pytest.raises(PermissionDenied):
        shop.expenses.update_expense(limited, 1, description="x")
    with pytest.raises(PermissionDenied):
        shop.expenses.void_expense(limited, 1, "x")
    with pytest.raises(ForgeError, match="Expense not found"):
        shop.expenses.update_expense(shop.admin, 99999, description="x")
    with pytest.raises(ForgeError, match="Expense not found"):
        shop.expenses.void_expense(shop.admin, 99999, "x")

    expense = shop.expenses.record_expense(
        shop.admin, category="Other", description="Sundries", amount_paisa=500
    )
    with pytest.raises(ForgeError, match="Select a valid expense category"):
        shop.expenses.update_expense(shop.admin, expense.id, category="Snacks")
    with pytest.raises(ForgeError, match="Enter an expense description"):
        shop.expenses.update_expense(shop.admin, expense.id, description="  ")
    with pytest.raises(ForgeError, match="Expense amount must be greater than zero"):
        shop.expenses.update_expense(shop.admin, expense.id, amount_paisa=0)
    with pytest.raises(ForgeError, match="Paid from must be cash or bank"):
        shop.expenses.update_expense(shop.admin, expense.id, paid_from="credit")
