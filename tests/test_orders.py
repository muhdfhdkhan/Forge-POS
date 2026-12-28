"""Tests for order entry, stock, payments, credit, cancellation, sales and dashboard."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.modules.auth import AuthService
from forgepos.modules.customers import CustomerService
from forgepos.modules.orders import (
    CartItemInput,
    OrderService,
    PaymentInput,
)
from forgepos.modules.products import ProductService
from forgepos.modules.register import RegisterService
from forgepos.modules.settings import SettingsService

OPENING_CASH = 500000  # Rs. 5,000.00


class Pos:
    """Small test harness wiring the operational services together."""

    def __init__(self, db, audit, auth, admin) -> None:
        self.db = db
        self.audit = audit
        self.auth = auth
        self.admin = admin
        self.settings = SettingsService(db, audit)
        self.customers = CustomerService(db, audit)
        self.catalog = ProductService(db, audit)
        self.register = RegisterService(db, audit, self.settings)
        self.orders = OrderService(db, audit, self.settings)

        categories = {category.name: category for category in self.catalog.list_categories()}
        burgers = categories["Burgers"]
        drinks = categories["Drinks"]
        self.burger = self.catalog.create_product(
            admin, sku="BRG-001", name="Zinger Burger", price_paisa=50000,
            category_id=burgers.id, stock_quantity=10, description="Crispy chicken burger",
        )
        self.cola = self.catalog.create_product(
            admin, sku="DRK-001", name="Cola 500ml", price_paisa=10000,
            category_id=drinks.id, stock_quantity=3,
        )
        self.pizza = self.catalog.create_product(
            admin, sku="PIZ-001", name="Pizza", price_paisa=120000,
            category_id=burgers.id, stock_quantity=0,
        )
        self.shift = self.register.open_shift(admin, OPENING_CASH)

    # ---- helpers ---------------------------------------------------------
    def save_takeaway(self, *items: CartItemInput | None, **kwargs):
        return self.orders.save_order(
            self.admin, order_type="takeaway", items=list(items) or [CartItemInput(self.burger.id, 1)], **kwargs
        )

    def stock(self, product_id: int) -> int:
        return self.catalog.get_product(product_id).stock_quantity

    def rows(self, sql: str, params: tuple = ()) -> list[dict]:
        with closing(self.db.connect()) as conn:
            return [dict(row) for row in conn.execute(sql, params)]

    def scalar(self, sql: str, params: tuple = ()):
        with closing(self.db.connect()) as conn:
            return conn.execute(sql, params).fetchone()[0]

    def customer_balance(self, customer_id: int) -> int:
        return self.customers.get_customer(customer_id).balance_paisa


@pytest.fixture()
def pos(db: Database, audit: AuditRepository, auth: AuthService, admin) -> Pos:
    return Pos(db, audit, auth, admin)


def restricted_actor() -> SimpleNamespace:
    return SimpleNamespace(id=9999, username="restricted", role="cashier", permissions=frozenset())


def only_pos_actor(admin) -> SimpleNamespace:
    return SimpleNamespace(id=admin.id, username="posonly", role="cashier", permissions=frozenset({"pos.use"}))


def set_stock(db: Database, product_id: int, quantity: int) -> None:
    with closing(db.connect()) as conn:
        with conn:
            conn.execute("UPDATE products SET stock_quantity = ? WHERE id = ?", (quantity, product_id))


# ------------------------------------------------------------------ order entry
def test_save_order_requires_pos_permission_and_open_shift(pos: Pos) -> None:
    with pytest.raises(PermissionDenied):
        pos.orders.save_order(
            restricted_actor(), order_type="takeaway", items=[CartItemInput(pos.burger.id, 1)]
        )

    register_closed = Pos.__new__(Pos)
    register_closed.__dict__.update(pos.__dict__)
    register_closed.register.close_shift(pos.admin, OPENING_CASH)
    with pytest.raises(ForgeError, match="Open a register shift before taking orders"):
        register_closed.save_takeaway()


def test_save_takeaway_order_snapshots_items_and_audits(pos: Pos, audit_actions) -> None:
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 2, notes="extra spicy"), CartItemInput(pos.cola.id, 1))

    assert order.order_no == "ORD-00001"
    assert order.invoice_no is None
    assert order.status == "open"
    assert order.order_type == "takeaway"
    assert order.order_type_label == "Takeaway"
    assert order.status_label == "Open"
    assert order.payment_status == "Unpaid"
    assert order.display_ref == "ORD-00001"
    assert order.customer_id is None
    assert order.customer_display == "Walk-in Customer"
    assert order.table_id is None
    assert order.table_display == "—"
    assert order.subtotal_paisa == 110000
    assert order.discount_paisa == 0
    assert order.tax_paisa == 0
    assert order.total_paisa == 110000
    assert order.paid_paisa == 0
    assert order.due_paisa == 0
    assert order.cashier_name == "Administrator"
    assert order.total_quantity == 3
    assert [(i.product_name, i.sku, i.unit_price_paisa, i.quantity, i.line_total_paisa, i.notes) for i in order.items] == [
        ("Zinger Burger", "BRG-001", 50000, 2, 100000, "extra spicy"),
        ("Cola 500ml", "DRK-001", 10000, 1, 10000, ""),
    ]
    # Saving a running order must not move stock.
    assert pos.stock(pos.burger.id) == 10
    assert pos.stock(pos.cola.id) == 3
    last = audit_actions()[-1]
    assert last == "order.created"
    detail = pos.rows("SELECT detail FROM audit_logs ORDER BY id DESC LIMIT 1")[0]["detail"]
    assert "ORD-00001" in detail and "total=1,100.00" in detail


def test_identical_product_and_note_lines_are_merged(pos: Pos) -> None:
    order = pos.save_takeaway(
        CartItemInput(pos.burger.id, 1), CartItemInput(pos.burger.id, 2), CartItemInput(pos.burger.id, 1, notes="spicy")
    )
    assert [(i.quantity, i.notes, i.line_total_paisa) for i in order.items] == [
        (3, "", 150000),
        (1, "spicy", 50000),
    ]


@pytest.mark.parametrize(
    ("order_type", "items", "kwargs", "message"),
    [
        ("takeaway", [], {}, "Add at least one product"),
        ("bogus", [CartItemInput(1, 1)], {}, "Select a valid order type"),
        ("takeaway", [CartItemInput(1, 0)], {}, "greater than zero"),
        ("takeaway", [CartItemInput(1, -2)], {}, "greater than zero"),
        ("takeaway", [CartItemInput(1, True)], {}, "greater than zero"),
        ("takeaway", [CartItemInput(9999, 1)], {}, "no longer available"),
        ("takeaway", [CartItemInput(1, 11)], {}, "Not enough stock for Zinger Burger"),
        ("takeaway", [CartItemInput(1, 1)], {"discount_paisa": -5}, "Discount must be zero or more"),
        ("takeaway", [CartItemInput(1, 1)], {"discount_paisa": 50001}, "Discount cannot be more than the subtotal"),
        ("delivery", [CartItemInput(1, 1)], {"delivery_charge_paisa": -1}, "Delivery charge must be zero or more"),
    ],
)
def test_save_order_validation(pos: Pos, order_type, items, kwargs, message) -> None:
    with pytest.raises(ForgeError, match=message):
        pos.orders.save_order(pos.admin, order_type=order_type, items=items, **kwargs)
    assert pos.orders.list_open_orders() == []


def test_out_of_stock_product_cannot_be_ordered(pos: Pos) -> None:
    with pytest.raises(ForgeError, match="Not enough stock for Pizza. Available: 0, requested: 1"):
        pos.save_takeaway(CartItemInput(pos.pizza.id, 1))


def test_inactive_product_cannot_be_ordered(pos: Pos) -> None:
    pos.catalog.update_product(
        pos.admin, pos.burger.id, sku=pos.burger.sku, name=pos.burger.name, price_paisa=pos.burger.price_paisa,
        category_id=pos.burger.category_id, stock_quantity=10, is_active=False,
    )
    with pytest.raises(ForgeError, match="no longer available"):
        pos.save_takeaway(CartItemInput(pos.burger.id, 1))


def test_tax_is_charged_on_discounted_subtotal(pos: Pos) -> None:
    pos.settings.update(pos.admin, {"tax_enabled": "1", "tax_percent": "5"})
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 2), discount_paisa=10000)

    assert order.subtotal_paisa == 100000
    assert order.discount_paisa == 10000
    assert order.tax_paisa == 4500  # 5% of (1000.00 - 100.00)
    assert order.total_paisa == 94500
    assert pos.shift.opening_cash_paisa == OPENING_CASH


def test_quote_totals_rounds_tax_to_nearest_paisa_and_validates(pos: Pos) -> None:
    pos.settings.update(pos.admin, {"tax_enabled": "1", "tax_percent": "5"})
    quote = pos.orders.quote_totals(subtotal_paisa=333)
    assert quote["tax_paisa"] == 17  # 16.65 rounds half up
    assert quote["total_paisa"] == 350

    quote = pos.orders.quote_totals(subtotal_paisa=333, discount_paisa=100, delivery_charge_paisa=50)
    assert quote["tax_paisa"] == 12  # 11.65 rounds half up
    assert quote["total_paisa"] == 333 - 100 + 50 + 12

    pos.settings.update(pos.admin, {"tax_enabled": "0"})
    assert pos.orders.quote_totals(subtotal_paisa=333)["tax_paisa"] == 0
    with pytest.raises(ForgeError, match="Discount cannot be more"):
        pos.orders.quote_totals(subtotal_paisa=100, discount_paisa=101)
    with pytest.raises(ForgeError, match="Subtotal must be zero or more"):
        pos.orders.quote_totals(subtotal_paisa=-1)


# ------------------------------------------------------------------- dine-in
def test_dine_in_requires_table_and_prevents_double_occupancy(pos: Pos) -> None:
    with pytest.raises(ForgeError, match="Select a table for a dine-in order"):
        pos.orders.save_order(pos.admin, order_type="dine_in", items=[CartItemInput(pos.burger.id, 1)])
    with pytest.raises(ForgeError, match="Select a valid active table"):
        pos.orders.save_order(pos.admin, order_type="dine_in", items=[CartItemInput(pos.burger.id, 1)], table_id=999)

    tables = pos.orders.list_tables()
    assert [t.name for t in tables] == [f"T-0{i}" for i in range(1, 9)]
    assert all(t.is_occupied is False and t.open_order_id is None for t in tables)
    table = tables[0]

    order = pos.orders.save_order(
        pos.admin, order_type="dine_in", items=[CartItemInput(pos.burger.id, 1)], table_id=table.id
    )
    assert order.order_type == "dine_in"
    assert order.order_type_label == "Dine-in"
    assert order.table_id == table.id
    assert order.table_name == "T-01"
    assert order.table_display == "T-01"

    occupied = {t.id: t for t in pos.orders.list_tables()}[table.id]
    assert occupied.is_occupied is True
    assert occupied.open_order_id == order.id
    assert occupied.open_order_no == order.order_no
    recalled = pos.orders.get_open_order_for_table(table.id)
    assert recalled is not None and recalled.id == order.id

    with pytest.raises(ForgeError, match="Table T-01 already has an open order"):
        pos.orders.save_order(
            pos.admin, order_type="dine_in", items=[CartItemInput(pos.cola.id, 1)], table_id=table.id
        )

    # Editing the same order on the same table is allowed.
    edited = pos.orders.save_order(
        pos.admin, order_type="dine_in", items=[CartItemInput(pos.burger.id, 2)], table_id=table.id, order_id=order.id
    )
    assert edited.id == order.id and edited.total_paisa == 100000

    # A second table is independent.
    other = pos.orders.save_order(
        pos.admin, order_type="dine_in", items=[CartItemInput(pos.cola.id, 1)], table_id=tables[1].id
    )
    assert other.table_name == "T-02"


# ------------------------------------------------------------------- delivery
def test_delivery_requires_contact_and_address(pos: Pos) -> None:
    items = [CartItemInput(pos.burger.id, 1)]
    with pytest.raises(ForgeError, match="Customer name is required for delivery"):
        pos.orders.save_order(pos.admin, order_type="delivery", items=items)
    with pytest.raises(ForgeError, match="Phone number is required for delivery"):
        pos.orders.save_order(pos.admin, order_type="delivery", items=items, customer_name="Ali")
    with pytest.raises(ForgeError, match="Delivery address is required for delivery"):
        pos.orders.save_order(
            pos.admin, order_type="delivery", items=items, customer_name="Ali", customer_phone="0300-1234567"
        )


def test_delivery_prefills_registered_customer_and_adds_charge(pos: Pos) -> None:
    ali = pos.customers.create_customer(
        pos.admin, name="Ali Khan", phone="0300-1234567", address="House 12, Street 4"
    )
    order = pos.orders.save_order(
        pos.admin,
        order_type="delivery",
        items=[CartItemInput(pos.burger.id, 1), CartItemInput(pos.cola.id, 1)],
        customer_id=ali.id,
        delivery_charge_paisa=5000,
        notes="Ring the bell twice",
    )
    assert order.customer_id == ali.id
    assert order.customer_name == "Ali Khan"
    assert order.customer_phone == "0300-1234567"
    assert order.delivery_address == "House 12, Street 4"
    assert order.delivery_charge_paisa == 5000
    assert order.notes == "Ring the bell twice"
    assert order.subtotal_paisa == 60000
    assert order.total_paisa == 65000

    # Explicit delivery details override the customer record.
    explicit = pos.orders.save_order(
        pos.admin,
        order_type="delivery",
        items=[CartItemInput(pos.cola.id, 1)],
        customer_id=ali.id,
        customer_name="Ali K.",
        customer_phone="0321-0000000",
        delivery_address="Office 3, Blue Area",
        delivery_charge_paisa=8000,
    )
    assert (explicit.customer_name, explicit.customer_phone, explicit.delivery_address) == (
        "Ali K.", "0321-0000000", "Office 3, Blue Area"
    )
    assert explicit.total_paisa == 18000


def test_delivery_charge_is_ignored_for_takeaway_and_dine_in(pos: Pos) -> None:
    takeaway = pos.orders.save_order(
        pos.admin, order_type="takeaway", items=[CartItemInput(pos.burger.id, 1)],
        delivery_charge_paisa=9000, delivery_address="Should be cleared", customer_name="Walk in",
    )
    assert takeaway.delivery_charge_paisa == 0
    assert takeaway.delivery_address == ""
    assert takeaway.total_paisa == 50000

    dine_in = pos.orders.save_order(
        pos.admin, order_type="dine_in", items=[CartItemInput(pos.burger.id, 1)],
        table_id=1, delivery_charge_paisa=9000,
    )
    assert dine_in.delivery_charge_paisa == 0
    assert dine_in.total_paisa == 50000


# -------------------------------------------------------------------- editing
def test_edit_open_order_replaces_items_and_keeps_captured_price(pos: Pos, audit_actions) -> None:
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    assert order.total_paisa == 50000

    # Menu price changes after the line was added.
    pos.catalog.update_product(
        pos.admin, pos.burger.id, sku=pos.burger.sku, name=pos.burger.name, price_paisa=60000,
        category_id=pos.burger.category_id, stock_quantity=10,
    )
    edited = pos.orders.save_order(
        pos.admin, order_type="takeaway", items=[CartItemInput(pos.burger.id, 2), CartItemInput(pos.cola.id, 1)],
        order_id=order.id, customer_name="Walk-in", notes="Updated",
    )
    assert edited.id == order.id
    assert edited.order_no == order.order_no
    assert edited.subtotal_paisa == 2 * 50000 + 10000  # old burger price kept; cola at current price
    assert edited.notes == "Updated"
    assert len(edited.items) == 2
    assert pos.scalar("SELECT COUNT(*) FROM order_items WHERE order_id = ?", (order.id,)) == 2
    assert audit_actions()[-1] == "order.updated"

    # A newly added line uses the current menu price.
    added = pos.orders.save_order(
        pos.admin, order_type="takeaway", items=[CartItemInput(pos.burger.id, 1), CartItemInput(pos.cola.id, 2)],
        order_id=order.id,
    )
    assert added.subtotal_paisa == 50000 + 20000
    assert pos.orders.list_open_orders()[0].id == order.id


def test_edit_requires_orders_manage_and_an_open_order(pos: Pos) -> None:
    with pytest.raises(PermissionDenied):
        pos.orders.save_order(
            restricted_actor(), order_type="takeaway", items=[CartItemInput(pos.burger.id, 1)]
        )
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    with pytest.raises(PermissionDenied):
        pos.orders.save_order(
            only_pos_actor(pos.admin), order_type="takeaway", items=[CartItemInput(pos.burger.id, 1)], order_id=order.id
        )
    with pytest.raises(ForgeError, match="Order not found"):
        pos.orders.save_order(
            pos.admin, order_type="takeaway", items=[CartItemInput(pos.burger.id, 1)], order_id=9999
        )
    pos.orders.cancel_order(pos.admin, order.id, "Customer left")
    with pytest.raises(ForgeError, match="Only open orders can be edited"):
        pos.orders.save_order(
            pos.admin, order_type="takeaway", items=[CartItemInput(pos.burger.id, 1)], order_id=order.id
        )


def test_edit_cannot_reduce_stock_below_requested_quantity(pos: Pos) -> None:
    order = pos.save_takeaway(CartItemInput(pos.cola.id, 3))
    with pytest.raises(ForgeError, match="Not enough stock for Cola 500ml. Available: 3, requested: 4"):
        pos.orders.save_order(
            pos.admin, order_type="takeaway", items=[CartItemInput(pos.cola.id, 4)], order_id=order.id
        )
    assert pos.orders.get_order(order.id).total_paisa == 30000


# ------------------------------------------------------------------- checkout
def test_cash_checkout_completes_sale_updates_stock_and_cash_drawer(pos: Pos, audit_actions) -> None:
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 2), CartItemInput(pos.cola.id, 1))
    assert order.total_paisa == 110000

    paid = pos.orders.checkout(
        pos.admin, order.id, [PaymentInput("cash", 110000, received_paisa=120000)]
    )
    assert paid.status == "completed"
    assert paid.status_label == "Completed"
    assert paid.invoice_no == "INV-00001"
    assert paid.display_ref == "INV-00001"
    assert paid.paid_paisa == 110000
    assert paid.due_paisa == 0
    assert paid.payment_status == "Paid"
    assert paid.payment_summary == "Cash 1,100.00"
    assert paid.completed_at is not None
    assert paid.shift_id == pos.shift.id
    assert paid.is_credit_sale is False

    assert len(paid.payments) == 1
    payment = paid.payments[0]
    assert payment.method == "cash"
    assert payment.method_label == "Cash"
    assert payment.amount_paisa == 110000
    assert payment.received_paisa == 120000
    assert payment.change_paisa == 10000

    # Stock deducted and ledger written.
    assert pos.stock(pos.burger.id) == 8
    assert pos.stock(pos.cola.id) == 2
    burger_moves = pos.rows(
        "SELECT * FROM inventory_movements WHERE product_id = ? ORDER BY id", (pos.burger.id,)
    )
    assert [(m["reason"], m["change_qty"], m["quantity_after"], m["reference_type"], m["reference_id"]) for m in burger_moves] == [
        ("opening", 10, 10, "product", pos.burger.id),
        ("sale", -2, 8, "order", order.id),
    ]
    assert burger_moves[-1]["user_id"] == pos.admin.id

    # Only the sale amount (not the change) enters the cash drawer.
    movements = pos.rows("SELECT * FROM cash_movements WHERE shift_id = ?", (pos.shift.id,))
    assert len(movements) == 1
    assert movements[0]["movement_type"] == "sale"
    assert movements[0]["amount_paisa"] == 110000
    assert movements[0]["reference_type"] == "payment"
    assert movements[0]["reference_id"] == payment.id
    assert "INV-00001" in movements[0]["note"]
    assert pos.register.expected_cash(pos.shift.id) == OPENING_CASH + 110000
    assert pos.register.cash_sales_total(pos.shift.id) == 110000

    assert audit_actions()[-1] == "sale.completed"
    assert pos.orders.list_open_orders() == []
    assert [o.id for o in pos.orders.list_recent_completed()] == [order.id]
    assert pos.orders.get_open_order_for_table(1) is None


def test_cash_received_defaults_to_exact_amount(pos: Pos) -> None:
    order = pos.save_takeaway(CartItemInput(pos.cola.id, 1))
    paid = pos.orders.checkout(pos.admin, order.id, [PaymentInput("cash", order.total_paisa)])
    assert paid.payments[0].received_paisa == order.total_paisa
    assert paid.payments[0].change_paisa == 0


def test_split_payment_with_card_and_bank_records_each_tender(pos: Pos) -> None:
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 2))  # 1000.00
    paid = pos.orders.checkout(
        pos.admin,
        order.id,
        [
            PaymentInput("cash", 20000, received_paisa=20000),
            PaymentInput("card", 50000, reference="AUTH-7781"),
            PaymentInput("bank", 30000, reference="TXN-990"),
        ],
    )
    assert paid.paid_paisa == 100000
    assert paid.due_paisa == 0
    assert paid.payment_summary == "Cash 200.00 + Card 500.00 + Bank Transfer 300.00"
    assert [(p.method, p.amount_paisa, p.reference, p.received_paisa, p.change_paisa) for p in paid.payments] == [
        ("cash", 20000, "", 20000, 0),
        ("card", 50000, "AUTH-7781", None, 0),
        ("bank", 30000, "TXN-990", None, 0),
    ]
    # Only the cash tender moves the drawer.
    movements = pos.rows("SELECT amount_paisa FROM cash_movements WHERE shift_id = ?", (pos.shift.id,))
    assert [m["amount_paisa"] for m in movements] == [20000]


@pytest.mark.parametrize(
    ("payments", "message"),
    [
        ([], "Add at least one payment"),
        ([PaymentInput("cheque", 100000)], "Select a valid payment method"),
        ([PaymentInput("cash", 0)], "greater than zero"),
        ([PaymentInput("cash", -100)], "greater than zero"),
        ([PaymentInput("cash", 100000, received_paisa=99999)], "Cash received cannot be less"),
        ([PaymentInput("cash", 40000), PaymentInput("card", 50000)], "Payments must equal the order total"),
        ([PaymentInput("cash", 60000), PaymentInput("card", 50000)], "Payments must equal the order total"),
        ([PaymentInput("cash", 50000, received_paisa="lots")], "whole number"),
    ],
)
def test_checkout_rejects_invalid_payments_without_side_effects(pos: Pos, payments, message) -> None:
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 2))  # 100000

    with pytest.raises(ForgeError, match=message):
        pos.orders.checkout(pos.admin, order.id, payments)

    still_open = pos.orders.get_order(order.id)
    assert still_open.status == "open"
    assert still_open.invoice_no is None
    assert pos.stock(pos.burger.id) == 10
    assert pos.rows("SELECT * FROM payments") == []
    assert pos.rows("SELECT * FROM cash_movements") == []
    assert pos.scalar("SELECT COUNT(*) FROM inventory_movements WHERE reason = 'sale'") == 0


def test_checkout_requires_open_shift_and_permission(pos: Pos) -> None:
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    with pytest.raises(PermissionDenied):
        pos.orders.checkout(
            SimpleNamespace(id=9999, username="restricted", role="cashier", permissions=frozenset()),
            order.id,
            [PaymentInput("cash", 50000)],
        )

    pos.register.close_shift(pos.admin, OPENING_CASH)
    with pytest.raises(ForgeError, match="Open a register shift before taking payments"):
        pos.orders.checkout(pos.admin, order.id, [PaymentInput("cash", 50000)])
    assert pos.orders.get_order(order.id).status == "open"
    assert pos.rows("SELECT * FROM payments") == []


def test_checkout_double_submit_is_rejected_and_does_not_duplicate(pos: Pos) -> None:
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    pos.orders.checkout(pos.admin, order.id, [PaymentInput("cash", 50000)])

    with pytest.raises(ForgeError, match="already completed"):
        pos.orders.checkout(pos.admin, order.id, [PaymentInput("cash", 50000)])

    assert pos.stock(pos.burger.id) == 9
    assert pos.scalar("SELECT COUNT(*) FROM payments WHERE order_id = ?", (order.id,)) == 1
    assert pos.scalar("SELECT COUNT(*) FROM cash_movements WHERE shift_id = ?", (pos.shift.id,)) == 1
    assert pos.register.expected_cash(pos.shift.id) == OPENING_CASH + 50000


def test_checkout_is_atomic_when_stock_is_no_longer_sufficient(pos: Pos) -> None:
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 1), CartItemInput(pos.cola.id, 3))
    set_stock(pos.db, pos.cola.id, 2)

    with pytest.raises(ForgeError, match="Not enough stock for Cola 500ml. Available: 2, required: 3"):
        pos.orders.checkout(pos.admin, order.id, [PaymentInput("cash", order.total_paisa)])

    assert pos.orders.get_order(order.id).status == "open"
    assert pos.stock(pos.burger.id) == 10  # first line was not deducted
    assert pos.stock(pos.cola.id) == 2
    assert pos.rows("SELECT * FROM payments") == []
    assert pos.rows("SELECT * FROM cash_movements") == []
    assert pos.scalar("SELECT COUNT(*) FROM inventory_movements WHERE reason = 'sale'") == 0


def test_checkout_unknown_or_cancelled_order(pos: Pos) -> None:
    with pytest.raises(ForgeError, match="Order not found"):
        pos.orders.checkout(pos.admin, 999, [PaymentInput("cash", 100)])

    order = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    pos.orders.cancel_order(pos.admin, order.id, "No longer wanted")
    with pytest.raises(ForgeError, match="Only open orders can be checked out"):
        pos.orders.checkout(pos.admin, order.id, [PaymentInput("cash", 50000)])


def test_zero_total_order_completes_without_payment(pos: Pos) -> None:
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 1), discount_paisa=50000)
    assert order.total_paisa == 0

    paid = pos.orders.checkout(pos.admin, order.id, [])
    assert paid.status == "completed"
    assert paid.paid_paisa == 0
    assert paid.due_paisa == 0
    assert paid.payment_summary == "No payment due"
    assert paid.payments == ()
    assert pos.stock(pos.burger.id) == 9
    assert pos.register.expected_cash(pos.shift.id) == OPENING_CASH

    # A zero-total order rejects any tender.
    second = pos.save_takeaway(CartItemInput(pos.burger.id, 1), discount_paisa=50000)
    with pytest.raises(ForgeError, match="Payments must equal the order total"):
        pos.orders.checkout(pos.admin, second.id, [PaymentInput("cash", 100)])


# --------------------------------------------------------------- credit sales
def test_credit_requires_registered_non_default_customer(pos: Pos) -> None:
    # No customer at all.
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    with pytest.raises(ForgeError, match="Credit sales need a registered customer"):
        pos.orders.checkout(pos.admin, order.id, [PaymentInput("credit", 50000)])
    assert pos.orders.get_order(order.id).status == "open"
    assert pos.stock(pos.burger.id) == 10
    assert pos.rows("SELECT * FROM payments") == []
    assert pos.register.expected_cash(pos.shift.id) == OPENING_CASH

    # Explicitly selecting the default Walk-in Customer is still refused.
    walk_in = pos.save_takeaway(CartItemInput(pos.cola.id, 1), customer_id=1)
    assert walk_in.customer_display == "Walk-in Customer"
    with pytest.raises(ForgeError, match="Credit sales need a registered customer"):
        pos.orders.checkout(pos.admin, walk_in.id, [PaymentInput("credit", 10000)])

    # A free-text name without a customer account does not count.
    text_only = pos.save_takeaway(CartItemInput(pos.cola.id, 1), customer_name="Ali Khan")
    with pytest.raises(ForgeError, match="Credit sales need a registered customer"):
        pos.orders.checkout(pos.admin, text_only.id, [PaymentInput("credit", 10000)])


def test_partial_payment_with_credit_increases_customer_balance(pos: Pos) -> None:
    ali = pos.customers.create_customer(
        pos.admin, name="Ali Khan", phone="0300-1234567", address="House 12"
    )
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 2), customer_id=ali.id)  # 1000.00

    paid = pos.orders.checkout(
        pos.admin,
        order.id,
        [PaymentInput("cash", 30000, received_paisa=50000), PaymentInput("credit", 70000)],
    )
    assert paid.status == "completed"
    assert paid.total_paisa == 100000
    assert paid.paid_paisa == 30000
    assert paid.due_paisa == 70000
    assert paid.payment_status == "Credit due"
    assert paid.is_credit_sale is True
    assert paid.payment_summary == "Cash 300.00 + Credit (Udhaar) 700.00"
    assert [(p.method, p.amount_paisa, p.change_paisa) for p in paid.payments] == [
        ("cash", 30000, 20000),
        ("credit", 70000, 0),
    ]
    assert pos.customer_balance(ali.id) == 70000
    assert pos.stock(pos.burger.id) == 8
    # Only cash enters the drawer; change is not revenue.
    movements = pos.rows("SELECT movement_type, amount_paisa FROM cash_movements WHERE shift_id = ?", (pos.shift.id,))
    assert movements == [{"movement_type": "sale", "amount_paisa": 30000}]
    assert pos.register.expected_cash(pos.shift.id) == OPENING_CASH + 30000

    # A second credit sale accumulates the balance.
    second = pos.save_takeaway(CartItemInput(pos.cola.id, 1), customer_id=ali.id)
    pos.orders.checkout(pos.admin, second.id, [PaymentInput("credit", 10000)])
    assert pos.customer_balance(ali.id) == 80000


def test_credit_cannot_exceed_order_total(pos: Pos) -> None:
    ali = pos.customers.create_customer(pos.admin, name="Ali Khan", phone="0300-1234567")
    order = pos.save_takeaway(CartItemInput(pos.cola.id, 1), customer_id=ali.id)  # 100.00
    with pytest.raises(ForgeError, match="Payments must equal the order total"):
        pos.orders.checkout(pos.admin, order.id, [PaymentInput("credit", 20000)])
    assert pos.customer_balance(ali.id) == 0
    assert pos.orders.get_order(order.id).status == "open"


def test_inactive_customer_cannot_receive_credit_or_be_selected(pos: Pos) -> None:
    ali = pos.customers.create_customer(pos.admin, name="Ali Khan", phone="0300-1234567")
    order = pos.save_takeaway(CartItemInput(pos.cola.id, 1), customer_id=ali.id)
    with closing(pos.db.connect()) as conn:
        with conn:
            conn.execute("UPDATE customers SET is_active = 0 WHERE id = ?", (ali.id,))
    with pytest.raises(ForgeError, match="inactive"):
        pos.orders.checkout(pos.admin, order.id, [PaymentInput("credit", 10000)])
    with pytest.raises(ForgeError, match="inactive"):
        pos.save_takeaway(CartItemInput(pos.cola.id, 1), customer_id=ali.id)


def test_completed_sale_keeps_item_snapshot_after_menu_changes(pos: Pos) -> None:
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    pos.orders.checkout(pos.admin, order.id, [PaymentInput("cash", 50000)])
    pos.catalog.update_product(
        pos.admin, pos.burger.id, sku="BRG-001", name="Zinger Burger Mega", price_paisa=75000,
        category_id=pos.burger.category_id, stock_quantity=9,
    )
    sale = pos.orders.get_order(order.id)
    assert [(i.product_name, i.unit_price_paisa, i.line_total_paisa) for i in sale.items] == [
        ("Zinger Burger", 50000, 50000)
    ]
    assert sale.total_paisa == 50000


# -------------------------------------------------------------- cancellation
def test_cancel_order_requires_permission_and_reason(pos: Pos, audit_actions) -> None:
    order = pos.orders.save_order(
        pos.admin, order_type="dine_in", items=[CartItemInput(pos.burger.id, 1)], table_id=1
    )
    with pytest.raises(PermissionDenied):
        pos.orders.cancel_order(only_pos_actor(pos.admin), order.id, "Changed mind")
    with pytest.raises(ForgeError, match="Enter a reason for cancelling the order"):
        pos.orders.cancel_order(pos.admin, order.id, "   ")
    assert pos.orders.get_order(order.id).status == "open"

    cancelled = pos.orders.cancel_order(pos.admin, order.id, "Customer changed mind")
    assert cancelled.status == "cancelled"
    assert cancelled.status_label == "Cancelled"
    assert cancelled.payment_status == "Cancelled"
    assert cancelled.cancel_reason == "Customer changed mind"
    assert cancelled.cancelled_at is not None
    assert audit_actions()[-1] == "order.cancelled"
    assert "reason=Customer changed mind" in pos.rows("SELECT detail FROM audit_logs ORDER BY id DESC LIMIT 1")[0]["detail"]

    # Cancelling frees the table for the next order.
    table = {t.id: t for t in pos.orders.list_tables()}[1]
    assert table.is_occupied is False
    assert pos.orders.get_open_order_for_table(1) is None
    replacement = pos.orders.save_order(
        pos.admin, order_type="dine_in", items=[CartItemInput(pos.burger.id, 1)], table_id=1
    )
    assert replacement.id != order.id

    with pytest.raises(ForgeError, match="Only open orders can be cancelled"):
        pos.orders.cancel_order(pos.admin, order.id, "Again")
    with pytest.raises(ForgeError, match="Order not found"):
        pos.orders.cancel_order(pos.admin, 9999, "Nope")


def test_completed_sale_cannot_be_cancelled(pos: Pos) -> None:
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    pos.orders.checkout(pos.admin, order.id, [PaymentInput("cash", 50000)])
    with pytest.raises(ForgeError, match="Only open orders can be cancelled"):
        pos.orders.cancel_order(pos.admin, order.id, "Too late")
    assert pos.orders.get_order(order.id).status == "completed"
    assert pos.stock(pos.burger.id) == 9


# ------------------------------------------------------------- lists and sales
def test_list_open_orders_filters_by_type_in_creation_order(pos: Pos) -> None:
    takeaway = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    delivery = pos.orders.save_order(
        pos.admin, order_type="delivery", items=[CartItemInput(pos.cola.id, 1)],
        customer_name="Ali", customer_phone="0300", delivery_address="House 1",
    )
    dine_in = pos.orders.save_order(
        pos.admin, order_type="dine_in", items=[CartItemInput(pos.burger.id, 1)], table_id=2
    )
    cancelled = pos.save_takeaway(CartItemInput(pos.cola.id, 1))
    pos.orders.cancel_order(pos.admin, cancelled.id, "Void")

    assert [o.id for o in pos.orders.list_open_orders()] == [takeaway.id, delivery.id, dine_in.id]
    assert [o.id for o in pos.orders.list_open_orders("takeaway")] == [takeaway.id]
    assert [o.id for o in pos.orders.list_open_orders("delivery")] == [delivery.id]
    assert [o.id for o in pos.orders.list_open_orders("dine_in")] == [dine_in.id]
    with pytest.raises(ForgeError, match="Select a valid order type"):
        pos.orders.list_open_orders("bogus")


def _seed_sales(pos: Pos):
    """Create three completed sales today and two non-sales orders."""
    ali = pos.customers.create_customer(
        pos.admin, name="Ali Khan", phone="0300-1234567", address="House 12"
    )
    first = pos.save_takeaway(CartItemInput(pos.burger.id, 1))  # 500.00 cash
    pos.orders.checkout(pos.admin, first.id, [PaymentInput("cash", first.total_paisa)])
    second = pos.orders.save_order(
        pos.admin, order_type="delivery", items=[CartItemInput(pos.cola.id, 1)],
        customer_id=ali.id, delivery_charge_paisa=5000,  # 150.00 card
    )
    pos.orders.checkout(pos.admin, second.id, [PaymentInput("card", second.total_paisa, reference="A1")])
    third = pos.orders.save_order(
        pos.admin, order_type="dine_in", items=[CartItemInput(pos.burger.id, 1)], table_id=1, customer_id=ali.id
    )
    pos.orders.checkout(pos.admin, third.id, [PaymentInput("credit", third.total_paisa)])  # 500.00 credit
    open_order = pos.save_takeaway(CartItemInput(pos.cola.id, 1))
    cancelled = pos.save_takeaway(CartItemInput(pos.cola.id, 1))
    pos.orders.cancel_order(pos.admin, cancelled.id, "Test cancel")
    return ali, first, second, third, open_order, cancelled


def test_list_sales_returns_only_completed_sales_newest_first(pos: Pos) -> None:
    _, first, second, third, _, _ = _seed_sales(pos)
    sales = pos.orders.list_sales(pos.admin)
    assert [s.id for s in sales] == [third.id, second.id, first.id]
    assert all(s.status == "completed" and s.invoice_no for s in sales)
    assert [s.invoice_no for s in sales] == ["INV-00003", "INV-00002", "INV-00001"]
    assert sales[0].payment_status == "Credit due"
    assert sales[1].payment_status == "Paid"
    assert sales[2].payment_summary == "Cash 500.00"
    assert [s.id for s in pos.orders.list_sales(pos.admin, limit=2)] == [third.id, second.id]

    # Role permission is enforced before filters are applied.
    with pytest.raises(PermissionDenied):
        pos.orders.list_sales(restricted_actor())


def test_list_sales_date_filters_and_validation(pos: Pos) -> None:
    _, first, second, third, _, _ = _seed_sales(pos)
    today = datetime.now().strftime("%Y-%m-%d")
    yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")

    assert [s.id for s in pos.orders.list_sales(pos.admin, date_from=today, date_to=today)] == [third.id, second.id, first.id]
    assert pos.orders.list_sales(pos.admin, date_to=yesterday) == []
    assert pos.orders.list_sales(pos.admin, date_from=tomorrow) == []

    # A sale recorded two days ago only appears in ranges that include it.
    two_days_ago = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d 12:00:00")
    with closing(pos.db.connect()) as conn:
        with conn:
            conn.execute("UPDATE orders SET completed_at = ? WHERE id = ?", (two_days_ago, first.id))
    assert [s.id for s in pos.orders.list_sales(pos.admin)] == [third.id, second.id, first.id]
    assert [s.id for s in pos.orders.list_sales(pos.admin, date_from=today)] == [third.id, second.id]
    assert [s.id for s in pos.orders.list_sales(pos.admin, date_to=yesterday)] == [first.id]
    old_day = two_days_ago[:10]
    assert [s.id for s in pos.orders.list_sales(pos.admin, date_from=old_day, date_to=old_day)] == [first.id]

    with pytest.raises(ForgeError, match="From date must use the YYYY-MM-DD format"):
        pos.orders.list_sales(pos.admin, date_from="25-12-2026")
    with pytest.raises(ForgeError, match="To date must use the YYYY-MM-DD format"):
        pos.orders.list_sales(pos.admin, date_to="2026-13-01")
    with pytest.raises(ForgeError, match="From date cannot be after To date"):
        pos.orders.list_sales(pos.admin, date_from=today, date_to=yesterday)


def test_list_sales_search_and_type_filter(pos: Pos) -> None:
    _, first, second, third, _, _ = _seed_sales(pos)

    assert [s.id for s in pos.orders.list_sales(pos.admin, search="Ali")] == [third.id, second.id]
    assert [s.id for s in pos.orders.list_sales(pos.admin, search="INV-00001")] == [first.id]
    assert [s.id for s in pos.orders.list_sales(pos.admin, search=first.order_no)] == [first.id]
    assert [s.id for s in pos.orders.list_sales(pos.admin, search="T-01")] == [third.id]
    assert [s.id for s in pos.orders.list_sales(pos.admin, search="0300-1234567")] == [third.id, second.id]
    assert [s.id for s in pos.orders.list_sales(pos.admin, search="nobody")] == []
    assert [s.id for s in pos.orders.list_sales(pos.admin, order_type="delivery")] == [second.id]
    assert [s.id for s in pos.orders.list_sales(pos.admin, order_type="dine_in")] == [third.id]
    with pytest.raises(ForgeError, match="Select a valid order type"):
        pos.orders.list_sales(pos.admin, order_type="bogus")


def test_recent_completed_orders_exclude_open_and_cancelled(pos: Pos) -> None:
    _, first, second, third, _, _ = _seed_sales(pos)
    assert [o.id for o in pos.orders.list_recent_completed(limit=2)] == [third.id, second.id]
    assert [o.id for o in pos.orders.list_recent_completed(order_type="delivery")] == [second.id]
    assert [o.id for o in pos.orders.list_recent_completed(limit=10)] == [third.id, second.id, first.id]


# ------------------------------------------------------------------ dashboard
def test_dashboard_stats_come_from_recorded_transactions(pos: Pos) -> None:
    ali = pos.customers.create_customer(pos.admin, name="Ali Khan", phone="0300-1234567", address="House 12")

    # Nothing sold yet.
    stats = pos.orders.dashboard_stats()
    assert stats["today_total_paisa"] == 0
    assert stats["today_order_count"] == 0
    assert stats["today_payments"] == {"cash": 0, "card": 0, "bank": 0, "credit": 0}
    assert stats["open_orders"] == 0
    assert stats["occupied_tables"] == 0
    assert stats["active_products"] == 3
    assert stats["out_of_stock"] == 1
    assert stats["active_customers"] == 1
    assert stats["credit_outstanding_paisa"] == 0

    # A running dine-in order occupies a table but is not a sale.
    dine_in = pos.orders.save_order(
        pos.admin, order_type="dine_in", items=[CartItemInput(pos.burger.id, 1)], table_id=1, customer_id=ali.id
    )
    stats = pos.orders.dashboard_stats()
    assert stats["today_total_paisa"] == 0
    assert stats["open_orders"] == 1
    assert stats["open_dine_in"] == 1
    assert stats["occupied_tables"] == 1

    # Cash takeaway sale: 2 burgers = 1,000.00.
    takeaway = pos.save_takeaway(CartItemInput(pos.burger.id, 2))
    pos.orders.checkout(pos.admin, takeaway.id, [PaymentInput("cash", 100000)])
    # Card delivery sale: cola + 50.00 delivery = 150.00.
    delivery = pos.orders.save_order(
        pos.admin, order_type="delivery", items=[CartItemInput(pos.cola.id, 1)],
        customer_id=ali.id, delivery_charge_paisa=5000,
    )
    pos.orders.checkout(pos.admin, delivery.id, [PaymentInput("card", 15000)])
    # Credit settlement of the running dine-in order: 500.00 on Ali's account.
    pos.orders.checkout(pos.admin, dine_in.id, [PaymentInput("credit", 50000)])

    stats = pos.orders.dashboard_stats()
    assert stats["today_order_count"] == 3
    assert stats["today_total_paisa"] == 100000 + 15000 + 50000
    assert stats["today_payments"] == {"cash": 100000, "card": 15000, "bank": 0, "credit": 50000}
    assert stats["open_orders"] == 0
    assert stats["occupied_tables"] == 0
    assert stats["credit_outstanding_paisa"] == 50000
    assert pos.customer_balance(ali.id) == 50000
    assert pos.stock(pos.burger.id) == 10 - 2 - 1
    assert pos.stock(pos.cola.id) == 3 - 1

    # Open and cancelled orders do not count as sales.
    pending = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    cancelled = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    pos.orders.cancel_order(pos.admin, cancelled.id, "Test")
    stats = pos.orders.dashboard_stats()
    assert stats["today_order_count"] == 3
    assert stats["today_total_paisa"] == 165000
    assert stats["open_orders"] == 1
    assert stats["open_takeaway"] == 1
    assert pos.orders.get_order(pending.id).status == "open"


def test_dashboard_charts_summarise_recent_sales_today(pos: Pos) -> None:
    empty = pos.orders.dashboard_charts()
    assert len(empty["trend"]) == 7
    assert all(point["total_paisa"] == 0 and point["order_count"] == 0 for point in empty["trend"])
    assert empty["trend"][-1]["date"] == datetime.now().strftime("%Y-%m-%d")
    assert [point["label"] for point in empty["trend"]][-1] == datetime.now().strftime("%a %d")
    assert [item["method"] for item in empty["payment_mix"]] == ["cash", "card", "bank", "credit"]
    assert all(item["amount_paisa"] == 0 for item in empty["payment_mix"])
    assert [item["order_type"] for item in empty["order_type_mix"]] == ["takeaway", "delivery", "dine_in"]
    assert all(item["count"] == 0 and item["total_paisa"] == 0 for item in empty["order_type_mix"])
    assert empty["top_products"] == []

    ali = pos.customers.create_customer(
        pos.admin, name="Ali Khan", phone="0300-1234567", address="House 12"
    )
    takeaway = pos.save_takeaway(CartItemInput(pos.burger.id, 2))
    pos.orders.checkout(pos.admin, takeaway.id, [PaymentInput("cash", 100000)])
    delivery = pos.orders.save_order(
        pos.admin,
        order_type="delivery",
        items=[CartItemInput(pos.cola.id, 1)],
        customer_id=ali.id,
        delivery_charge_paisa=5000,
    )
    pos.orders.checkout(pos.admin, delivery.id, [PaymentInput("card", 15000)])
    dine_in = pos.orders.save_order(
        pos.admin, order_type="dine_in", table_id=1, items=[CartItemInput(pos.burger.id, 1)]
    )
    pos.orders.checkout(pos.admin, dine_in.id, [PaymentInput("credit", 50000)], customer_id=ali.id)

    charts = pos.orders.dashboard_charts()
    assert [point["total_paisa"] for point in charts["trend"][:-1]] == [0] * 6
    today_point = charts["trend"][-1]
    assert today_point["total_paisa"] == 165000
    assert today_point["order_count"] == 3
    payments = {item["method"]: item["amount_paisa"] for item in charts["payment_mix"]}
    assert payments == {"cash": 100000, "card": 15000, "bank": 0, "credit": 50000}
    types = {item["order_type"]: (item["count"], item["total_paisa"]) for item in charts["order_type_mix"]}
    assert types == {
        "takeaway": (1, 100000),
        "delivery": (1, 15000),
        "dine_in": (1, 50000),
    }
    top = {item["name"]: (item["quantity"], item["total_paisa"]) for item in charts["top_products"]}
    assert top == {"Zinger Burger": (3, 150000), "Cola 500ml": (1, 10000)}


# ------------------------------------------------------------- made to order
def test_made_to_order_product_skips_stock_checks_deduction_and_restore(pos: Pos) -> None:
    fresh = pos.catalog.create_product(
        pos.admin,
        sku="MTO-001",
        name="Fresh Pizza",
        price_paisa=120000,
        category_id=pos.burger.category_id,
        stock_quantity=9,
        made_to_order=True,
    )
    assert fresh.stock_quantity == 0
    assert fresh.in_stock is True

    order = pos.save_takeaway(CartItemInput(fresh.id, 3))
    assert order.total_paisa == 360000
    assert order.items[0].quantity == 3
    # Stock alert count ignores the made-to-order product (the tracked pizza is still out).
    stats = pos.orders.dashboard_stats()
    assert stats["out_of_stock"] == 1

    paid = pos.orders.checkout(pos.admin, order.id, [PaymentInput("cash", 360000)])
    assert paid.status == "completed"
    assert pos.stock(fresh.id) == 0
    assert pos.rows("SELECT * FROM inventory_movements WHERE product_id = ?", (fresh.id,)) == []

    voided = pos.orders.void_sale(pos.admin, paid.id, "Kitchen closed")
    assert voided.status == "cancelled"
    assert pos.stock(fresh.id) == 0
    assert pos.rows("SELECT * FROM inventory_movements WHERE product_id = ?", (fresh.id,)) == []


# --------------------------------------------------------- checkout customer
def test_checkout_can_assign_customer_for_udhaar_sale(pos: Pos) -> None:
    ali = pos.customers.create_customer(
        pos.admin, name="Ali Khan", phone="0300-1234567", address="House 12"
    )
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    assert order.customer_id is None

    paid = pos.orders.checkout(
        pos.admin,
        order.id,
        [PaymentInput("credit", order.total_paisa)],
        customer_id=ali.id,
    )
    assert paid.status == "completed"
    assert paid.customer_id == ali.id
    assert paid.customer_name == "Ali Khan"
    assert paid.customer_phone == "0300-1234567"
    assert paid.due_paisa == 50000
    assert paid.payment_summary == "Credit (Udhaar) 500.00"
    assert pos.customer_balance(ali.id) == 50000
    ledger = pos.rows("SELECT * FROM customer_ledger WHERE customer_id = ?", (ali.id,))
    assert len(ledger) == 1
    assert ledger[0]["entry_type"] == "credit_sale"
    assert ledger[0]["amount_paisa"] == 50000


def test_checkout_customer_override_rejects_invalid_or_inactive_customer(pos: Pos) -> None:
    order = pos.save_takeaway(CartItemInput(pos.burger.id, 1))
    with pytest.raises(ForgeError, match="Walk-in Customer cannot have credit"):
        pos.orders.checkout(
            pos.admin,
            order.id,
            [PaymentInput("credit", order.total_paisa)],
            customer_id=1,
        )
    with pytest.raises(ForgeError, match="Select a registered customer"):
        pos.orders.checkout(
            pos.admin,
            order.id,
            [PaymentInput("credit", order.total_paisa)],
            customer_id=999,
        )

    inactive = pos.customers.create_customer(
        pos.admin, name="Old Customer", phone="0300-0000000"
    )
    with closing(pos.db.connect()) as conn:
        with conn:
            conn.execute("UPDATE customers SET is_active = 0 WHERE id = ?", (inactive.id,))
    with pytest.raises(ForgeError, match="inactive"):
        pos.orders.checkout(
            pos.admin,
            order.id,
            [PaymentInput("credit", order.total_paisa)],
            customer_id=inactive.id,
        )
    # Failed overrides leave the order open and untouched.
    still_open = pos.orders.get_order(order.id)
    assert still_open.status == "open"
    assert still_open.customer_id is None
