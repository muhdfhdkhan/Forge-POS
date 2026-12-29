"""Tests for suppliers, stock purchases, purchase voids and expenses."""

from __future__ import annotations

from contextlib import closing
from types import SimpleNamespace

import pytest

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.modules.printing import PrintService
from forgepos.modules.products import ProductService
from forgepos.modules.purchases import (
    EXPENSE_CATEGORIES,
    PurchaseItemInput,
    PurchaseService,
)
from forgepos.modules.register import RegisterService
from forgepos.modules.settings import SettingsService

OPENING_CASH = 500000  # Rs. 5,000.00


class FakeWriter:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.error: Exception | None = None

    def __call__(self, printer_name: str, data: bytes, title: str, copies: int) -> None:
        if self.error is not None:
            raise self.error
        self.calls.append(
            {"printer": printer_name, "data": data, "title": title, "copies": copies}
        )


class Shop:
    def __init__(
        self, db: Database, audit: AuditRepository, admin, *, open_shift: bool = True
    ) -> None:
        self.db = db
        self.audit = audit
        self.admin = admin
        self.settings = SettingsService(db, audit)
        self.catalog = ProductService(db, audit)
        self.register = RegisterService(db, audit, self.settings)
        self.purchases = PurchaseService(db, audit)
        self.writer = FakeWriter()
        self.printing = PrintService(db, audit, self.settings, writer=self.writer)
        self.burger = self.catalog.create_product(
            admin,
            sku="BRG-001",
            name="Zinger Burger",
            price_paisa=50000,
            stock_quantity=20,
        )
        self.cola = self.catalog.create_product(
            admin,
            sku="DRK-001",
            name="Cola 500ml",
            price_paisa=10000,
            stock_quantity=15,
        )
        self.shift = self.register.open_shift(admin, OPENING_CASH) if open_shift else None
        self.supplier = self.purchases.create_supplier(
            admin, name="Metro Foods", contact_person="Bilal", phone="0300-1234567"
        )

    def rows(self, sql: str, params: tuple = ()) -> list[dict]:
        with closing(self.db.connect()) as conn:
            return [dict(row) for row in conn.execute(sql, params)]

    def stock(self, product_id: int) -> int:
        return self.catalog.get_product(product_id).stock_quantity

    def buy_burgers(self, quantity: int = 10, **kwargs):
        kwargs.setdefault("supplier_id", self.supplier.id)
        return self.purchases.create_purchase(
            self.admin,
            items=[PurchaseItemInput(self.burger.id, quantity, 30000, "pcs")],
            **kwargs,
        )


@pytest.fixture()
def shop(db: Database, audit: AuditRepository, admin) -> Shop:
    return Shop(db, audit, admin)


def actor_with(*permissions: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=980, username="limited", role="cashier", permissions=frozenset(permissions)
    )


# ------------------------------------------------------------------ suppliers
def test_supplier_records_are_created_listed_and_updated(shop: Shop, audit_actions) -> None:
    supplier = shop.supplier
    assert supplier.name == "Metro Foods"
    assert supplier.contact_person == "Bilal"
    assert supplier.phone == "0300-1234567"
    assert supplier.is_active is True

    second = shop.purchases.create_supplier(
        shop.admin, name="Fresh Farms", contact_person="Sana", address="Market Road"
    )
    assert [item.name for item in shop.purchases.list_suppliers()] == [
        "Fresh Farms",
        "Metro Foods",
    ]
    assert shop.purchases.get_supplier(second.id).address == "Market Road"

    updated = shop.purchases.update_supplier(
        shop.admin,
        supplier.id,
        name="Metro Foods Pvt Ltd",
        contact_person="Bilal Ahmed",
        phone="0321-7654321",
        address="Wholesale Market",
        notes="Delivers on Monday",
        is_active=False,
    )
    assert updated.name == "Metro Foods Pvt Ltd"
    assert updated.is_active is False
    assert updated.notes == "Delivers on Monday"
    assert [item.name for item in shop.purchases.list_suppliers()] == ["Fresh Farms"]
    assert [item.name for item in shop.purchases.list_suppliers(include_inactive=True)] == [
        "Fresh Farms",
        "Metro Foods Pvt Ltd",
    ]
    assert [a for a in audit_actions() if a.startswith("supplier.")] == [
        "supplier.created",
        "supplier.created",
        "supplier.updated",
    ]


def test_supplier_validation_permission_and_duplicates(shop: Shop) -> None:
    with pytest.raises(PermissionDenied):
        shop.purchases.create_supplier(actor_with("sales.view"), name="Nope")
    with pytest.raises(PermissionDenied):
        shop.purchases.list_purchases(actor_with("sales.view"))
    with pytest.raises(PermissionDenied):
        shop.purchases.list_expenses(actor_with("pos.use"))

    with pytest.raises(ForgeError, match="Supplier name is required"):
        shop.purchases.create_supplier(shop.admin, name="  ")
    with pytest.raises(ForgeError, match="already exists"):
        shop.purchases.create_supplier(shop.admin, name="metro foods")
    with pytest.raises(ForgeError, match="Supplier not found"):
        shop.purchases.get_supplier(99999)
    with pytest.raises(ForgeError, match="Supplier not found"):
        shop.purchases.update_supplier(shop.admin, 99999, name="Ghost")
    shop.purchases.create_supplier(shop.admin, name="Fresh Farms")
    with pytest.raises(ForgeError, match="already exists"):
        shop.purchases.update_supplier(shop.admin, shop.supplier.id, name="fresh farms")

    assert [s.name for s in shop.purchases.list_suppliers()] == ["Fresh Farms", "Metro Foods"]


# ------------------------------------------------------------------ purchases
def test_cash_purchase_adds_stock_posts_purchase_and_writes_cash_movement(
    shop: Shop, audit_actions
) -> None:
    assert shop.stock(shop.burger.id) == 20
    purchase = shop.buy_burgers(10, invoice_ref="MF-2201", notes="Weekly restock")

    assert purchase.purchase_no == "PUR-00001"
    assert purchase.supplier_id == shop.supplier.id
    assert purchase.supplier_name == "Metro Foods"
    assert purchase.invoice_ref == "MF-2201"
    assert purchase.paid_from == "cash"
    assert purchase.paid_from_label == "Cash"
    assert purchase.status == "posted"
    assert purchase.status_label == "Posted"
    assert purchase.total_paisa == 300000
    assert purchase.paid_paisa == 300000
    assert purchase.due_paisa == 0
    assert purchase.notes == "Weekly restock"
    assert purchase.posted_at
    assert purchase.created_by == shop.admin.id
    assert purchase.created_by_name == "admin"
    assert purchase.item_count == 1
    item = purchase.items[0]
    assert (item.product_id, item.description, item.quantity, item.unit) == (
        shop.burger.id,
        "Zinger Burger",
        10,
        "pcs",
    )
    assert (item.unit_cost_paisa, item.line_total_paisa) == (30000, 300000)

    assert shop.stock(shop.burger.id) == 30
    movements = shop.rows("SELECT * FROM inventory_movements ORDER BY id")
    # Product creation wrote opening movements; the purchase is the latest.
    latest = movements[-1]
    assert latest["product_id"] == shop.burger.id
    assert latest["change_qty"] == 10 and latest["quantity_after"] == 30
    assert latest["reason"] == "purchase"
    assert latest["reference_type"] == "purchase" and latest["reference_id"] == purchase.id
    assert "PUR-00001" in latest["note"]
    assert latest["user_id"] == shop.admin.id

    cash = shop.rows("SELECT * FROM cash_movements ORDER BY id")
    assert len(cash) == 1
    assert cash[0]["shift_id"] == shop.shift.id
    assert cash[0]["movement_type"] == "expense"
    assert cash[0]["amount_paisa"] == -300000
    assert cash[0]["reference_type"] == "purchase"
    assert cash[0]["reference_id"] == purchase.id
    assert "Metro Foods" in cash[0]["note"]

    # Expected drawer cash reflects the purchase expense.
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH - 300000
    assert audit_actions()[-1] == "purchase.posted"
    assert shop.purchases.get_purchase(purchase.id) == purchase


def test_bank_and_credit_purchases_do_not_touch_the_cash_drawer(
    shop: Shop, audit_rows
) -> None:
    bank = shop.buy_burgers(2, paid_from="bank")
    assert (bank.paid_from, bank.paid_paisa, bank.due_paisa) == ("bank", 60000, 0)
    assert bank.paid_from_label == "Bank"

    credit = shop.buy_burgers(3, paid_from="credit")
    assert (credit.paid_from, credit.paid_paisa, credit.due_paisa) == ("credit", 0, 90000)
    assert credit.paid_from_label == "Supplier Credit (Payable)"

    assert shop.rows("SELECT * FROM cash_movements") == []
    assert shop.stock(shop.burger.id) == 25
    actions = [row["action"] for row in audit_rows() if row["action"] == "purchase.posted"]
    assert len(actions) == 2
    details = [row["detail"] for row in audit_rows() if row["action"] == "purchase.posted"]
    assert "paid_from=bank" in details[0] and "paid_from=credit" in details[1]


def test_bank_and_credit_purchases_work_without_an_open_shift(
    db: Database, audit: AuditRepository, admin
) -> None:
    shop = Shop(db, audit, admin, open_shift=False)
    with pytest.raises(ForgeError, match="Open a register shift"):
        shop.buy_burgers(1)  # cash needs the drawer
    bank = shop.buy_burgers(1, paid_from="bank")
    credit = shop.buy_burgers(1, paid_from="credit")
    assert bank.status == "posted" and credit.status == "posted"
    assert shop.rows("SELECT * FROM cash_movements") == []


def test_purchase_with_free_text_items_and_supplier_name(shop: Shop) -> None:
    purchase = shop.purchases.create_purchase(
        shop.admin,
        items=[
            PurchaseItemInput(description="Delivery van fuel", quantity=2, unit_cost_paisa=25000, unit="litre"),
            PurchaseItemInput(None, 1, 15000, "pcs", "Packing bags"),
        ],
        supplier_name="  Cash Vendor  ",
        paid_from="bank",
    )
    assert purchase.supplier_id is None
    assert purchase.supplier_name == "Cash Vendor"
    assert purchase.purchase_no == "PUR-00001"
    assert [(i.description, i.quantity, i.unit, i.unit_cost_paisa, i.line_total_paisa) for i in purchase.items] == [
        ("Delivery van fuel", 2, "litre", 25000, 50000),
        ("Packing bags", 1, "pcs", 15000, 15000),
    ]
    assert purchase.total_paisa == 65000
    assert shop.stock(shop.burger.id) == 20  # free-text items never change stock
    assert shop.rows("SELECT * FROM inventory_movements WHERE reason = 'purchase'") == []


def test_purchase_accepts_a_supplier_selected_by_id_and_ignores_typed_name(shop: Shop) -> None:
    purchase = shop.buy_burgers(1, supplier_id=str(shop.supplier.id), supplier_name="Ignored")
    assert purchase.supplier_id == shop.supplier.id
    assert purchase.supplier_name == "Metro Foods"

    # An inactive supplier cannot be used for new purchases.
    inactive = shop.purchases.create_supplier(shop.admin, name="Old Supplier")
    shop.purchases.update_supplier(shop.admin, inactive.id, name="Old Supplier", is_active=False)
    with pytest.raises(ForgeError, match="inactive"):
        shop.purchases.create_purchase(
            shop.admin,
            items=[PurchaseItemInput(shop.cola.id, 1, 5000)],
            supplier_id=inactive.id,
        )


def test_purchase_validation_messages_and_permission(shop: Shop, audit_actions) -> None:
    with pytest.raises(PermissionDenied):
        shop.purchases.create_purchase(
            actor_with("pos.use"),
            items=[PurchaseItemInput(shop.burger.id, 1, 100)],
            supplier_id=shop.supplier.id,
        )
    with pytest.raises(ForgeError, match="Add at least one item"):
        shop.purchases.create_purchase(shop.admin, items=[], supplier_id=shop.supplier.id)
    with pytest.raises(ForgeError, match="Select a supplier or enter a supplier name"):
        shop.purchases.create_purchase(
            shop.admin, items=[PurchaseItemInput(shop.burger.id, 1, 100)]
        )
    with pytest.raises(ForgeError, match="Enter a description"):
        shop.purchases.create_purchase(
            shop.admin, items=[PurchaseItemInput(None, 1, 100)], supplier_name="X"
        )
    with pytest.raises(ForgeError, match="Quantity must be a whole number greater than zero"):
        shop.purchases.create_purchase(
            shop.admin, items=[PurchaseItemInput(shop.burger.id, 0, 100)], supplier_id=shop.supplier.id
        )
    with pytest.raises(ForgeError, match="Quantity must be a whole number greater than zero"):
        shop.purchases.create_purchase(
            shop.admin, items=[PurchaseItemInput(shop.burger.id, True, 100)], supplier_id=shop.supplier.id
        )
    with pytest.raises(ForgeError, match="Unit cost must be zero or more"):
        shop.purchases.create_purchase(
            shop.admin, items=[PurchaseItemInput(shop.burger.id, 1, -5)], supplier_id=shop.supplier.id
        )
    with pytest.raises(ForgeError, match="Paid from must be cash, bank or credit"):
        shop.buy_burgers(1, paid_from="wallet")
    with pytest.raises(ForgeError, match="Select a valid product"):
        shop.purchases.create_purchase(
            shop.admin,
            items=[PurchaseItemInput(99999, 1, 100)],
            supplier_id=shop.supplier.id,
        )
    with pytest.raises(ForgeError, match="Select a valid supplier"):
        shop.purchases.create_purchase(
            shop.admin,
            items=[PurchaseItemInput(shop.burger.id, 1, 100)],
            supplier_id=99999,
        )
    with pytest.raises(ForgeError, match="Select a valid product"):
        shop.purchases.create_purchase(
            shop.admin,
            items=[PurchaseItemInput("abc", 1, 100)],  # type: ignore[arg-type]
            supplier_id=shop.supplier.id,
        )
    assert shop.rows("SELECT * FROM purchases") == []
    assert shop.rows("SELECT * FROM cash_movements") == []
    assert shop.stock(shop.burger.id) == 20
    assert "purchase.posted" not in audit_actions()
    with pytest.raises(ForgeError, match="Purchase not found"):
        shop.purchases.get_purchase(99999)


# ----------------------------------------------------------------- purchase void
def test_voiding_a_cash_purchase_reverses_stock_refunds_cash_and_keeps_history(
    shop: Shop, audit_actions
) -> None:
    purchase = shop.buy_burgers(5)
    assert shop.stock(shop.burger.id) == 25

    with pytest.raises(ForgeError, match="Enter a reason"):
        shop.purchases.void_purchase(shop.admin, purchase.id, "  ")
    with pytest.raises(PermissionDenied):
        shop.purchases.void_purchase(actor_with("sales.void"), purchase.id, "Nope")

    voided = shop.purchases.void_purchase(shop.admin, purchase.id, "Wrong invoice")
    assert voided.status == "void"
    assert voided.status_label == "Void"
    assert voided.is_void is True
    assert voided.void_reason == "Wrong invoice"
    assert voided.voided_at
    assert voided.paid_paisa == 150000  # original payment stays in history
    assert voided.due_paisa == 0
    assert voided.total_paisa == 150000
    assert voided.items == purchase.items  # line history preserved

    assert shop.stock(shop.burger.id) == 20
    latest = shop.rows("SELECT * FROM inventory_movements ORDER BY id")[-1]
    assert latest["change_qty"] == -5 and latest["quantity_after"] == 20
    assert latest["reason"] == "adjustment"
    assert latest["reference_type"] == "purchase_void"
    assert latest["reference_id"] == purchase.id
    assert "Wrong invoice" in latest["note"]

    cash = shop.rows("SELECT * FROM cash_movements ORDER BY id")
    assert len(cash) == 2
    assert cash[1]["movement_type"] == "deposit"
    assert cash[1]["amount_paisa"] == 150000
    assert cash[1]["shift_id"] == shop.shift.id
    assert cash[1]["reference_type"] == "purchase_void"
    assert cash[1]["reference_id"] == purchase.id
    assert "PUR-00001" in cash[1]["note"]
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH

    assert audit_actions()[-1] == "purchase.voided"
    with pytest.raises(ForgeError, match="already void"):
        shop.purchases.void_purchase(shop.admin, purchase.id, "Again")
    with pytest.raises(ForgeError, match="Purchase not found"):
        shop.purchases.void_purchase(shop.admin, 99999, "Missing")


def test_voiding_a_purchase_fails_atomically_when_stock_was_already_used(
    shop: Shop, audit_actions
) -> None:
    purchase = shop.buy_burgers(5)  # stock 25
    # Adjust stock down to 3 through the catalogue service (stock cannot go negative).
    shop.catalog.update_product(
        shop.admin,
        shop.burger.id,
        sku="BRG-001",
        name="Zinger Burger",
        price_paisa=50000,
        stock_quantity=3,
    )
    cash_before = shop.rows("SELECT * FROM cash_movements ORDER BY id")
    movements_before = shop.rows("SELECT COUNT(*) AS n FROM inventory_movements")[0]["n"]

    with pytest.raises(ForgeError, match="Not enough stock to void this purchase"):
        shop.purchases.void_purchase(shop.admin, purchase.id, "Should fail")

    assert shop.stock(shop.burger.id) == 3
    assert shop.rows("SELECT * FROM cash_movements ORDER BY id") == cash_before
    assert shop.rows("SELECT COUNT(*) AS n FROM inventory_movements")[0]["n"] == movements_before
    assert shop.purchases.get_purchase(purchase.id).status == "posted"
    assert "purchase.voided" not in audit_actions()


def test_voiding_a_cash_purchase_needs_an_open_shift_for_the_refund(
    db: Database, audit: AuditRepository, admin
) -> None:
    shop = Shop(db, audit, admin)
    purchase = shop.buy_burgers(2)
    # Close the shift with the expected drawer amount (opening minus purchase).
    counted = shop.register.expected_cash(shop.shift.id)
    shop.register.close_shift(shop.admin, counted)

    with pytest.raises(ForgeError, match="Open a register shift before voiding a cash purchase"):
        shop.purchases.void_purchase(shop.admin, purchase.id, "Refund needed")
    assert shop.stock(shop.burger.id) == 22
    assert shop.purchases.get_purchase(purchase.id).status == "posted"
    assert len(shop.rows("SELECT * FROM cash_movements")) == 1


def test_voiding_bank_or_credit_purchases_needs_no_cash_refund(
    db: Database, audit: AuditRepository, admin
) -> None:
    shop = Shop(db, audit, admin, open_shift=False)
    bank = shop.buy_burgers(2, paid_from="bank")
    credit = shop.buy_burgers(3, paid_from="credit")

    bank_void = shop.purchases.void_purchase(shop.admin, bank.id, "Returned to supplier")
    credit_void = shop.purchases.void_purchase(shop.admin, credit.id, "Credit note")
    assert bank_void.status == "void" and credit_void.status == "void"
    assert shop.rows("SELECT * FROM cash_movements") == []
    assert shop.stock(shop.burger.id) == 20


def test_voiding_aggregates_multiple_lines_for_the_same_product(shop: Shop) -> None:
    purchase = shop.purchases.create_purchase(
        shop.admin,
        items=[
            PurchaseItemInput(shop.burger.id, 2, 25000),
            PurchaseItemInput(shop.burger.id, 3, 26000),
            PurchaseItemInput(shop.cola.id, 4, 6000),
        ],
        supplier_id=shop.supplier.id,
        paid_from="cash",
    )
    assert shop.stock(shop.burger.id) == 25
    assert shop.stock(shop.cola.id) == 19
    voided = shop.purchases.void_purchase(shop.admin, purchase.id, "Duplicate entry")
    assert voided.status == "void"
    assert shop.stock(shop.burger.id) == 20
    assert shop.stock(shop.cola.id) == 15


# --------------------------------------------------------------- purchase lists
def test_list_purchases_filters_by_date_supplier_status_and_search(shop: Shop) -> None:
    first = shop.buy_burgers(1, invoice_ref="INV-A")
    second = shop.purchases.create_purchase(
        shop.admin,
        items=[PurchaseItemInput(shop.cola.id, 2, 5000)],
        supplier_name="Fresh Farms",
        invoice_ref="FF-99",
        paid_from="credit",
        notes="Urgent drinks",
    )
    # Move the first purchase to an earlier day to exercise the date filter.
    with closing(shop.db.connect()) as conn:
        with conn:
            conn.execute(
                "UPDATE purchases SET posted_at = '2026-12-01 09:00:00', created_at = '2026-12-01 09:00:00' WHERE id = ?",
                (first.id,),
            )
    shop.purchases.void_purchase(shop.admin, first.id, "Mistake")

    all_rows = shop.purchases.list_purchases(shop.admin)
    assert [p.id for p in all_rows] == [second.id, first.id]
    assert [p.id for p in shop.purchases.list_purchases(shop.admin, status="void")] == [first.id]
    assert [p.id for p in shop.purchases.list_purchases(shop.admin, status="posted")] == [second.id]
    assert [p.id for p in shop.purchases.list_purchases(shop.admin, supplier_id=shop.supplier.id)] == [
        first.id
    ]
    assert [p.id for p in shop.purchases.list_purchases(shop.admin, search="fresh")] == [second.id]
    assert [p.id for p in shop.purchases.list_purchases(shop.admin, search="INV-A")] == [first.id]
    assert [p.id for p in shop.purchases.list_purchases(shop.admin, search="urgent")] == [second.id]
    assert [
        p.id
        for p in shop.purchases.list_purchases(
            shop.admin, date_from="2026-12-01", date_to="2026-12-01"
        )
    ] == [first.id]
    assert [
        p.id
        for p in shop.purchases.list_purchases(shop.admin, date_from="2026-12-25")
    ] == [second.id]
    assert len(shop.purchases.list_purchases(shop.admin, limit=1)) == 1

    with pytest.raises(ForgeError, match="From date cannot be after To date"):
        shop.purchases.list_purchases(shop.admin, date_from="2026-12-26", date_to="2026-12-25")
    with pytest.raises(ForgeError, match="Status must be posted or void"):
        shop.purchases.list_purchases(shop.admin, status="open")
    with pytest.raises(ForgeError, match="valid date"):
        shop.purchases.list_purchases(shop.admin, date_from="25-12-2026")
    with pytest.raises(PermissionDenied):
        shop.purchases.list_purchases(actor_with("reports.view"))


# -------------------------------------------------------------------- expenses
def test_cash_expense_writes_drawer_movement_and_audit(shop: Shop, audit_actions) -> None:
    assert "Other" in EXPENSE_CATEGORIES
    expense = shop.purchases.record_expense(
        shop.admin,
        category="Electricity",
        description="November electricity bill",
        amount_paisa=425050,
        paid_from="cash",
        payee="LESCO",
        notes="Paid at bank counter",
    )
    assert expense.category == "Electricity"
    assert expense.description == "November electricity bill"
    assert expense.amount_paisa == 425050
    assert expense.paid_from == "cash"
    assert expense.paid_from_label == "Cash"
    assert expense.shift_id == shop.shift.id
    assert expense.payee == "LESCO"
    assert expense.notes == "Paid at bank counter"
    assert expense.created_by_name == "admin"

    cash = shop.rows("SELECT * FROM cash_movements ORDER BY id")
    assert len(cash) == 1
    assert cash[0]["movement_type"] == "expense"
    assert cash[0]["amount_paisa"] == -425050
    assert cash[0]["shift_id"] == shop.shift.id
    assert cash[0]["reference_type"] == "expense"
    assert cash[0]["reference_id"] == expense.id
    assert "Electricity" in cash[0]["note"]
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH - 425050
    assert audit_actions()[-1] == "expense.recorded"
    assert shop.purchases.get_expense(expense.id) == expense


def test_bank_expense_needs_no_shift_and_does_not_touch_cash(
    db: Database, audit: AuditRepository, admin
) -> None:
    shop = Shop(db, audit, admin, open_shift=False)
    with pytest.raises(ForgeError, match="Open a register shift before recording a cash expense"):
        shop.purchases.record_expense(
            shop.admin, category="Rent", description="Shop rent", amount_paisa=100000
        )
    expense = shop.purchases.record_expense(
        shop.admin,
        category="Rent",
        description="Shop rent",
        amount_paisa=100000,
        paid_from="bank",
        payee="Landlord",
    )
    assert expense.paid_from == "bank" and expense.shift_id is None
    assert shop.rows("SELECT * FROM cash_movements") == []


def test_expense_validation_and_listing(shop: Shop) -> None:
    with pytest.raises(PermissionDenied):
        shop.purchases.record_expense(
            actor_with("sales.view"),
            category="Gas",
            description="Cylinder",
            amount_paisa=1000,
        )
    with pytest.raises(ForgeError, match="Select a valid expense category"):
        shop.purchases.record_expense(
            shop.admin, category="Snacks", description="x", amount_paisa=1000
        )
    with pytest.raises(ForgeError, match="Enter an expense description"):
        shop.purchases.record_expense(
            shop.admin, category="Gas", description="  ", amount_paisa=1000
        )
    with pytest.raises(ForgeError, match="Expense amount must be greater than zero"):
        shop.purchases.record_expense(
            shop.admin, category="Gas", description="Cylinder", amount_paisa=0
        )
    with pytest.raises(ForgeError, match="Expense amount must be greater than zero"):
        shop.purchases.record_expense(
            shop.admin, category="Gas", description="Cylinder", amount_paisa="abc"
        )
    with pytest.raises(ForgeError, match="Paid from must be cash or bank"):
        shop.purchases.record_expense(
            shop.admin,
            category="Gas",
            description="Cylinder",
            amount_paisa=1000,
            paid_from="credit",
        )

    first = shop.purchases.record_expense(
        shop.admin, category="Gas", description="Cylinder refill", amount_paisa=280000
    )
    second = shop.purchases.record_expense(
        shop.admin,
        category="Internet",
        description="Monthly fiber",
        amount_paisa=350000,
        paid_from="bank",
        payee="StormFiber",
        notes="Auto debit",
    )
    with closing(shop.db.connect()) as conn:
        with conn:
            conn.execute(
                "UPDATE expenses SET created_at = '2026-12-01 08:00:00' WHERE id = ?",
                (first.id,),
            )
    assert [e.id for e in shop.purchases.list_expenses(shop.admin)] == [second.id, first.id]
    assert [e.id for e in shop.purchases.list_expenses(shop.admin, paid_from="bank")] == [
        second.id
    ]
    assert [e.id for e in shop.purchases.list_expenses(shop.admin, category="Gas")] == [
        first.id
    ]
    assert [e.id for e in shop.purchases.list_expenses(shop.admin, search="fiber")] == [
        second.id
    ]
    assert [e.id for e in shop.purchases.list_expenses(shop.admin, search="StormFiber")] == [
        second.id
    ]
    assert [
        e.id
        for e in shop.purchases.list_expenses(
            shop.admin, date_from="2026-12-01", date_to="2026-12-01"
        )
    ] == [first.id]
    assert len(shop.purchases.list_expenses(shop.admin, limit=1)) == 1
    with pytest.raises(ForgeError, match="From date cannot be after To date"):
        shop.purchases.list_expenses(shop.admin, date_from="2026-12-26", date_to="2026-12-25")
    with pytest.raises(ForgeError, match="Paid from must be cash or bank"):
        shop.purchases.list_expenses(shop.admin, paid_from="credit")
    with pytest.raises(ForgeError, match="Expense not found"):
        shop.purchases.get_expense(99999)


# -------------------------------------------------------------- print voucher
def test_print_purchase_voucher_uses_the_receipt_printer_and_logs_the_job(shop: Shop) -> None:
    shop.settings.update(
        shop.admin,
        {
            "restaurant_name": "Forge Grill",
            "receipt_printer": "Front Counter 80mm",
            "receipt_width": "80",
        },
    )
    purchase = shop.buy_burgers(4, invoice_ref="MF-555", notes="Morning delivery")

    job = shop.printing.print_purchase(shop.admin, purchase.id)

    assert job.status == "printed"
    assert job.job_type == "purchase"
    assert job.title == "Purchase PUR-00001"
    assert job.printer_name == "Front Counter 80mm"
    assert job.reference_type == "purchase" and job.reference_id == purchase.id
    assert job.order_id is None
    assert len(shop.writer.calls) == 1
    call = shop.writer.calls[0]
    assert call["printer"] == "Front Counter 80mm"
    assert call["title"] == "Purchase PUR-00001"
    assert isinstance(call["data"], bytes) and call["data"].startswith(b"\x1b\x40")
    for expected in (
        b"PURCHASE VOUCHER",
        b"Purchase: PUR-00001",
        b"Supplier: Metro Foods",
        b"Invoice Ref: MF-555",
        b"4 pcs x Zinger Burger",
        b"Rs. 1,200.00",
        b"Paid Via: Cash",
        b"Status:   Posted",
        b"Morning delivery",
    ):
        assert expected in job.text.encode("cp437", errors="replace"), expected
        assert expected in call["data"], expected
    rows = shop.rows("SELECT * FROM print_jobs")
    assert len(rows) == 1 and rows[0]["status"] == "printed"
    assert rows[0]["job_type"] == "purchase" and rows[0]["reference_type"] == "purchase"
    assert "PUR-00001" not in str(rows[0])


def test_print_purchase_preview_reprint_void_and_permissions(shop: Shop) -> None:
    with pytest.raises(PermissionDenied):
        shop.printing.print_purchase(actor_with("sales.view"), 1)

    purchase = shop.buy_burgers(2, paid_from="credit")  # no printer configured -> preview
    preview = shop.printing.print_purchase(shop.admin, purchase.id)
    assert preview.status == "preview"
    assert shop.writer.calls == []
    assert "Balance Payable" in preview.text and "Rs. 600.00" in preview.text
    assert "Supplier Credit (Payable)" in preview.text

    shop.purchases.void_purchase(shop.admin, purchase.id, "Damaged goods")
    reprint = shop.printing.print_purchase(shop.admin, purchase.id, is_reprint=True)
    assert reprint.status == "preview"
    assert reprint.is_reprint is True
    assert reprint.title == "Reprint Purchase PUR-00001"
    assert "Status:   VOID" in reprint.text
    assert "Void reason: Damaged goods" in reprint.text
    assert "*** REPRINT ***" in reprint.text

    with pytest.raises(ForgeError, match="Purchase not found"):
        shop.printing.print_purchase(shop.admin, 99999)


def test_print_purchase_failure_is_logged_not_raised(shop: Shop) -> None:
    shop.settings.update(shop.admin, {"receipt_printer": "Broken Printer"})
    purchase = shop.buy_burgers(1)
    shop.writer.error = ForgeError("Printer 'Broken Printer' is not available (Windows error 1801).")

    job = shop.printing.print_purchase(shop.admin, purchase.id)

    assert job.status == "failed"
    assert "not available" in job.error
    assert job.text  # still available as a preview
    assert shop.purchases.get_purchase(purchase.id).status == "posted"
    row = shop.rows("SELECT * FROM print_jobs ORDER BY id")[-1]
    assert row["status"] == "failed" and "not available" in row["error"]
    assert shop.rows("SELECT action FROM audit_logs ORDER BY id")[-1]["action"] == "print.failed"
