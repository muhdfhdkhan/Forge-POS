"""Tests for sales, purchase, stock, udhaar, expense and register reports."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.modules.customers import CustomerService
from forgepos.modules.expenses import ExpenseService
from forgepos.modules.orders import CartItemInput, OrderService, PaymentInput
from forgepos.modules.products import ProductService
from forgepos.modules.purchases import PurchaseItemInput, PurchaseService
from forgepos.modules.register import RegisterService
from forgepos.modules.reports import REPORT_DEFINITIONS, ReportResult, ReportService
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
        self.purchases = PurchaseService(db, audit)
        self.expenses = ExpenseService(db, audit)
        self.udhaar = UdhaarService(db, audit)
        self.reports = ReportService(db, audit, self.settings, self.register)
        categories = {item.name: item for item in self.catalog.list_categories()}
        self.burgers_cat = categories["Burgers"]
        self.drinks_cat = categories["Drinks"]
        self.sides_cat = categories["Fries & Sides"]
        self.burger = self.catalog.create_product(
            admin,
            sku="BRG-001",
            name="Zinger Burger",
            price_paisa=50000,
            category_id=self.burgers_cat.id,
            stock_quantity=10,
        )
        self.cola = self.catalog.create_product(
            admin,
            sku="DRK-001",
            name="Cola 500ml",
            price_paisa=10000,
            category_id=self.drinks_cat.id,
            stock_quantity=15,
        )
        self.water = self.catalog.create_product(
            admin,
            sku="DRK-002",
            name="Mineral Water",
            price_paisa=5000,
            category_id=self.drinks_cat.id,
            stock_quantity=2,
        )
        self.fries = self.catalog.create_product(
            admin,
            sku="SID-001",
            name="French Fries",
            price_paisa=20000,
            category_id=self.sides_cat.id,
            stock_quantity=0,
        )
        self.ali = self.customers.create_customer(
            admin, name="Ali Raza", phone="0300-1112222"
        )
        self.sara = self.customers.create_customer(
            admin, name="Sara Khan", phone="0300-3334444"
        )
        self.shift = self.register.open_shift(admin, OPENING_CASH)
        self.supplier = self.purchases.create_supplier(
            admin, name="Metro Foods", contact_person="Bilal", phone="0300-1234567"
        )

    def rows(self, sql: str, params: tuple = ()) -> list[dict]:
        with closing(self.db.connect()) as conn:
            return [dict(row) for row in conn.execute(sql, params)]

    def execute(self, sql: str, params: tuple = ()) -> None:
        with closing(self.db.connect()) as conn:
            with conn:
                conn.execute(sql, params)

    def make_sale(
        self,
        items,
        *,
        payments=None,
        order_type: str = "takeaway",
        customer_id: int | None = None,
        discount_paisa: int = 0,
        delivery_charge_paisa: int = 0,
        customer_name: str = "",
        customer_phone: str = "",
        delivery_address: str = "",
        completed_at: str | None = None,
    ):
        order = self.orders.save_order(
            self.admin,
            order_type=order_type,
            items=items,
            customer_id=customer_id,
            discount_paisa=discount_paisa,
            delivery_charge_paisa=delivery_charge_paisa,
            customer_name=customer_name,
            customer_phone=customer_phone,
            delivery_address=delivery_address,
        )
        if payments is None:
            payments = [PaymentInput("cash", order.total_paisa)]
        sale = self.orders.checkout(self.admin, order.id, payments)
        if completed_at:
            self.execute(
                "UPDATE orders SET completed_at = ? WHERE id = ?",
                (completed_at, sale.id),
            )
        return sale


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


# ---------------------------------------------------------------- daily sales
def test_daily_sales_summary_and_filters(shop: Shop) -> None:
    shop.make_sale(
        [CartItemInput(shop.burger.id, 2), CartItemInput(shop.cola.id, 1)],
        completed_at="2026-01-10 12:00:00",
    )
    shop.make_sale(
        [CartItemInput(shop.burger.id, 1)],
        order_type="delivery",
        customer_id=shop.ali.id,
        customer_name="Ali Raza",
        customer_phone="0300-1112222",
        delivery_address="House 1, Street 2",
        payments=[PaymentInput("card", 20000), PaymentInput("credit", 30000)],
        completed_at="2026-01-11 13:00:00",
    )
    shop.make_sale(
        [CartItemInput(shop.cola.id, 1)],
        payments=[PaymentInput("bank", 10000)],
        completed_at="2026-01-11 18:00:00",
    )

    report = shop.reports.daily_sales(shop.admin)
    assert isinstance(report, ReportResult)
    assert report.key == "daily_sales"
    assert report.title == "Daily Sales Summary"
    assert report.filters == (("Period", "All time"),)
    assert len(report.rows) == 2
    day1, day2 = report.rows
    assert day1["day"] == "2026-01-10"
    assert (
        day1["orders"],
        day1["subtotal"],
        day1["total"],
        day1["cash"],
        day1["card"],
        day1["bank"],
        day1["credit"],
        day1["avg_sale"],
    ) == (1, 110000, 110000, 110000, 0, 0, 0, 110000)
    assert (
        day2["orders"],
        day2["total"],
        day2["cash"],
        day2["card"],
        day2["bank"],
        day2["credit"],
        day2["avg_sale"],
    ) == (2, 60000, 0, 20000, 10000, 30000, 30000)
    summary = dict(report.summary)
    assert summary["Orders"] == "3"
    assert summary["Net Sales"] == "Rs. 1,700.00"
    assert summary["Cash"] == "Rs. 1,100.00"
    assert summary["Card"] == "Rs. 200.00"
    assert summary["Bank"] == "Rs. 100.00"
    assert summary["Credit"] == "Rs. 300.00"
    assert summary["Average Sale"] == "Rs. 566.66"

    only_11 = shop.reports.daily_sales(
        shop.admin, date_from="2026-01-11", date_to="2026-01-11"
    )
    assert [row["day"] for row in only_11.rows] == ["2026-01-11"]
    assert only_11.filters == (("Period", "2026-01-11 to 2026-01-11"),)
    assert dict(only_11.summary)["Orders"] == "2"

    from_11 = shop.reports.daily_sales(shop.admin, date_from="2026-01-11")
    assert [row["day"] for row in from_11.rows] == ["2026-01-11"]
    assert from_11.filters == (("From", "2026-01-11"),)

    to_10 = shop.reports.daily_sales(shop.admin, date_to="2026-01-10")
    assert [row["day"] for row in to_10.rows] == ["2026-01-10"]
    assert to_10.filters == (("To", "2026-01-10"),)

    delivery = shop.reports.daily_sales(shop.admin, order_type="delivery")
    assert [row["day"] for row in delivery.rows] == ["2026-01-11"]
    assert delivery.rows[0]["orders"] == 1 and delivery.rows[0]["total"] == 50000
    assert ("Order type", "Delivery") in delivery.filters

    credit = shop.reports.daily_sales(shop.admin, payment_method="credit")
    assert [row["day"] for row in credit.rows] == ["2026-01-11"]
    assert credit.rows[0]["orders"] == 1
    assert credit.rows[0]["card"] == 20000 and credit.rows[0]["credit"] == 30000
    assert ("Payment method", "Credit (Udhaar)") in credit.filters

    by_user = shop.reports.daily_sales(shop.admin, user_id=shop.admin.id)
    assert len(by_user.rows) == 2
    assert ("Cashier", "Administrator") in by_user.filters

    by_customer = shop.reports.daily_sales(shop.admin, customer_id=shop.ali.id)
    assert [row["day"] for row in by_customer.rows] == ["2026-01-11"]
    assert by_customer.rows[0]["orders"] == 1
    assert ("Customer", "Ali Raza") in by_customer.filters

    text = report.to_text()
    assert "Daily Sales Summary" in text
    assert "Generated:" in text
    assert "Period: All time" in text
    assert "2026-01-10" in text and "Rs. 1,700.00" in text
    narrow = report.to_text(width=48)
    assert all(len(line) <= 48 for line in narrow.splitlines())
    assert "Net Sales: Rs. 1,700.00" in narrow


# --------------------------------------------------------------- breakdowns
def test_sales_breakdowns_and_gross_margin_estimate(shop: Shop) -> None:
    shop.make_sale(
        [CartItemInput(shop.burger.id, 2), CartItemInput(shop.cola.id, 1)],
        discount_paisa=10000,
        completed_at="2026-02-01 10:00:00",
    )
    shop.make_sale(
        [CartItemInput(shop.burger.id, 1)],
        order_type="delivery",
        delivery_charge_paisa=5000,
        customer_name="Walk-in Delivery",
        customer_phone="0300-5556666",
        delivery_address="House 5, Street 6",
        payments=[PaymentInput("card", 55000)],
        completed_at="2026-02-02 11:00:00",
    )
    shop.purchases.create_purchase(
        shop.admin,
        supplier_id=shop.supplier.id,
        paid_from="bank",
        items=[
            PurchaseItemInput(shop.burger.id, 10, 30000, "pcs"),
            PurchaseItemInput(shop.cola.id, 5, 5000, "pcs"),
        ],
    )

    by_type = shop.reports.sales_by_order_type(shop.admin)
    assert [row["order_type"] for row in by_type.rows] == ["Takeaway", "Delivery"]
    takeaway, delivery = by_type.rows
    assert (
        takeaway["orders"],
        takeaway["items"],
        takeaway["subtotal"],
        takeaway["discount"],
        takeaway["total"],
    ) == (1, 3, 110000, 10000, 100000)
    assert takeaway["share_pct"] == pytest.approx(100000 / 155000 * 100)
    assert (
        delivery["orders"],
        delivery["items"],
        delivery["subtotal"],
        delivery["delivery"],
        delivery["total"],
    ) == (1, 1, 50000, 5000, 55000)
    assert delivery["share_pct"] == pytest.approx(55000 / 155000 * 100)
    assert dict(by_type.summary)["Net Sales"] == "Rs. 1,550.00"

    by_product = shop.reports.sales_by_product(shop.admin)
    assert [row["product"] for row in by_product.rows] == [
        "Zinger Burger",
        "Cola 500ml",
    ]
    burger_row, cola_row = by_product.rows
    assert (
        burger_row["sku"],
        burger_row["category"],
        burger_row["qty"],
        burger_row["gross"],
    ) == ("BRG-001", "Burgers", 3, 150000)
    assert burger_row["share_pct"] == pytest.approx(93.75)
    assert (burger_row["est_cost"], burger_row["est_margin"]) == (90000, 60000)
    assert burger_row["margin_pct"] == pytest.approx(40.0)
    assert (
        cola_row["qty"],
        cola_row["gross"],
        cola_row["est_cost"],
        cola_row["est_margin"],
    ) == (1, 10000, 5000, 5000)
    assert cola_row["margin_pct"] == pytest.approx(50.0)
    summary = dict(by_product.summary)
    assert summary["Quantity Sold"] == "4"
    assert summary["Gross Sales"] == "Rs. 1,600.00"
    assert summary["Estimated Cost"] == "Rs. 950.00"
    assert summary["Estimated Margin"] == "Rs. 650.00"
    assert summary["Estimated Margin %"] == "40.6%"
    assert any("latest purchase unit cost" in note for note in by_product.notes)

    drinks = shop.reports.sales_by_product(shop.admin, category_id=shop.drinks_cat.id)
    assert [row["product"] for row in drinks.rows] == ["Cola 500ml"]
    assert ("Category", "Drinks") in drinks.filters
    only_burger = shop.reports.sales_by_product(
        shop.admin, product_id=shop.burger.id
    )
    assert [row["product"] for row in only_burger.rows] == ["Zinger Burger"]
    assert ("Product", "Zinger Burger") in only_burger.filters

    by_category = shop.reports.sales_by_category(shop.admin)
    assert [row["category"] for row in by_category.rows] == ["Burgers", "Drinks"]
    assert by_category.rows[0]["qty"] == 3
    assert by_category.rows[0]["gross"] == 150000
    assert by_category.rows[0]["share_pct"] == pytest.approx(93.75)
    assert by_category.rows[1]["qty"] == 1 and by_category.rows[1]["gross"] == 10000

    by_cashier = shop.reports.sales_by_cashier(shop.admin)
    assert len(by_cashier.rows) == 1
    row = by_cashier.rows[0]
    assert (
        row["cashier"],
        row["username"],
        row["orders"],
        row["subtotal"],
        row["discount"],
        row["total"],
        row["avg_sale"],
    ) == ("Administrator", "admin", 2, 160000, 10000, 155000, 77500)

    methods = shop.reports.payment_methods(shop.admin)
    assert [row["method"] for row in methods.rows] == [
        "Cash",
        "Card",
        "Bank Transfer",
        "Credit (Udhaar)",
    ]
    assert [(row["payments"], row["amount"]) for row in methods.rows] == [
        (1, 100000),
        (1, 55000),
        (0, 0),
        (0, 0),
    ]
    assert methods.rows[0]["share_pct"] == pytest.approx(100000 / 155000 * 100)
    assert dict(methods.summary)["Total Collected"] == "Rs. 1,550.00"
    cash_only = shop.reports.payment_methods(shop.admin, payment_method="cash")
    assert [row["method"] for row in cash_only.rows] == ["Cash"]
    assert dict(cash_only.summary)["Total Collected"] == "Rs. 1,000.00"

    discounts = shop.reports.discounts(shop.admin)
    assert len(discounts.rows) == 1
    row = discounts.rows[0]
    assert row["invoice"] == "INV-00001"
    assert (row["subtotal"], row["discount"], row["total"]) == (110000, 10000, 100000)
    assert row["discount_pct"] == pytest.approx(10000 / 110000 * 100)
    assert dict(discounts.summary)["Total Discounts"] == "Rs. 100.00"


# ------------------------------------------------------------ voided sales
def test_voided_and_reopened_sales_report(shop: Shop) -> None:
    sale1 = shop.make_sale([CartItemInput(shop.burger.id, 2)])
    sale2 = shop.make_sale([CartItemInput(shop.cola.id, 1)])
    open_order = shop.orders.save_order(
        shop.admin,
        order_type="takeaway",
        items=[CartItemInput(shop.cola.id, 1)],
    )
    shop.orders.void_sale(shop.admin, sale1.id, "Wrong order entered")
    shop.orders.cancel_order(shop.admin, open_order.id, "Customer left")
    shop.orders.reopen_sale(shop.admin, sale2.id, "Add item")

    report = shop.reports.voided_sales(shop.admin)
    assert len(report.rows) == 2
    by_ref = {row["reference"]: row for row in report.rows}
    assert by_ref["INV-00001"]["status"] == "Voided sale"
    assert "Wrong order entered" in by_ref["INV-00001"]["reason"]
    assert by_ref["INV-00001"]["total"] == 100000
    assert by_ref["ORD-00003"]["status"] == "Cancelled order"
    assert by_ref["ORD-00003"]["reason"] == "Customer left"
    assert by_ref["ORD-00003"]["total"] == 10000
    summary = dict(report.summary)
    assert summary["Voided Sales"] == "1"
    assert summary["Cancelled Orders"] == "1"
    assert summary["Total Value"] == "Rs. 1,100.00"
    assert any("Reopened sales in period: 1" in note for note in report.notes)

    shop.execute(
        "UPDATE orders SET cancelled_at = ? WHERE id = ?",
        ("2026-03-01 10:00:00", sale1.id),
    )
    shop.execute(
        "UPDATE orders SET cancelled_at = ? WHERE id = ?",
        ("2026-03-02 10:00:00", open_order.id),
    )
    shop.execute(
        "UPDATE audit_logs SET created_at = ? WHERE action = 'sale.reopened'",
        ("2026-03-01 09:00:00",),
    )
    day2 = shop.reports.voided_sales(shop.admin, date_from="2026-03-02")
    assert [row["reference"] for row in day2.rows] == ["ORD-00003"]
    assert any("Reopened sales in period: 0" in note for note in day2.notes)
    day1 = shop.reports.voided_sales(shop.admin, date_to="2026-03-01")
    assert [row["reference"] for row in day1.rows] == ["INV-00001"]
    assert any("Reopened sales in period: 1" in note for note in day1.notes)


# ------------------------------------------------------- purchases/expenses
def test_purchase_supplier_and_expense_reports(shop: Shop) -> None:
    p1 = shop.purchases.create_purchase(
        shop.admin,
        supplier_id=shop.supplier.id,
        invoice_ref="MF-1",
        paid_from="cash",
        items=[PurchaseItemInput(shop.burger.id, 10, 30000, "pcs")],
    )
    p2 = shop.purchases.create_purchase(
        shop.admin,
        supplier_id=shop.supplier.id,
        invoice_ref="MF-2",
        paid_from="credit",
        items=[PurchaseItemInput(shop.cola.id, 5, 5000, "pcs")],
    )
    p3 = shop.purchases.create_purchase(
        shop.admin,
        supplier_id=shop.supplier.id,
        invoice_ref="MF-3",
        paid_from="bank",
        items=[PurchaseItemInput(shop.burger.id, 2, 31000, "pcs")],
    )
    shop.purchases.void_purchase(shop.admin, p3.id, "Damaged goods")

    report = shop.reports.purchases(shop.admin)
    assert [row["purchase_no"] for row in report.rows] == [
        p2.purchase_no,
        p1.purchase_no,
    ]
    assert report.rows[0]["supplier"] == "Metro Foods"
    assert report.rows[0]["paid_from"] == "Supplier Credit (Payable)"
    assert (
        report.rows[0]["total"],
        report.rows[0]["paid"],
        report.rows[0]["due"],
    ) == (25000, 0, 25000)
    assert report.rows[1]["paid_from"] == "Cash"
    assert (
        report.rows[1]["total"],
        report.rows[1]["paid"],
        report.rows[1]["due"],
    ) == (300000, 300000, 0)
    summary = dict(report.summary)
    assert summary["Posted Purchases"] == "2"
    assert summary["Total Purchases"] == "Rs. 3,250.00"
    assert summary["Paid"] == "Rs. 3,000.00"
    assert summary["Balance Due"] == "Rs. 250.00"

    with_void = shop.reports.purchases(shop.admin, include_void=True)
    assert len(with_void.rows) == 3
    assert with_void.rows[0]["purchase_no"] == p3.purchase_no
    assert with_void.rows[0]["status"] == "Void"
    assert dict(with_void.summary)["Posted Purchases"] == "2"
    assert any("Voided purchases are listed" in note for note in with_void.notes)

    filtered = shop.reports.purchases(shop.admin, supplier_id=shop.supplier.id)
    assert len(filtered.rows) == 2
    assert ("Supplier", "Metro Foods") in filtered.filters

    items = shop.reports.purchase_items(shop.admin)
    assert len(items.rows) == 2
    assert [
        (row["item"], row["qty"], row["unit"], row["unit_cost"], row["line_total"])
        for row in items.rows
    ] == [
        ("Cola 500ml", 5, "pcs", 5000, 25000),
        ("Zinger Burger", 10, "pcs", 30000, 300000),
    ]
    assert dict(items.summary)["Total Quantity"] == "15"
    assert dict(items.summary)["Total"] == "Rs. 3,250.00"
    assert any("Voided purchases are excluded" in note for note in items.notes)
    only_burger = shop.reports.purchase_items(
        shop.admin, product_id=shop.burger.id
    )
    assert len(only_burger.rows) == 1
    assert only_burger.rows[0]["item"] == "Zinger Burger"

    balances = shop.reports.supplier_balances(shop.admin)
    assert len(balances.rows) == 1
    row = balances.rows[0]
    assert (
        row["supplier"],
        row["contact"],
        row["phone"],
        row["purchases"],
        row["total"],
        row["paid"],
        row["balance"],
    ) == ("Metro Foods", "Bilal", "0300-1234567", 2, 325000, 300000, 25000)
    assert dict(balances.summary)["Balance Due"] == "Rs. 250.00"

    shop.purchases.record_expense(
        shop.admin,
        category="Rent",
        description="Shop rent",
        amount_paisa=50000,
        paid_from="bank",
        payee="Landlord",
    )
    shop.purchases.record_expense(
        shop.admin,
        category="Electricity",
        description="Electric bill",
        amount_paisa=15000,
        paid_from="cash",
        payee="WAPDA",
    )
    shop.purchases.record_expense(
        shop.admin,
        category="Transport",
        description="Delivery van fuel",
        amount_paisa=5000,
        paid_from="cash",
    )
    expenses = shop.reports.expenses(shop.admin)
    assert len(expenses.rows) == 3
    assert {row["category"] for row in expenses.rows} == {
        "Rent",
        "Electricity",
        "Transport",
    }
    summary = dict(expenses.summary)
    assert summary["Expenses"] == "3"
    assert summary["Total"] == "Rs. 700.00"
    assert summary["Cash"] == "Rs. 200.00"
    assert summary["Bank"] == "Rs. 500.00"
    rent = shop.reports.expenses(shop.admin, category="Rent")
    assert len(rent.rows) == 1 and rent.rows[0]["amount"] == 50000
    assert ("Category", "Rent") in rent.filters
    cash = shop.reports.expenses(shop.admin, paid_from="cash")
    assert len(cash.rows) == 2
    assert dict(cash.summary)["Total"] == "Rs. 200.00"
    assert ("Paid from", "Cash") in cash.filters


def test_expenses_report_excludes_voided_expenses(shop: Shop) -> None:
    kept = shop.purchases.record_expense(
        shop.admin, category="Rent", description="Shop rent", amount_paisa=50000, paid_from="bank"
    )
    voided = shop.purchases.record_expense(
        shop.admin, category="Rent", description="Duplicate rent", amount_paisa=40000, paid_from="bank"
    )
    shop.expenses.void_expense(shop.admin, voided.id, "Entered twice")
    report = shop.reports.expenses(shop.admin)
    assert [row["category"] for row in report.rows] == ["Rent"]
    assert dict(report.summary)["Expenses"] == "1"
    assert dict(report.summary)["Total"] == "Rs. 500.00"
    assert any("Voided expenses are excluded" in note for note in report.notes)
    assert kept.id != voided.id


# --------------------------------------------------------------- profit & loss
def test_profit_and_loss_report_includes_revenue_cogs_and_expenses(shop: Shop) -> None:
    shop.make_sale(
        [CartItemInput(shop.burger.id, 2), CartItemInput(shop.cola.id, 1)],
        discount_paisa=10000,
        completed_at="2026-02-01 10:00:00",
    )
    shop.make_sale(
        [CartItemInput(shop.burger.id, 1)],
        order_type="delivery",
        delivery_charge_paisa=5000,
        customer_name="Walk-in Delivery",
        customer_phone="0300-5556666",
        delivery_address="House 5, Street 6",
        payments=[PaymentInput("card", 55000)],
        completed_at="2026-02-02 11:00:00",
    )
    shop.purchases.create_purchase(
        shop.admin,
        supplier_id=shop.supplier.id,
        paid_from="bank",
        items=[
            PurchaseItemInput(shop.burger.id, 10, 30000, "pcs"),
            PurchaseItemInput(shop.cola.id, 5, 5000, "pcs"),
        ],
    )
    rent = shop.purchases.record_expense(
        shop.admin, category="Rent", description="Shop rent", amount_paisa=50000, paid_from="bank"
    )
    electricity = shop.purchases.record_expense(
        shop.admin, category="Electricity", description="Electric bill", amount_paisa=15000
    )
    transport = shop.purchases.record_expense(
        shop.admin, category="Transport", description="Delivery fuel", amount_paisa=5000
    )
    voided = shop.purchases.record_expense(
        shop.admin, category="Gas", description="Duplicate cylinder", amount_paisa=14000, paid_from="bank"
    )
    shop.expenses.void_expense(shop.admin, voided.id, "Duplicate entry")
    shop.execute(
        "UPDATE expenses SET created_at = '2026-02-10 12:00:00' WHERE id IN (?, ?, ?, ?)",
        (rent.id, electricity.id, transport.id, voided.id),
    )

    report = shop.reports.profit_loss(shop.admin)
    assert report.key == "profit_loss"
    assert report.title == "Profit & Loss"
    by_line = {row["line"]: row["amount"] for row in report.rows}
    assert by_line["Gross Sales"] == 160000
    assert by_line["Less: Discounts"] == -10000
    assert by_line["Delivery Charges"] == 5000
    assert by_line["Net Sales"] == 155000
    assert by_line["Cost of Goods Sold (estimated)"] == -95000
    assert by_line["Gross Profit"] == 60000
    assert by_line["Rent"] == -50000
    assert by_line["Electricity"] == -15000
    assert by_line["Transport"] == -5000
    assert "Gas" not in by_line
    assert by_line["Total Operating Expenses"] == -70000
    assert by_line["Net Profit / (Loss)"] == -10000
    summary = dict(report.summary)
    assert summary["Completed Sales"] == "2"
    assert summary["Gross Sales"] == "Rs. 1,600.00"
    assert summary["Net Sales"] == "Rs. 1,550.00"
    assert summary["Cost of Goods Sold (Estimated)"] == "Rs. 950.00"
    assert summary["Gross Profit"] == "Rs. 600.00"
    assert summary["Total Operating Expenses"] == "Rs. 700.00"
    assert summary["Net Profit / (Loss)"] == "-Rs. 100.00"
    assert summary["Net Profit Margin"] == "-6.5%"
    assert any("sales tax collected is excluded" in note for note in report.notes)
    assert any("voided expenses are excluded" in note.lower() for note in report.notes)
    assert "Profit & Loss" in report.to_text()
    assert len(report.display_rows()) == len(report.rows)

    ranged = shop.reports.profit_loss(shop.admin, date_from="2026-02-01", date_to="2026-02-28")
    assert dict(ranged.summary)["Net Profit / (Loss)"] == "-Rs. 100.00"
    empty = shop.reports.profit_loss(shop.admin, date_from="2026-03-01", date_to="2026-03-31")
    assert dict(empty.summary)["Net Profit / (Loss)"] == "Rs. 0.00"
    assert dict(empty.summary)["Net Profit Margin"] == "-"
    with pytest.raises(PermissionDenied):
        shop.reports.profit_loss(restricted(shop))


def test_profit_and_loss_notes_uncosted_units(shop: Shop) -> None:
    shop.make_sale([CartItemInput(shop.water.id, 1)])
    report = shop.reports.profit_loss(shop.admin)
    assert dict(report.summary)["Cost of Goods Sold (Estimated)"] == "Rs. 0.00"
    assert any("no purchase cost on record" in note for note in report.notes)


# ------------------------------------------------------------- stock reports
def test_stock_on_hand_low_stock_and_movements(shop: Shop) -> None:
    shop.purchases.create_purchase(
        shop.admin,
        supplier_id=shop.supplier.id,
        paid_from="bank",
        items=[PurchaseItemInput(shop.burger.id, 5, 30000, "pcs")],
    )
    shop.make_sale([CartItemInput(shop.burger.id, 2)])
    shop.catalog.update_product(
        shop.admin,
        shop.water.id,
        sku="DRK-002",
        name="Mineral Water",
        price_paisa=5000,
        category_id=shop.drinks_cat.id,
        stock_quantity=1,
    )

    report = shop.reports.stock_on_hand(shop.admin)
    assert [row["product"] for row in report.rows] == [
        "Cola 500ml",
        "French Fries",
        "Mineral Water",
        "Zinger Burger",
    ]
    by_name = {row["product"]: row for row in report.rows}
    assert (
        by_name["Zinger Burger"]["stock_qty"],
        by_name["Zinger Burger"]["price"],
        by_name["Zinger Burger"]["stock_value"],
        by_name["Zinger Burger"]["status"],
    ) == (13, 50000, 650000, "In stock")
    assert by_name["Cola 500ml"]["status"] == "In stock"
    assert by_name["Mineral Water"]["status"] == "Low stock"
    assert by_name["Mineral Water"]["stock_value"] == 5000
    assert by_name["French Fries"]["status"] == "Out of stock"
    assert by_name["French Fries"]["stock_value"] == 0
    summary = dict(report.summary)
    assert summary["Products"] == "4"
    assert summary["Total Units"] == "29"
    assert summary["Stock Value"] == "Rs. 8,050.00"
    drinks = shop.reports.stock_on_hand(shop.admin, category_id=shop.drinks_cat.id)
    assert [row["product"] for row in drinks.rows] == ["Cola 500ml", "Mineral Water"]
    assert ("Category", "Drinks") in drinks.filters

    low = shop.reports.low_stock(shop.admin)
    assert [row["product"] for row in low.rows] == ["French Fries", "Mineral Water"]
    assert [row["status"] for row in low.rows] == ["Out of stock", "Low stock"]
    assert dict(low.summary)["Products"] == "2"
    assert dict(low.summary)["Out of Stock"] == "1"
    low_one = shop.reports.low_stock(shop.admin, threshold=0)
    assert [row["product"] for row in low_one.rows] == ["French Fries"]
    drinks_low = shop.reports.low_stock(shop.admin, category_id=shop.drinks_cat.id)
    assert [row["product"] for row in drinks_low.rows] == ["Mineral Water"]

    movements = shop.reports.stock_movements(shop.admin)
    assert len(movements.rows) == 6
    summary = dict(movements.summary)
    assert summary["Movements"] == "6"
    assert summary["Units In"] == "32"
    assert summary["Units Out"] == "3"
    water_moves = shop.reports.stock_movements(shop.admin, product_id=shop.water.id)
    assert len(water_moves.rows) == 2
    assert [(row["change"], row["after"], row["reason"]) for row in water_moves.rows] == [
        (-1, 1, "Adjustment"),
        (2, 2, "Opening"),
    ]
    assert water_moves.rows[0]["reference"] == f"product #{shop.water.id}"
    assert water_moves.rows[0]["note"] == "Stock adjusted from 2 to 1"
    assert water_moves.rows[1]["note"] == "Opening stock"
    assert ("Product", "Mineral Water") in water_moves.filters

    shop.execute("UPDATE inventory_movements SET created_at = ?", ("2026-04-01 09:00:00",))
    assert shop.reports.stock_movements(shop.admin, date_from="2026-04-02").rows == ()
    assert len(shop.reports.stock_movements(shop.admin, date_to="2026-04-01").rows) == 6


# ------------------------------------------------------------ udhaar reports
def test_customer_and_employee_ledger_reports(shop: Shop) -> None:
    shop.make_sale(
        [CartItemInput(shop.burger.id, 2)],
        customer_id=shop.ali.id,
        payments=[PaymentInput("credit", 100000)],
    )
    shop.udhaar.receive_customer_payment(shop.admin, shop.ali.id, 40000)
    shop.udhaar.adjust_customer_balance(shop.admin, shop.ali.id, -10000, "Goodwill discount")
    ledger_rows = shop.rows("SELECT id FROM customer_ledger ORDER BY id")
    for row, timestamp in zip(
        ledger_rows,
        ["2026-05-01 10:00:00", "2026-05-02 11:00:00", "2026-05-03 12:00:00"],
    ):
        shop.execute(
            "UPDATE customer_ledger SET created_at = ? WHERE id = ?",
            (timestamp, row["id"]),
        )

    balances = shop.reports.customer_balances(shop.admin)
    assert len(balances.rows) == 1
    row = balances.rows[0]
    assert (row["customer"], row["phone"], row["balance"], row["last_entry"]) == (
        "Ali Raza",
        "0300-1112222",
        50000,
        "2026-05-03 12:00",
    )
    assert dict(balances.summary)["Total Receivable"] == "Rs. 500.00"
    all_customers = shop.reports.customer_balances(
        shop.admin, only_with_balance=False
    )
    assert [row["customer"] for row in all_customers.rows] == ["Ali Raza", "Sara Khan"]
    assert all_customers.rows[1]["balance"] == 0
    assert ("Include zero balances", "Yes") in all_customers.filters

    ledger = shop.reports.customer_ledger(shop.admin, customer_id=shop.ali.id)
    assert len(ledger.rows) == 3
    assert [
        (row["entry_type"], row["debit"], row["credit"], row["balance"])
        for row in ledger.rows
    ] == [
        ("Credit sale", 100000, 0, 100000),
        ("Payment received", 0, 40000, 60000),
        ("Adjustment", 0, 10000, 50000),
    ]
    summary = dict(ledger.summary)
    assert summary["Total Debit"] == "Rs. 1,000.00"
    assert summary["Total Credit"] == "Rs. 500.00"
    assert summary["Closing Balance"] == "Rs. 500.00"
    assert ("Customer", "Ali Raza") in ledger.filters
    recent = shop.reports.customer_ledger(
        shop.admin, customer_id=shop.ali.id, date_from="2026-05-02"
    )
    assert len(recent.rows) == 2
    assert dict(recent.summary)["Total Debit"] == "Rs. 0.00"
    assert dict(recent.summary)["Total Credit"] == "Rs. 500.00"
    assert dict(recent.summary)["Closing Balance"] == "Rs. 500.00"
    early = shop.reports.customer_ledger(
        shop.admin, customer_id=shop.ali.id, date_to="2026-05-01"
    )
    assert len(early.rows) == 1
    assert dict(early.summary)["Closing Balance"] == "Rs. 1,000.00"

    shop.udhaar.record_employee_advance(
        shop.admin, shop.admin.id, 20000, reason="Medical advance"
    )
    shop.udhaar.record_employee_repayment(
        shop.admin, shop.admin.id, 5000, reason="Cash repayment"
    )
    advances = shop.reports.employee_advances(shop.admin)
    assert len(advances.rows) == 1
    row = advances.rows[0]
    assert (row["employee"], row["username"], row["role"], row["balance"]) == (
        "Administrator",
        "admin",
        "Administrator",
        15000,
    )
    assert dict(advances.summary)["Total Advances"] == "Rs. 150.00"
    employee_ledger = shop.reports.employee_ledger(shop.admin, user_id=shop.admin.id)
    assert len(employee_ledger.rows) == 2
    assert [
        (row["entry_type"], row["advance"], row["repayment"], row["balance"])
        for row in employee_ledger.rows
    ] == [
        ("Advance paid", 20000, 0, 20000),
        ("Repayment received", 0, 5000, 15000),
    ]
    summary = dict(employee_ledger.summary)
    assert summary["Total Advances"] == "Rs. 200.00"
    assert summary["Total Repayments"] == "Rs. 50.00"
    assert summary["Closing Balance"] == "Rs. 150.00"
    assert ("Employee", "Administrator") in employee_ledger.filters


# ------------------------------------------------------------ shift report
def test_register_shift_and_variance_report(shop: Shop) -> None:
    shop.make_sale([CartItemInput(shop.burger.id, 2)])
    shop.purchases.record_expense(
        shop.admin,
        category="Gas",
        description="Cylinder",
        amount_paisa=15000,
        paid_from="cash",
    )
    shift1 = shop.register.get_open_shift()
    assert shift1 is not None
    shop.register.close_shift(shop.admin, 580000, "Short by 50")
    shift2 = shop.register.open_shift(shop.admin, 200000)
    shop.make_sale([CartItemInput(shop.burger.id, 1)])
    shop.execute(
        "UPDATE shifts SET opened_at = ? WHERE id = ?",
        ("2026-06-01 09:00:00", shift1.id),
    )
    shop.execute(
        "UPDATE shifts SET opened_at = ? WHERE id = ?",
        ("2026-06-02 09:00:00", shift2.id),
    )

    report = shop.reports.shifts(shop.admin)
    assert len(report.rows) == 2
    newest, oldest = report.rows
    assert newest["shift"] == f"#{shift2.id}"
    assert newest["status"] == "Open"
    assert (
        newest["opening_cash"],
        newest["expected_cash"],
        newest["counted_cash"],
        newest["difference"],
    ) == (200000, 250000, None, None)
    assert oldest["shift"] == f"#{shift1.id}"
    assert oldest["status"] == "Closed"
    assert (
        oldest["opening_cash"],
        oldest["expected_cash"],
        oldest["counted_cash"],
        oldest["difference"],
    ) == (500000, 585000, 580000, -5000)
    summary = dict(report.summary)
    assert summary["Shifts"] == "2"
    assert summary["Opening Cash"] == "Rs. 7,000.00"
    assert summary["Expected Cash"] == "Rs. 8,350.00"
    assert summary["Counted Cash"] == "Rs. 5,800.00"
    assert summary["Total Difference"] == "-Rs. 50.00"
    assert summary["Shifts with Variance"] == "1"
    day2 = shop.reports.shifts(shop.admin, date_from="2026-06-02")
    assert [row["shift"] for row in day2.rows] == [f"#{shift2.id}"]
    assert dict(day2.summary)["Shifts"] == "1"


# ------------------------------------------------------ permissions/validation
def test_report_permissions_and_validation(shop: Shop) -> None:
    limited = restricted(shop)
    with pytest.raises(PermissionDenied):
        shop.reports.daily_sales(limited)
    with pytest.raises(PermissionDenied):
        shop.reports.run(limited, "daily_sales")
    report = shop.reports.daily_sales(shop.admin)
    with pytest.raises(PermissionDenied):
        shop.reports.export_report(limited, report, "out.csv")
    viewer = restricted(shop, "reports.view")
    assert shop.reports.daily_sales(viewer).key == "daily_sales"

    with pytest.raises(ForgeError, match="Select a valid report"):
        shop.reports.run(shop.admin, "nope")
    with pytest.raises(ForgeError, match="From date must use the YYYY-MM-DD format"):
        shop.reports.daily_sales(shop.admin, date_from="01-01-2026")
    with pytest.raises(ForgeError, match="To date must use the YYYY-MM-DD format"):
        shop.reports.daily_sales(shop.admin, date_to="2026/01/01")
    with pytest.raises(ForgeError, match="From date cannot be after To date"):
        shop.reports.daily_sales(
            shop.admin, date_from="2026-01-02", date_to="2026-01-01"
        )
    with pytest.raises(ForgeError, match="Select a valid order type"):
        shop.reports.daily_sales(shop.admin, order_type="drive_thru")
    with pytest.raises(ForgeError, match="Select a valid payment method"):
        shop.reports.daily_sales(shop.admin, payment_method="crypto")
    with pytest.raises(ForgeError, match="Select a valid user"):
        shop.reports.daily_sales(shop.admin, user_id=99999)
    with pytest.raises(ForgeError, match="Select a valid customer"):
        shop.reports.daily_sales(shop.admin, customer_id=99999)
    with pytest.raises(ForgeError, match="Select a customer"):
        shop.reports.customer_ledger(shop.admin)
    with pytest.raises(ForgeError, match="Select a valid customer"):
        shop.reports.customer_ledger(shop.admin, customer_id=99999)
    with pytest.raises(ForgeError, match="Select a valid user"):
        shop.reports.employee_ledger(shop.admin)
    with pytest.raises(ForgeError, match="Select a valid supplier"):
        shop.reports.purchases(shop.admin, supplier_id=99999)
    with pytest.raises(ForgeError, match="Select a valid category"):
        shop.reports.stock_on_hand(shop.admin, category_id=99999)
    with pytest.raises(ForgeError, match="Select a valid product"):
        shop.reports.stock_movements(shop.admin, product_id=99999)
    with pytest.raises(ForgeError, match="Stock threshold must be a whole number"):
        shop.reports.low_stock(shop.admin, threshold=-1)
    with pytest.raises(ForgeError, match="Stock threshold must be a whole number"):
        shop.reports.low_stock(shop.admin, threshold="abc")
    with pytest.raises(ForgeError, match="Select a valid expense category"):
        shop.reports.expenses(shop.admin, category="Bribes")
    with pytest.raises(ForgeError, match="Paid from must be cash or bank"):
        shop.reports.expenses(shop.admin, paid_from="credit")
    with pytest.raises(ForgeError, match="Choose a file to export"):
        shop.reports.export_report(shop.admin, report, "")
    with pytest.raises(ForgeError, match="Choose a .csv, .pdf or .xlsx"):
        shop.reports.export_report(shop.admin, report, "report.txt")
    with pytest.raises(ForgeError, match="Generate a report before exporting"):
        shop.reports.export_report(shop.admin, "not a report", "out.csv")
    with pytest.raises(ForgeError, match="Choose a .csv, .pdf or .xlsx"):
        report.write("report.txt")


# ------------------------------------------------------------------- exports
def test_report_exports_csv_pdf_xlsx_and_audit(
    shop: Shop, tmp_path: Path, audit_actions
) -> None:
    shop.make_sale(
        [CartItemInput(shop.burger.id, 2), CartItemInput(shop.cola.id, 1)],
        completed_at="2026-07-01 12:00:00",
    )
    report = shop.reports.daily_sales(shop.admin)
    text = report.to_text()
    assert "Daily Sales Summary" in text
    assert "Generated:" in text
    assert "Period: All time" in text
    assert "2026-07-01" in text
    assert "Net Sales: Rs. 1,100.00" in text
    assert "Average Sale: Rs. 1,100.00" in text
    narrow = report.to_text(width=48)
    assert all(len(line) <= 48 for line in narrow.splitlines())
    assert "Net Sales: Rs. 1,100.00" in narrow

    csv_path = shop.reports.export_report(shop.admin, report, tmp_path / "sales.csv")
    assert csv_path.exists()
    csv_text = csv_path.read_text(encoding="utf-8-sig")
    assert "Date,Orders,Subtotal" in csv_text
    assert "2026-07-01,1,1100.00,0.00,0.00,0.00,1100.00" in csv_text
    assert 'Net Sales,"Rs. 1,100.00"' in csv_text

    pdf_path = shop.reports.export_report(shop.admin, report, tmp_path / "sales.pdf")
    assert pdf_path.exists() and pdf_path.stat().st_size > 500
    assert pdf_path.read_bytes().startswith(b"%PDF")

    xlsx_path = shop.reports.export_report(shop.admin, report, tmp_path / "sales.xlsx")
    assert xlsx_path.exists()
    workbook = load_workbook(xlsx_path)
    sheet = workbook.active
    assert sheet.title == "Daily Sales Summary"
    assert sheet["A1"].value == "Daily Sales Summary"
    header_row = None
    for row in sheet.iter_rows(min_row=1, max_row=10):
        for cell in row:
            if cell.value == "Date":
                header_row = cell.row
    assert header_row == 5
    assert [
        sheet.cell(row=header_row, column=index).value for index in range(1, 13)
    ] == [
        "Date",
        "Orders",
        "Subtotal",
        "Discount",
        "Tax",
        "Delivery",
        "Net Sales",
        "Cash",
        "Card",
        "Bank",
        "Credit",
        "Avg Sale",
    ]
    assert sheet.cell(row=header_row + 1, column=1).value == "2026-07-01"
    assert sheet.cell(row=header_row + 1, column=2).value == 1
    assert sheet.cell(row=header_row + 1, column=7).value == 1100.0
    assert sheet.cell(row=header_row + 1, column=7).number_format == "#,##0.00"

    audit_rows = shop.rows(
        "SELECT * FROM audit_logs WHERE action = 'report.exported' ORDER BY id"
    )
    assert len(audit_rows) == 3
    assert [row["detail"] for row in audit_rows] == [
        "format=csv, file=sales.csv",
        "format=pdf, file=sales.pdf",
        "format=xlsx, file=sales.xlsx",
    ]
    assert all(
        row["entity_type"] == "report" and row["entity_id"] == "daily_sales"
        for row in audit_rows
    )
    assert all(row["user_id"] == shop.admin.id for row in audit_rows)
    assert audit_actions()[-3:] == ["report.exported"] * 3


# ---------------------------------------------------------- definitions/run
def test_report_definitions_and_run_dispatch(shop: Shop) -> None:
    shop.make_sale(
        [CartItemInput(shop.burger.id, 1)],
        customer_id=shop.ali.id,
        payments=[PaymentInput("credit", 50000)],
    )
    shop.purchases.create_purchase(
        shop.admin,
        supplier_id=shop.supplier.id,
        paid_from="bank",
        items=[PurchaseItemInput(shop.burger.id, 2, 30000, "pcs")],
    )
    shop.purchases.record_expense(
        shop.admin,
        category="Other",
        description="Misc",
        amount_paisa=1000,
        paid_from="bank",
    )
    shop.udhaar.record_employee_advance(
        shop.admin, shop.admin.id, 5000, reason="Advance"
    )

    assert len(REPORT_DEFINITIONS) == 21
    for definition in REPORT_DEFINITIONS:
        kwargs: dict[str, object] = {}
        if definition.requires == "customer":
            kwargs["customer_id"] = shop.ali.id
        if definition.requires == "employee":
            kwargs["user_id"] = shop.admin.id
        result = shop.reports.run(shop.admin, definition.key, **kwargs)
        assert isinstance(result, ReportResult)
        assert result.key == definition.key
        assert result.title == definition.label
        assert result.generated_at
        assert result.symbol == "Rs."
        assert result.restaurant_name == "ForgePOS Restaurant"
        text = result.to_text()
        assert result.title in text
        assert "Generated:" in text
        if definition.key not in ("discounts", "voided_sales"):
            assert "No records found" not in text

    expense_report = shop.reports.run(
        shop.admin,
        "expenses",
        expense_category="Other",
        expense_paid_from="bank",
        ignored="x",
    )
    assert len(expense_report.rows) == 1
    assert ("Category", "Other") in expense_report.filters
    assert ("Paid from", "Bank") in expense_report.filters
    stock = shop.reports.run(shop.admin, "stock_on_hand", date_from="2026-01-01")
    assert stock.key == "stock_on_hand"
    assert stock.filters[0] == ("Period", "Current")
