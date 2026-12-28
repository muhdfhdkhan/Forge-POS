"""Tests for customer udhaar ledgers and employee advances."""

from __future__ import annotations

from contextlib import closing
from types import SimpleNamespace

import pytest

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.modules.auth import AuthService
from forgepos.modules.customers import CustomerService
from forgepos.modules.orders import CartItemInput, OrderService, PaymentInput
from forgepos.modules.products import ProductService
from forgepos.modules.register import RegisterService
from forgepos.modules.settings import SettingsService
from forgepos.modules.udhaar import UdhaarService
from forgepos.modules.users import UserService

OPENING_CASH = 500000  # Rs. 5,000.00


class Shop:
    def __init__(self, db: Database, audit: AuditRepository, auth: AuthService, admin) -> None:
        self.db = db
        self.audit = audit
        self.admin = admin
        self.settings = SettingsService(db, audit)
        self.customers = CustomerService(db, audit)
        self.catalog = ProductService(db, audit)
        self.register = RegisterService(db, audit, self.settings)
        self.orders = OrderService(db, audit, self.settings)
        self.udhaar = UdhaarService(db, audit)
        self.users = UserService(db, auth, audit)
        self.staff = self.users.create_user(
            admin,
            full_name="Sara Cashier",
            username="sara",
            password="Sara@1234",
            role_code="cashier",
        )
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
            stock_quantity=20,
        )
        self.customer = self.customers.create_customer(
            admin, name="Ali Raza", phone="0300-1112222"
        )
        self.shift = self.register.open_shift(admin, OPENING_CASH)

    def rows(self, sql: str, params: tuple = ()) -> list[dict]:
        with closing(self.db.connect()) as conn:
            return [dict(row) for row in conn.execute(sql, params)]

    def balance(self, customer_id: int | None = None) -> int:
        return self.customers.get_customer(customer_id or self.customer.id).balance_paisa

    def advance(self, user_id: int | None = None) -> int:
        row = self.rows("SELECT advance_balance_paisa FROM users WHERE id = ?", (user_id or self.staff.id,))
        return int(row[0]["advance_balance_paisa"])

    def credit_sale(self, customer_id: int | None = None, quantity: int = 2):
        cid = customer_id or self.customer.id
        order = self.orders.save_order(
            self.admin,
            order_type="takeaway",
            items=[CartItemInput(self.burger.id, quantity)],
            customer_id=cid,
        )
        return self.orders.checkout(self.admin, order.id, [PaymentInput("credit", order.total_paisa)])

    def split_sale(self, cash_paisa: int, credit_paisa: int):
        order = self.orders.save_order(
            self.admin,
            order_type="takeaway",
            items=[CartItemInput(self.burger.id, 2)],
            customer_id=self.customer.id,
        )
        return self.orders.checkout(
            self.admin,
            order.id,
            [
                PaymentInput("cash", cash_paisa),
                PaymentInput("credit", credit_paisa),
            ],
        )


@pytest.fixture()
def shop(
    db: Database, audit: AuditRepository, auth: AuthService, admin
) -> Shop:
    return Shop(db, audit, auth, admin)


def actor_with(*permissions: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=990, username="limited", role="cashier", permissions=frozenset(permissions)
    )


# -------------------------------------------------------------- customer credit
def test_credit_sale_posts_customer_ledger_debit_with_running_balance(
    shop: Shop, audit_actions
) -> None:
    sale = shop.credit_sale()  # 2 burgers = Rs. 1,000.00
    assert shop.balance() == 100000

    rows = shop.rows("SELECT * FROM customer_ledger ORDER BY id")
    assert len(rows) == 1
    entry = rows[0]
    assert entry["customer_id"] == shop.customer.id
    assert entry["entry_type"] == "credit_sale"
    assert entry["amount_paisa"] == 100000
    assert entry["balance_after_paisa"] == 100000
    assert entry["reference_type"] == "order" and entry["reference_id"] == sale.id
    assert sale.invoice_no in entry["note"] and sale.order_no in entry["note"]
    assert entry["created_by"] == shop.admin.id

    second = shop.credit_sale(quantity=1)  # + Rs. 500.00
    assert shop.balance() == 150000

    history = shop.udhaar.get_customer_ledger(shop.admin, shop.customer.id)
    assert [e.entry_type for e in history] == ["credit_sale", "credit_sale"]
    assert [e.amount_paisa for e in history] == [100000, 50000]
    assert [e.balance_after_paisa for e in history] == [100000, 150000]
    assert [e.debit_paisa for e in history] == [100000, 50000]
    assert [e.credit_paisa for e in history] == [0, 0]
    assert history[0].entry_type_label == "Credit sale"
    assert history[1].reference_id == second.id
    assert history[0].created_by_name == "admin"
    assert "sale.completed" in audit_actions()


def test_cash_and_credit_split_sale_records_only_the_credit_part_in_udhaar(shop: Shop) -> None:
    sale = shop.split_sale(cash_paisa=40000, credit_paisa=60000)
    assert sale.total_paisa == 100000
    assert sale.paid_paisa == 40000 and sale.due_paisa == 60000
    assert shop.balance() == 60000

    entry = shop.udhaar.get_customer_ledger(shop.admin, shop.customer.id)[0]
    assert entry.amount_paisa == 60000 and entry.balance_after_paisa == 60000
    cash = shop.rows("SELECT * FROM cash_movements ORDER BY id")
    assert len(cash) == 1 and cash[0]["amount_paisa"] == 40000
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH + 40000


def test_customer_accounts_listing_shows_balances_and_filters(shop: Shop) -> None:
    no_balance = shop.customers.create_customer(shop.admin, name="Bilal No Credit")
    shop.customers.create_customer(shop.admin, name="Sana Hidden")
    shop.credit_sale()  # Ali Raza owes Rs. 1,000.00

    accounts = shop.udhaar.list_customer_accounts(shop.admin)
    assert [a.name for a in accounts] == ["Ali Raza", "Bilal No Credit", "Sana Hidden"]
    assert accounts[0].balance_paisa == 100000 and accounts[0].has_balance is True
    assert accounts[1].balance_paisa == 0 and accounts[1].has_balance is False
    # Walk-in Customer is never part of udhaar.
    assert all(a.name != "Walk-in Customer" for a in accounts)

    with_balance = shop.udhaar.list_customer_accounts(shop.admin, only_with_balance=True)
    assert [a.id for a in with_balance] == [shop.customer.id]
    assert [a.id for a in shop.udhaar.list_customer_accounts(shop.admin, search="bilal")] == [
        no_balance.id
    ]
    assert [a.id for a in shop.udhaar.list_customer_accounts(shop.admin, search="1112222")] == [
        shop.customer.id
    ]

    shop.customers.update_customer(shop.admin, no_balance.id, name="Bilal No Credit")
    # Deactivation through the customer service hides the account unless asked for.
    with closing(shop.db.connect()) as conn:
        with conn:
            conn.execute("UPDATE customers SET is_active = 0 WHERE id = ?", (no_balance.id,))
    assert [a.name for a in shop.udhaar.list_customer_accounts(shop.admin)] == [
        "Ali Raza",
        "Sana Hidden",
    ]
    assert no_balance.name in [
        a.name
        for a in shop.udhaar.list_customer_accounts(shop.admin, include_inactive=True)
    ]
    assert shop.udhaar.get_customer_account(shop.admin, shop.customer.id).balance_paisa == 100000
    with pytest.raises(ForgeError, match="Customer not found"):
        shop.udhaar.get_customer_account(shop.admin, 99999)
    with pytest.raises(ForgeError, match="Customer not found"):
        shop.udhaar.get_customer_ledger(shop.admin, 99999)


# ----------------------------------------------------------- customer payments
def test_cash_udhaar_payment_reduces_balance_and_adds_to_drawer(
    shop: Shop, audit_actions
) -> None:
    shop.credit_sale()  # Rs. 1,000.00
    entry = shop.udhaar.receive_customer_payment(
        shop.admin,
        shop.customer.id,
        40000,
        method="cash",
        reference="RCPT-1",
        note="Paid at counter",
    )
    assert entry.entry_type == "payment"
    assert entry.entry_type_label == "Payment received"
    assert entry.amount_paisa == -40000
    assert entry.balance_after_paisa == 60000
    assert entry.credit_paisa == 40000 and entry.debit_paisa == 0
    assert "Cash payment" in entry.note and "RCPT-1" in entry.note and "Paid at counter" in entry.note
    assert entry.reference_type == "customer_payment"
    assert shop.balance() == 60000

    cash = shop.rows("SELECT * FROM cash_movements ORDER BY id")
    assert len(cash) == 1  # only the collection: a credit sale itself adds no cash
    payment_move = cash[0]
    assert payment_move["shift_id"] == shop.shift.id
    assert payment_move["movement_type"] == "deposit"
    assert payment_move["amount_paisa"] == 40000
    assert payment_move["reference_type"] == "customer_payment"
    assert payment_move["reference_id"] == entry.id
    assert shop.customer.name in payment_move["note"] and "RCPT-1" in payment_move["note"]
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH + 40000
    assert audit_actions()[-1] == "udhaar.customer_payment"

    # A second payment clears the balance.
    cleared = shop.udhaar.receive_customer_payment(shop.admin, shop.customer.id, 60000)
    assert cleared.balance_after_paisa == 0 and shop.balance() == 0
    assert cleared.note == "Cash payment"
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH + 100000

    history = shop.udhaar.get_customer_ledger(shop.admin, shop.customer.id)
    assert [e.entry_type for e in history] == ["credit_sale", "payment", "payment"]
    assert [e.balance_after_paisa for e in history] == [100000, 60000, 0]


def test_non_cash_udhaar_payment_does_not_touch_the_drawer_or_need_an_open_shift(
    shop: Shop,
) -> None:
    shop.credit_sale()
    # Close the shift first: card/bank collections do not need a drawer.
    shop.register.close_shift(
        shop.admin, shop.register.expected_cash(shop.shift.id)
    )
    card = shop.udhaar.receive_customer_payment(
        shop.admin, shop.customer.id, 25000, method="card", reference="POS-881"
    )
    assert card.amount_paisa == -25000 and card.balance_after_paisa == 75000
    assert "Card payment" in card.note and "POS-881" in card.note
    bank = shop.udhaar.receive_customer_payment(
        shop.admin, shop.customer.id, 75000, method="bank", reference="IBFT-42"
    )
    assert bank.balance_after_paisa == 0 and "Bank Transfer payment" in bank.note
    # No cash movements for card/bank collections (the original sale was on credit).
    assert shop.rows("SELECT * FROM cash_movements") == []

    # Cash collection still requires the shift to be open.
    shop.register.open_shift(shop.admin, OPENING_CASH)
    shop.credit_sale(quantity=1)
    active_shift = shop.register.get_open_shift()
    assert active_shift is not None
    shop.register.close_shift(shop.admin, shop.register.expected_cash(active_shift.id))
    with pytest.raises(ForgeError, match="Open a register shift before receiving a cash payment"):
        shop.udhaar.receive_customer_payment(shop.admin, shop.customer.id, 10000)
    # The failed attempt changed nothing.
    assert shop.balance() == 50000
    assert len(shop.udhaar.get_customer_ledger(shop.admin, shop.customer.id)) == 4


def test_customer_payment_validation_and_permissions(shop: Shop) -> None:
    with pytest.raises(PermissionDenied):
        shop.udhaar.receive_customer_payment(actor_with("pos.use"), shop.customer.id, 1000)
    with pytest.raises(PermissionDenied):
        shop.udhaar.adjust_customer_balance(actor_with("sales.view"), shop.customer.id, 100, "x")
    with pytest.raises(PermissionDenied):
        shop.udhaar.list_customer_accounts(actor_with("sales.view"))
    with pytest.raises(PermissionDenied):
        shop.udhaar.list_employee_accounts(actor_with("sales.view"))
    with pytest.raises(ForgeError, match="Walk-in Customer does not have an udhaar account"):
        shop.udhaar.receive_customer_payment(shop.admin, 1, 1000)
    with pytest.raises(ForgeError, match="no outstanding udhaar balance"):
        shop.udhaar.receive_customer_payment(shop.admin, shop.customer.id, 1000)
    with pytest.raises(ForgeError, match="greater than zero"):
        shop.udhaar.receive_customer_payment(shop.admin, shop.customer.id, 0)
    with pytest.raises(ForgeError, match="greater than zero"):
        shop.udhaar.receive_customer_payment(shop.admin, shop.customer.id, True)
    with pytest.raises(ForgeError, match="greater than zero"):
        shop.udhaar.receive_customer_payment(shop.admin, shop.customer.id, "abc")
    with pytest.raises(ForgeError, match="Customer not found"):
        shop.udhaar.receive_customer_payment(shop.admin, 99999, 1000)

    shop.credit_sale()  # balance 100000
    with pytest.raises(ForgeError, match="cash, card or bank"):
        shop.udhaar.receive_customer_payment(shop.admin, shop.customer.id, 1000, method="cheque")
    with pytest.raises(ForgeError, match="outstanding udhaar balance of Rs. 1,000.00"):
        shop.udhaar.receive_customer_payment(shop.admin, shop.customer.id, 100001)
    with pytest.raises(ForgeError, match="Walk-in Customer does not have an udhaar account"):
        shop.udhaar.receive_customer_payment(shop.admin, 1, 1000)
    assert shop.balance() == 100000
    assert len(shop.rows("SELECT * FROM customer_ledger")) == 1

    # Inactive customers cannot receive payments.
    with closing(shop.db.connect()) as conn:
        with conn:
            conn.execute("UPDATE customers SET is_active = 0 WHERE id = ?", (shop.customer.id,))
    with pytest.raises(ForgeError, match="inactive"):
        shop.udhaar.receive_customer_payment(shop.admin, shop.customer.id, 1000)


def test_customer_adjustment_requires_reason_and_cannot_go_negative(shop: Shop) -> None:
    shop.credit_sale()  # 100000
    added = shop.udhaar.adjust_customer_balance(
        shop.admin, shop.customer.id, 5000, "Delivery charge added to old invoice"
    )
    assert added.entry_type == "adjustment"
    assert added.entry_type_label == "Adjustment"
    assert added.amount_paisa == 5000 and added.balance_after_paisa == 105000
    assert added.note == "Delivery charge added to old invoice"
    assert added.reference_type == "adjustment"
    assert shop.balance() == 105000

    write_off = shop.udhaar.adjust_customer_balance(
        shop.admin, shop.customer.id, -5000, "Owner approved discount"
    )
    assert write_off.amount_paisa == -5000 and write_off.balance_after_paisa == 100000
    assert write_off.credit_paisa == 5000
    assert shop.balance() == 100000
    # Adjustments never move cash.
    assert len(shop.rows("SELECT * FROM cash_movements")) == 0
    actions = [row["action"] for row in shop.rows("SELECT action FROM audit_logs ORDER BY id")]
    assert actions.count("udhaar.customer_adjustment") == 2

    with pytest.raises(ForgeError, match="Enter a reason"):
        shop.udhaar.adjust_customer_balance(shop.admin, shop.customer.id, 100, "  ")
    with pytest.raises(ForgeError, match="non-zero"):
        shop.udhaar.adjust_customer_balance(shop.admin, shop.customer.id, 0, "No change")
    with pytest.raises(ForgeError, match="cannot make the udhaar balance negative"):
        shop.udhaar.adjust_customer_balance(shop.admin, shop.customer.id, -100001, "Too much")
    with pytest.raises(ForgeError, match="Customer not found"):
        shop.udhaar.adjust_customer_balance(shop.admin, 99999, 100, "Missing")
    with pytest.raises(ForgeError, match="Walk-in Customer does not have an udhaar account"):
        shop.udhaar.adjust_customer_balance(shop.admin, 1, 100, "Nope")
    assert shop.balance() == 100000


# ------------------------------------------------------------ employee advances
def test_cash_employee_advance_and_repayment_update_ledger_and_drawer(
    shop: Shop, audit_actions
) -> None:
    accounts = shop.udhaar.list_employee_accounts(shop.admin)
    sara = next(a for a in accounts if a.id == shop.staff.id)
    assert sara.full_name == "Sara Cashier" and sara.advance_balance_paisa == 0
    assert sara.role_label == "Cashier"

    advance = shop.udhaar.record_employee_advance(
        shop.admin,
        shop.staff.id,
        200000,
        reason="Medical emergency",
        paid_from="cash",
        reference="ADV-1",
    )
    assert advance.entry_type == "advance"
    assert advance.entry_type_label == "Advance paid"
    assert advance.amount_paisa == 200000 and advance.balance_after_paisa == 200000
    assert "Medical emergency" in advance.note and "ADV-1" in advance.note
    assert shop.advance() == 200000
    assert audit_actions()[-1] == "udhaar.employee_advance"

    cash = shop.rows("SELECT * FROM cash_movements ORDER BY id")
    assert len(cash) == 1
    assert cash[0]["shift_id"] == shop.shift.id
    assert cash[0]["movement_type"] == "expense"
    assert cash[0]["amount_paisa"] == -200000
    assert cash[0]["reference_type"] == "employee_advance"
    assert cash[0]["reference_id"] == advance.id
    assert "Sara Cashier" in cash[0]["note"]
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH - 200000

    repayment = shop.udhaar.record_employee_repayment(
        shop.admin,
        shop.staff.id,
        50000,
        method="cash",
        reason="Salary deduction",
        reference="SAL-12",
    )
    assert repayment.entry_type == "repayment"
    assert repayment.entry_type_label == "Repayment received"
    assert repayment.amount_paisa == -50000 and repayment.balance_after_paisa == 150000
    assert repayment.credit_paisa == 50000 and repayment.debit_paisa == 0
    assert "Cash repayment" in repayment.note and "Salary deduction" in repayment.note
    assert shop.advance() == 150000
    assert audit_actions()[-1] == "udhaar.employee_repayment"

    cash = shop.rows("SELECT * FROM cash_movements ORDER BY id")
    assert len(cash) == 2
    assert cash[1]["movement_type"] == "deposit"
    assert cash[1]["amount_paisa"] == 50000
    assert cash[1]["reference_type"] == "employee_repayment"
    assert cash[1]["reference_id"] == repayment.id
    assert shop.register.expected_cash(shop.shift.id) == OPENING_CASH - 150000

    history = shop.udhaar.get_employee_ledger(shop.admin, shop.staff.id)
    assert [e.entry_type for e in history] == ["advance", "repayment"]
    assert [e.amount_paisa for e in history] == [200000, -50000]
    assert [e.balance_after_paisa for e in history] == [200000, 150000]
    assert history[0].created_by_name == "admin"
    # Customer sales/udhaar are untouched by employee advances.
    assert shop.rows("SELECT * FROM customer_ledger") == []


def test_employee_repayment_clears_balance_and_rejects_overpayment(shop: Shop) -> None:
    with pytest.raises(ForgeError, match="no outstanding advance"):
        shop.udhaar.record_employee_repayment(shop.admin, shop.staff.id, 1000)
    shop.udhaar.record_employee_advance(
        shop.admin, shop.staff.id, 100000, reason="Advance"
    )
    with pytest.raises(ForgeError, match="outstanding advance of Rs. 1,000.00"):
        shop.udhaar.record_employee_repayment(shop.admin, shop.staff.id, 100001)
    assert shop.advance() == 100000

    final = shop.udhaar.record_employee_repayment(shop.admin, shop.staff.id, 100000)
    assert final.balance_after_paisa == 0 and shop.advance() == 0
    assert final.note == "Cash repayment"
    with pytest.raises(ForgeError, match="no outstanding advance"):
        shop.udhaar.record_employee_repayment(shop.admin, shop.staff.id, 1)


def test_non_cash_employee_advance_and_repayment_skip_the_cash_drawer(shop: Shop) -> None:
    shop.register.close_shift(shop.admin, shop.register.expected_cash(shop.shift.id))
    advance = shop.udhaar.record_employee_advance(
        shop.admin, shop.staff.id, 150000, reason="Training bond", paid_from="bank"
    )
    assert advance.balance_after_paisa == 150000
    card = shop.udhaar.record_employee_repayment(
        shop.admin, shop.staff.id, 50000, method="card", reason="Card payment"
    )
    assert "Card repayment" in card.note and card.balance_after_paisa == 100000
    bank = shop.udhaar.record_employee_repayment(
        shop.admin, shop.staff.id, 100000, method="bank"
    )
    assert bank.balance_after_paisa == 0 and shop.advance() == 0
    assert shop.rows("SELECT * FROM cash_movements") == []

    with pytest.raises(ForgeError, match="Open a register shift before paying a cash advance"):
        shop.udhaar.record_employee_advance(
            shop.admin, shop.staff.id, 10000, reason="Cash needed"
        )
    # An advance exists now, so the cash repayment check is separate.
    shop.udhaar.record_employee_advance(
        shop.admin, shop.staff.id, 10000, reason="Bank advance", paid_from="bank"
    )
    with pytest.raises(ForgeError, match="Open a register shift before receiving a cash repayment"):
        shop.udhaar.record_employee_repayment(shop.admin, shop.staff.id, 5000)
    assert shop.advance() == 10000


def test_employee_advance_validation_listing_and_adjustments(shop: Shop) -> None:
    with pytest.raises(PermissionDenied):
        shop.udhaar.record_employee_advance(
            actor_with("sales.view"), shop.staff.id, 1000, reason="x"
        )
    with pytest.raises(PermissionDenied):
        shop.udhaar.record_employee_repayment(actor_with("pos.use"), shop.staff.id, 1000)
    with pytest.raises(PermissionDenied):
        shop.udhaar.adjust_employee_advance(actor_with("settings.manage"), shop.staff.id, 100, "x")
    with pytest.raises(ForgeError, match="Staff account not found"):
        shop.udhaar.record_employee_advance(shop.admin, 99999, 1000, reason="x")
    with pytest.raises(ForgeError, match="greater than zero"):
        shop.udhaar.record_employee_advance(shop.admin, shop.staff.id, 0, reason="x")
    with pytest.raises(ForgeError, match="Enter a reason"):
        shop.udhaar.record_employee_advance(shop.admin, shop.staff.id, 1000, reason=" ")
    with pytest.raises(ForgeError, match="cash or bank"):
        shop.udhaar.record_employee_advance(
            shop.admin, shop.staff.id, 1000, reason="x", paid_from="card"
        )

    shop.udhaar.record_employee_advance(shop.admin, shop.staff.id, 100000, reason="Advance")
    # A second staff member with no advance must sort after the one with a balance.
    accounts = shop.udhaar.list_employee_accounts(shop.admin)
    assert accounts[0].id == shop.staff.id and accounts[0].advance_balance_paisa == 100000
    with_balance = shop.udhaar.list_employee_accounts(shop.admin, only_with_balance=True)
    assert [a.id for a in with_balance] == [shop.staff.id]
    assert [a.id for a in shop.udhaar.list_employee_accounts(shop.admin, search="sara")] == [
        shop.staff.id
    ]
    assert [a.id for a in shop.udhaar.list_employee_accounts(shop.admin, search="admin")] == [
        shop.admin.id
    ]

    add = shop.udhaar.adjust_employee_advance(
        shop.admin, shop.staff.id, 20000, "Advance correction"
    )
    assert add.entry_type == "adjustment" and add.amount_paisa == 20000
    assert add.balance_after_paisa == 120000 and shop.advance() == 120000
    reduce = shop.udhaar.adjust_employee_advance(
        shop.admin, shop.staff.id, -20000, "Payroll correction"
    )
    assert reduce.balance_after_paisa == 100000 and shop.advance() == 100000
    assert len(shop.rows("SELECT * FROM cash_movements")) == 1  # only the original advance

    with pytest.raises(ForgeError, match="Enter a reason"):
        shop.udhaar.adjust_employee_advance(shop.admin, shop.staff.id, 100, " ")
    with pytest.raises(ForgeError, match="non-zero"):
        shop.udhaar.adjust_employee_advance(shop.admin, shop.staff.id, 0, "No change")
    with pytest.raises(ForgeError, match="cannot make the employee advance balance negative"):
        shop.udhaar.adjust_employee_advance(shop.admin, shop.staff.id, -100001, "Too much")
    with pytest.raises(ForgeError, match="Staff account not found"):
        shop.udhaar.adjust_employee_advance(shop.admin, 99999, 100, "Missing")
    with pytest.raises(ForgeError, match="Payment method must be cash, card or bank"):
        shop.udhaar.record_employee_repayment(
            shop.admin, shop.staff.id, 1000, method="cheque"
        )
    with pytest.raises(ForgeError, match="greater than zero"):
        shop.udhaar.record_employee_repayment(shop.admin, shop.staff.id, 0)

    # Inactive staff cannot receive new advances, but their account remains listed on request.
    shop.users.update_user(
        shop.admin,
        shop.staff.id,
        full_name="Sara Cashier",
        role_code="cashier",
        is_active=False,
    )
    with pytest.raises(ForgeError, match="inactive"):
        shop.udhaar.record_employee_advance(shop.admin, shop.staff.id, 1000, reason="x")
    active_ids = [a.id for a in shop.udhaar.list_employee_accounts(shop.admin)]
    assert shop.staff.id not in active_ids
    all_ids = [
        a.id for a in shop.udhaar.list_employee_accounts(shop.admin, include_inactive=True)
    ]
    assert shop.staff.id in all_ids
    # They can still repay an existing advance.
    repaid = shop.udhaar.record_employee_repayment(shop.admin, shop.staff.id, 100000)
    assert repaid.balance_after_paisa == 0 and shop.advance() == 0
    with pytest.raises(ForgeError, match="Staff account not found"):
        shop.udhaar.get_employee_ledger(shop.admin, 99999)
    with pytest.raises(ForgeError, match="Staff account not found"):
        shop.udhaar.get_employee_account(shop.admin, 99999)


def test_ledger_views_work_from_customer_and_user_pages_and_cover_every_account(
    shop: Shop,
) -> None:
    shop.credit_sale()  # Ali Raza owes Rs. 1,000.00
    shop.udhaar.record_employee_advance(shop.admin, shop.staff.id, 100000, reason="Advance")

    # The Customers page holds customers.manage, not udhaar.manage.
    customer_viewer = actor_with("customers.manage")
    assert shop.udhaar.get_customer_account(customer_viewer, shop.customer.id).balance_paisa == 100000
    assert len(shop.udhaar.get_customer_ledger(customer_viewer, shop.customer.id)) == 1
    with pytest.raises(PermissionDenied):
        shop.udhaar.receive_customer_payment(customer_viewer, shop.customer.id, 1000)
    with pytest.raises(PermissionDenied):
        shop.udhaar.list_customer_accounts(customer_viewer)
    with pytest.raises(PermissionDenied):
        shop.udhaar.get_employee_ledger(customer_viewer, shop.staff.id)

    # The Users & Roles page holds users.manage, not udhaar.manage.
    staff_viewer = actor_with("users.manage")
    account = shop.udhaar.get_employee_account(staff_viewer, shop.staff.id)
    assert account.advance_balance_paisa == 100000 and account.full_name == "Sara Cashier"
    assert len(shop.udhaar.get_employee_ledger(staff_viewer, shop.staff.id)) == 1
    with pytest.raises(PermissionDenied):
        shop.udhaar.record_employee_advance(staff_viewer, shop.staff.id, 1000, reason="x")
    with pytest.raises(PermissionDenied):
        shop.udhaar.list_employee_accounts(staff_viewer)
    with pytest.raises(PermissionDenied):
        shop.udhaar.get_customer_ledger(staff_viewer, shop.customer.id)

    # Unrelated permissions still cannot read either ledger.
    sales_only = actor_with("sales.view")
    with pytest.raises(PermissionDenied):
        shop.udhaar.get_customer_ledger(sales_only, shop.customer.id)
    with pytest.raises(PermissionDenied):
        shop.udhaar.get_employee_account(sales_only, shop.staff.id)
    with pytest.raises(PermissionDenied):
        shop.udhaar.get_employee_ledger(sales_only, shop.staff.id)

    # Every customer and employee has a ledger; the built-in Walk-in Customer is simply empty.
    walk_in = shop.udhaar.get_customer_account(shop.admin, 1)
    assert walk_in.name == "Walk-in Customer" and walk_in.balance_paisa == 0
    assert shop.udhaar.get_customer_ledger(shop.admin, 1) == []
    admin_account = shop.udhaar.get_employee_account(shop.admin, shop.admin.id)
    assert admin_account.username == "admin"
    assert shop.udhaar.get_employee_ledger(shop.admin, shop.admin.id) == []
