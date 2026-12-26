"""Tests for reopening completed sales and voiding them with full reversal."""

from __future__ import annotations

from contextlib import closing
from types import SimpleNamespace

import pytest

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.modules.customers import CustomerService
from forgepos.modules.orders import CartItemInput, OrderService, PaymentInput
from forgepos.modules.products import ProductService
from forgepos.modules.register import RegisterService
from forgepos.modules.settings import SettingsService
from forgepos.modules.udhaar import UdhaarService

OPENING_CASH = 500000  # Rs. 5,000.00


class Shop:
    def __init__(self, db: Database, audit: AuditRepository, admin) -> None:
        self.db = db
        self.audit = audit
        self.admin = admin
        self.settings = SettingsService(db, audit)
        self.customers = CustomerService(db, audit)
        self.catalog = ProductService(db, audit)
        self.register = RegisterService(db, audit, self.settings)
        self.orders = OrderService(db, audit, self.settings)
        self.udhaar = UdhaarService(db, audit)
        self.burger = self.catalog.create_product(
            admin,
            sku="BRG-001",
            name="Zinger Burger",
            price_paisa=50000,
            stock_quantity=10,
        )
        self.cola = self.catalog.create_product(
            admin,
            sku="DRK-001",
            name="Cola 500ml",
            price_paisa=10000,
            stock_quantity=10,
        )
        self.customer = self.customers.create_customer(
            admin, name="Ali Raza", phone="0300-1112222"
        )
        self.shift = self.register.open_shift(admin, OPENING_CASH)

    def rows(self, sql: str, params: tuple = ()) -> list[dict]:
        with closing(self.db.connect()) as conn:
            return [dict(row) for row in conn.execute(sql, params)]

    def stock(self, product_id: int) -> int:
        return self.catalog.get_product(product_id).stock_quantity

    def balance(self) -> int:
        return self.customers.get_customer(self.customer.id).balance_paisa

    def make_sale(self, items=None, payments=None, *, credit=False):
        order = self.orders.save_order(
            self.admin,
            order_type="takeaway",
            items=items
            or [CartItemInput(self.burger.id, 2), CartItemInput(self.cola.id, 1)],
            customer_id=self.customer.id if credit else None,
        )
        if payments is None:
            payments = [PaymentInput("cash", order.total_paisa)]
        return self.orders.checkout(self.admin, order.id, payments)


@pytest.fixture()
def shop(db: Database, audit: AuditRepository, admin) -> Shop:
    return Shop(db, audit, admin)


def restricted(shop: Shop, *permissions: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=shop.admin.id,
        username="limited",
        role="cashier",
        permissions=frozenset(permissions),
    )


def test_reopen_sale_reverses_cash_stock_and_credit_then_allows_corrected_checkout(
    shop: Shop, audit_actions
) -> None:
    # 2 burgers + 1 cola = Rs. 1,100.00, split Rs. 500.00 cash + Rs. 600.00 udhaar.
    sale = shop.make_sale(
        payments=[PaymentInput("cash", 50000), PaymentInput("credit", 60000)],
        credit=True,
    )
    assert sale.status == "completed" and sale.invoice_no == "INV-00001"
    assert shop.stock(shop.burger.id) == 8
    assert shop.stock(shop.cola.id) == 9
    assert shop.balance() == 60000
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH + 50000
    assert len(shop.rows("SELECT * FROM payments")) == 2

    reopened = shop.orders.reopen_sale(shop.admin, sale.id, "Wrong item entered")

    # The order is back on the POS as an open order, ready to edit and check out.
    assert reopened.status == "open"
    assert reopened.order_no == "ORD-00001"
    assert reopened.invoice_no is None
    assert (reopened.paid_paisa, reopened.due_paisa, reopened.payment_summary) == (0, 0, "")
    assert reopened.completed_at is None and reopened.shift_id is None
    assert reopened.payments == ()
    assert [(i.product_name, i.quantity) for i in reopened.items] == [
        ("Zinger Burger", 2),
        ("Cola 500ml", 1),
    ]
    assert reopened.total_paisa == 110000
    assert reopened.table_id is None

    # Stock came back with an inventory ledger entry.
    assert shop.stock(shop.burger.id) == 10
    assert shop.stock(shop.cola.id) == 10
    movements = shop.rows(
        "SELECT * FROM inventory_movements WHERE reference_type = 'sale_reopen' ORDER BY id"
    )
    assert [(m["product_id"], m["change_qty"], m["quantity_after"]) for m in movements] == [
        (shop.burger.id, 2, 10),
        (shop.cola.id, 1, 10),
    ]
    assert all(m["reason"] == "adjustment" and m["reference_id"] == sale.id for m in movements)
    assert all("Reopened INV-00001" in m["note"] and "Wrong item entered" in m["note"] for m in movements)

    # Cash paid was refunded from the still-open shift.
    cash = shop.rows("SELECT * FROM cash_movements ORDER BY id")
    assert [(c["movement_type"], c["amount_paisa"]) for c in cash] == [
        ("sale", 50000),
        ("refund", -50000),
    ]
    assert cash[1]["shift_id"] == shop.shift.id
    assert cash[1]["reference_type"] == "sale_reopen" and cash[1]["reference_id"] == sale.id
    assert "Reopened INV-00001" in cash[1]["note"]
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH

    # Customer udhaar was credited back with a running-balance ledger entry.
    assert shop.balance() == 0
    ledger = shop.udhaar.get_customer_ledger(shop.admin, shop.customer.id)
    assert [e.entry_type for e in ledger] == ["credit_sale", "reopen"]
    assert ledger[0].amount_paisa == 60000 and ledger[0].balance_after_paisa == 60000
    assert ledger[1].amount_paisa == -60000 and ledger[1].balance_after_paisa == 0
    assert ledger[1].reference_type == "order" and ledger[1].reference_id == sale.id
    assert "Reopened INV-00001" in ledger[1].note and "Wrong item entered" in ledger[1].note
    assert ledger[1].entry_type_label == "Sale reopened"

    assert shop.rows("SELECT * FROM payments") == []
    assert audit_actions()[-1] == "sale.reopened"
    audit = shop.rows("SELECT * FROM audit_logs ORDER BY id")[-1]
    assert audit["entity_type"] == "order" and str(audit["entity_id"]) == str(sale.id)
    assert audit["user_id"] == shop.admin.id
    assert "invoice=INV-00001" in audit["detail"]
    assert "reason=Wrong item entered" in audit["detail"]
    assert "cash_refund=500.00" in audit["detail"]
    assert "credit_reversed=600.00" in audit["detail"]
    assert "stock_units_restored=3" in audit["detail"]

    # Correct the order (1 burger + 1 cola = Rs. 600.00) and check it out again.
    edited = shop.orders.save_order(
        shop.admin,
        order_id=sale.id,
        order_type="takeaway",
        items=[CartItemInput(shop.burger.id, 1), CartItemInput(shop.cola.id, 1)],
        customer_id=shop.customer.id,
    )
    assert edited.id == sale.id and edited.status == "open" and edited.total_paisa == 60000
    corrected = shop.orders.checkout(
        shop.admin, sale.id, [PaymentInput("cash", 60000)]
    )
    assert corrected.id == sale.id
    assert corrected.status == "completed"
    assert corrected.invoice_no == "INV-00001"  # invoice number stays tied to the order
    assert corrected.order_no == "ORD-00001"
    assert corrected.paid_paisa == 60000 and corrected.due_paisa == 0
    assert corrected.payment_summary == "Cash 600.00"
    assert corrected.shift_id == shop.shift.id
    assert shop.stock(shop.burger.id) == 9
    assert shop.stock(shop.cola.id) == 9
    assert len(shop.rows("SELECT * FROM payments")) == 1
    assert shop.balance() == 0  # fully paid in cash this time
    cash = shop.rows("SELECT * FROM cash_movements ORDER BY id")
    assert [(c["movement_type"], c["amount_paisa"]) for c in cash] == [
        ("sale", 50000),
        ("refund", -50000),
        ("sale", 60000),
    ]
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH + 60000
    assert [o.id for o in shop.orders.list_sales(shop.admin)] == [sale.id]
    assert audit_actions()[-1] == "sale.completed"


def test_void_sale_cancels_permanently_and_reverses_every_effect(
    shop: Shop, audit_actions
) -> None:
    sale = shop.make_sale(
        items=[CartItemInput(shop.burger.id, 2)],
        payments=[PaymentInput("cash", 100000)],
    )
    assert shop.stock(shop.burger.id) == 8
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH + 100000

    voided = shop.orders.void_sale(shop.admin, sale.id, "Customer order cancelled")

    assert voided.status == "cancelled"
    assert voided.invoice_no == "INV-00001"  # retained for the audit trail
    assert voided.cancelled_at
    assert "Customer order cancelled" in voided.cancel_reason
    assert voided.payments == ()
    assert voided.status_label == "Cancelled"
    assert voided.payment_status == "Cancelled"
    assert shop.stock(shop.burger.id) == 10
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH
    cash = shop.rows("SELECT * FROM cash_movements ORDER BY id")
    assert [(c["movement_type"], c["amount_paisa"]) for c in cash] == [
        ("sale", 100000),
        ("refund", -100000),
    ]
    assert cash[1]["reference_type"] == "sale_void" and cash[1]["reference_id"] == sale.id
    assert shop.rows("SELECT * FROM payments") == []
    assert audit_actions()[-1] == "sale.voided"
    assert "invoice=INV-00001" in shop.rows("SELECT * FROM audit_logs ORDER BY id")[-1]["detail"]

    # Voided sales leave the completed-sales list and cannot be reversed twice.
    assert shop.orders.list_sales(shop.admin) == []
    assert shop.orders.get_order(sale.id).status == "cancelled"
    with pytest.raises(ForgeError, match="Only completed sales can be voided"):
        shop.orders.void_sale(shop.admin, sale.id, "Again")
    with pytest.raises(ForgeError, match="Only completed sales can be reopened"):
        shop.orders.reopen_sale(shop.admin, sale.id, "Again")


def test_void_credit_sale_restores_udhaar_without_a_cash_refund(shop: Shop) -> None:
    sale = shop.make_sale(
        items=[CartItemInput(shop.burger.id, 3)],
        payments=[PaymentInput("credit", 150000)],
        credit=True,
    )
    assert shop.balance() == 150000
    voided = shop.orders.void_sale(shop.admin, sale.id, "Entered on wrong customer")
    assert voided.status == "cancelled"
    assert shop.balance() == 0
    assert shop.stock(shop.burger.id) == 10
    ledger = shop.udhaar.get_customer_ledger(shop.admin, shop.customer.id)
    assert [e.entry_type for e in ledger] == ["credit_sale", "reopen"]
    assert ledger[-1].amount_paisa == -150000 and ledger[-1].balance_after_paisa == 0
    assert "Voided INV-00001" in ledger[-1].note
    # No cash ever moved for this sale.
    assert shop.rows("SELECT * FROM cash_movements") == []
    audit = shop.rows("SELECT * FROM audit_logs ORDER BY id")[-1]
    assert audit["action"] == "sale.voided"
    assert "cash_refund=0.00" in audit["detail"] and "credit_reversed=1,500.00" in audit["detail"]


def test_reopen_permission_reason_and_missing_order(shop: Shop) -> None:
    sale = shop.make_sale()
    with pytest.raises(PermissionDenied):
        shop.orders.reopen_sale(restricted(shop, "pos.use", "sales.view"), sale.id, "Nope")
    with pytest.raises(PermissionDenied):
        shop.orders.void_sale(restricted(shop, "orders.manage"), sale.id, "Nope")
    with pytest.raises(ForgeError, match="Enter a reason to reopen this sale"):
        shop.orders.reopen_sale(shop.admin, sale.id, "   ")
    with pytest.raises(ForgeError, match="Enter a reason to void this sale"):
        shop.orders.void_sale(shop.admin, sale.id, "")
    with pytest.raises(ForgeError, match="Order not found"):
        shop.orders.reopen_sale(shop.admin, 99999, "Missing")
    with pytest.raises(ForgeError, match="Order not found"):
        shop.orders.void_sale(shop.admin, 99999, "Missing")

    open_order = shop.orders.save_order(
        shop.admin, order_type="takeaway", items=[CartItemInput(shop.cola.id, 1)]
    )
    with pytest.raises(ForgeError, match="Only completed sales can be reopened"):
        shop.orders.reopen_sale(shop.admin, open_order.id, "Not paid yet")
    with pytest.raises(ForgeError, match="Only completed sales can be voided"):
        shop.orders.void_sale(shop.admin, open_order.id, "Not paid yet")

    # Nothing was changed by any of the rejected attempts.
    still = shop.orders.get_order(sale.id)
    assert still.status == "completed" and len(still.payments) == 1
    assert shop.stock(shop.burger.id) == 8


def test_reopen_and_void_require_the_sale_to_belong_to_the_open_shift(shop: Shop) -> None:
    sale = shop.make_sale()  # cash Rs. 1,100.00, stock 8/9
    first_shift = shop.shift
    shop.register.close_shift(
        shop.admin, shop.register.expected_cash(first_shift.id)
    )

    # No shift open at all.
    with pytest.raises(ForgeError, match="Open the register shift before you reopen a sale"):
        shop.orders.reopen_sale(shop.admin, sale.id, "Needs correction")
    with pytest.raises(ForgeError, match="Open the register shift before you void a sale"):
        shop.orders.void_sale(shop.admin, sale.id, "Needs correction")
    assert shop.orders.get_order(sale.id).status == "completed"

    # A new shift is open, but the sale belongs to the earlier closed shift.
    shop.register.open_shift(shop.admin, OPENING_CASH)
    with pytest.raises(ForgeError, match="Only sales from the currently open register shift"):
        shop.orders.reopen_sale(shop.admin, sale.id, "Needs correction")
    with pytest.raises(ForgeError, match="Only sales from the currently open register shift"):
        shop.orders.void_sale(shop.admin, sale.id, "Needs correction")

    still = shop.orders.get_order(sale.id)
    assert still.status == "completed" and len(still.payments) == 1
    assert shop.stock(shop.burger.id) == 8 and shop.stock(shop.cola.id) == 9
    assert len(shop.rows("SELECT * FROM cash_movements")) == 1  # no refund written
    assert len(shop.orders.list_sales(shop.admin)) == 1

    # A sale taken in the new open shift can be reopened with only sales.void.
    new_sale = shop.make_sale(
        items=[CartItemInput(shop.cola.id, 2)],
        payments=[PaymentInput("cash", 20000)],
    )
    reopened = shop.orders.reopen_sale(
        restricted(shop, "sales.void"), new_sale.id, "Shift sale correction"
    )
    assert reopened.status == "open" and reopened.invoice_no is None
    assert shop.stock(shop.cola.id) == 9  # the first sale already used one cola


def test_reopen_keeps_open_dine_in_table_rule_intact(shop: Shop) -> None:
    table = shop.orders.list_tables()[0]
    order = shop.orders.save_order(
        shop.admin,
        order_type="dine_in",
        table_id=table.id,
        items=[CartItemInput(shop.burger.id, 1)],
    )
    sale = shop.orders.checkout(shop.admin, order.id, [PaymentInput("cash", 50000)])
    # Another open order can use the table once the first is completed.
    reopened = shop.orders.reopen_sale(shop.admin, sale.id, "Added a drink")
    assert reopened.status == "open" and reopened.table_id == table.id
    # While reopened, the table is occupied by this order again.
    tables = {t.id: t for t in shop.orders.list_tables()}
    assert tables[table.id].open_order_id == order.id
    with pytest.raises(ForgeError):
        shop.orders.save_order(
            shop.admin,
            order_type="dine_in",
            table_id=table.id,
            items=[CartItemInput(shop.cola.id, 1)],
        )
