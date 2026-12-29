"""Tests for receipt/kitchen templates, ESC/POS output and print job logging."""

from __future__ import annotations

import sys
from contextlib import closing
from types import SimpleNamespace

import pytest

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.modules.auth import AuthService
from forgepos.modules.customers import CustomerService
from forgepos.modules.orders import CartItemInput, OrderService, PaymentInput
from forgepos.modules.printing import (
    PrintService,
    build_escpos,
    build_logo_raster,
    columns_for,
    detect_printer_transport,
    format_kitchen_slip,
    format_purchase_voucher,
    format_receipt,
    list_windows_printers,
    windows_gdi_print,
    windows_raw_print,
)
from forgepos.modules.printing.service import _gdi_logo_pixels
from forgepos.modules.products import ProductService
from forgepos.modules.register import RegisterService
from forgepos.modules.settings import SettingsService

OPENING_CASH = 500000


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


class FakeGdiWriter:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.error: Exception | None = None

    def __call__(
        self,
        printer_name: str,
        text: str,
        title: str,
        copies: int,
        **options: object,
    ) -> None:
        if self.error is not None:
            raise self.error
        self.calls.append(
            {
                "printer": printer_name,
                "text": text,
                "title": title,
                "copies": copies,
                **options,
            }
        )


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
        self.writer = FakeWriter()
        self.gdi = FakeGdiWriter()
        self.printing = PrintService(
            db, audit, self.settings, writer=self.writer, gdi_writer=self.gdi
        )

        categories = {category.name: category for category in self.catalog.list_categories()}
        self.burger = self.catalog.create_product(
            admin,
            sku="BRG-001",
            name="Zinger Burger",
            price_paisa=50000,
            category_id=categories["Burgers"].id,
            stock_quantity=20,
        )
        self.cola = self.catalog.create_product(
            admin,
            sku="DRK-001",
            name="Cola 500ml",
            price_paisa=10000,
            category_id=categories["Drinks"].id,
            stock_quantity=20,
        )
        self.shift = self.register.open_shift(admin, OPENING_CASH)

    def sale(self, items: list[CartItemInput] | None = None, payment: PaymentInput | None = None):
        order = self.orders.save_order(
            self.admin, order_type="takeaway", items=items or [CartItemInput(self.burger.id, 2)]
        )
        # Default payment: exact cash for the order total.
        if payment is None:
            payment = PaymentInput("cash", order.total_paisa)
        return self.orders.checkout(self.admin, order.id, [payment])

    def rows(self, sql: str, params: tuple = ()) -> list[dict]:
        with closing(self.db.connect()) as conn:
            return [dict(row) for row in conn.execute(sql, params)]

    def kitchen(self) -> dict[str, str]:
        values = self.settings.get_all()
        values["kitchen_show_prices"] = "1"
        return values


@pytest.fixture()
def shop(db: Database, audit: AuditRepository, admin) -> Shop:
    return Shop(db, audit, admin)


def actor_with(shop: Shop, *permissions: str) -> SimpleNamespace:
    """A restricted test actor that still maps to a real user row (audit/FK safe)."""
    return SimpleNamespace(
        id=shop.admin.id,
        username="limited",
        role="cashier",
        permissions=frozenset(permissions),
    )


# ------------------------------------------------------------------- templates
def test_receipt_80mm_follows_thermal_invoice_design(shop: Shop) -> None:
    from datetime import datetime

    shop.settings.update(
        shop.admin,
        {
            "restaurant_name": "Forge Grill",
            "restaurant_address": "12 Mall Road, Lahore",
            "restaurant_phone": "0300-1234567, 042-35789000",
        },
    )
    sale = shop.sale(
        [CartItemInput(shop.burger.id, 2, notes="extra spicy"), CartItemInput(shop.cola.id, 1)],
        PaymentInput("cash", 110000, received_paisa=200000),
    )
    settings = shop.settings.get_all()
    text = format_receipt(
        sale, settings, "Rs.", printed_at=datetime(2026, 12, 29, 11, 5, 0)
    )

    assert columns_for(settings) == 48
    assert all(len(line) <= 48 for line in text.splitlines())
    for expected in (
        "Forge Grill",
        "12 Mall Road, Lahore",
        "0300-1234567, 042-35789000",
        "Token# 1",
        "Order ID ORD-00001",
        "Invoice#: INV-00001",
        "User: Administrator",
        "Order Type: Takeaway",
        "Order Detail",
        "Item",
        "Qty",
        "Rate",
        "Total",
        "Zinger Burger",
        "Cola 500ml",
        "- extra spicy",
        "Sub Total",
        "GRAND TOTAL",
        "1,100.00 Rs",
        "Payment Mode : Cash",
        "2,000.00 Rs",
        "Change Due",
        "900.00 Rs",
        "Paid By: Administrator",
        "Customer Detail",
        "Walk-In",
        "Order-Taker: Administrator",
        "Printed: 29/12/26 11:05 am",
        "For any Complaint & Suggestions",
        "Please Contact us @ 0300-1234567",
        "Software Developed by National Tech Forge",
        "Visit us on",
        "https://nationaltechforge.netlify.app/",
    ):
        assert expected in text, expected
    assert any(line.strip() == "Paid" for line in text.splitlines())
    assert any(
        line.startswith("Token# 1") and line.rstrip().endswith("Takeaway")
        for line in text.splitlines()
    )
    assert any(
        line.startswith("Order ID ORD-00001") and "Date: " in line
        for line in text.splitlines()
    )
    assert any(
        line.startswith("Invoice#: INV-00001") and "User: Administrator" in line
        for line in text.splitlines()
    )
    assert any(line.startswith("Paid At: [") and line.endswith("]") for line in text.splitlines())
    assert "Thank you for dining with us!" not in text

    # The item table keeps the numeric columns right aligned to 48 columns.
    lines = text.splitlines()
    header = next(
        line
        for line in lines
        if line.startswith("Item") and "Qty" in line and "Rate" in line and "Total" in line
    )
    assert len(header) == 48 and header.endswith("Total")
    burger = next(line for line in lines if line.startswith("Zinger Burger"))
    assert len(burger) == 48
    assert burger.endswith("1,000.00")
    assert " 2 " in burger and "500.00" in burger


def test_receipt_58mm_uses_32_columns_and_wraps_everything(shop: Shop) -> None:
    long_name = "The Very Long Restaurant Name That Wraps"
    shop.settings.update(
        shop.admin,
        {
            "restaurant_name": long_name,
            "restaurant_address": "Shop 5, Main Boulevard Extension, Gulberg, Lahore",
            "restaurant_phone": "0300-1234567",
            "receipt_width": "58",
        },
    )
    category = shop.catalog.list_categories()[0]
    long_product = shop.catalog.create_product(
        shop.admin,
        sku="LNG-001",
        name="Family Feast Bucket With Extra Spicy Wings",
        price_paisa=125050,
        category_id=category.id,
        stock_quantity=5,
    )
    sale = shop.sale([CartItemInput(long_product.id, 1)], PaymentInput("cash", 125050))
    settings = shop.settings.get_all()
    text = format_receipt(sale, settings, "Rs.")

    assert columns_for(settings) == 32
    assert all(len(line) <= 32 for line in text.splitlines()), [
        line for line in text.splitlines() if len(line) > 32
    ]
    flat = " ".join(line.strip() for line in text.splitlines() if line.strip())
    assert long_name in flat
    assert "Family" in text and "Feast" in text and "Wings" in text
    assert "1,250.50 Rs" in text
    assert "https://" in text and "nationaltechforge.netlify.app/" in text
    assert "***" not in text  # not a reprint


def test_credit_sale_receipt_is_unpaid_and_hides_payment_fields(shop: Shop) -> None:
    customer = shop.customers.create_customer(shop.admin, name="Ali Raza", phone="0300-1112222")
    order = shop.orders.save_order(
        shop.admin,
        order_type="takeaway",
        items=[CartItemInput(shop.burger.id, 1)],
        customer_id=customer.id,
    )
    sale = shop.orders.checkout(shop.admin, order.id, [PaymentInput("credit", order.total_paisa)])
    text = format_receipt(sale, shop.settings.get_all(), "Rs.")

    assert any(line.strip() == "Unpaid" for line in text.splitlines())
    assert any(line.strip() == "Ali Raza" for line in text.splitlines())
    assert "GRAND TOTAL" in text and "500.00 Rs" in text
    for hidden in ("Payment Mode", "Change Due", "Paid At", "Paid By"):
        assert hidden not in text, hidden
    assert "Credit (Udhaar)" not in text
    assert all(len(line) <= 48 for line in text.splitlines())


def test_receipt_formats_dates_and_keeps_original_times_on_reprint(shop: Shop) -> None:
    from dataclasses import replace
    from datetime import datetime

    sale = shop.sale([CartItemInput(shop.burger.id, 1)], PaymentInput("cash", 50000))
    sale = replace(
        sale,
        created_at="2026-01-05 09:07:08",
        completed_at="2026-01-05 09:08:09",
        payments=tuple(
            replace(payment, created_at="2026-01-05 09:08:09")
            for payment in sale.payments
        ),
    )
    settings = shop.settings.get_all()
    first = format_receipt(
        sale, settings, "Rs.", printed_at=datetime(2026, 1, 6, 13, 5, 9)
    )
    reprint = format_receipt(
        sale,
        settings,
        "Rs.",
        is_reprint=True,
        printed_at=datetime(2026, 1, 7, 18, 30, 0),
    )
    for text in (first, reprint):
        assert "Date: 05/01/26 09:07 am" in text
        assert "Paid At: [05-01-2026 09:08:09 am]" in text
    assert "Printed: 06/01/26 01:05 pm" in first
    assert "Printed: 07/01/26 06:30 pm" in reprint
    assert "06/01/26 01:05 pm" not in reprint


def test_kitchen_slip_hides_prices_unless_the_setting_is_enabled(shop: Shop) -> None:
    table = shop.orders.list_tables()[0]
    order = shop.orders.save_order(
        shop.admin,
        order_type="dine_in",
        table_id=table.id,
        items=[
            CartItemInput(shop.burger.id, 2, notes="no onions, extra sauce"),
            CartItemInput(shop.cola.id, 1),
        ],
        notes="Serve drinks first",
    )
    table_name = table.name
    sale = shop.orders.checkout(
        shop.admin,
        order.id,
        [PaymentInput("cash", order.total_paisa)],
    )
    settings = shop.settings.get_all()
    assert settings["kitchen_show_prices"] == "0"

    plain = format_kitchen_slip(sale, settings, "Rs.")
    assert all(len(line) <= 48 for line in plain.splitlines())
    assert "KITCHEN SLIP" in plain
    assert "Type:     Dine-in" in plain
    assert f"Table:    {table_name}" in plain
    assert "2 x Zinger Burger" in plain
    assert ">> no onions, extra sauce" in plain
    assert "1 x Cola 500ml" in plain
    assert "Order notes:" in plain and "Serve drinks first" in plain
    assert "Rs." not in plain
    assert "each" not in plain

    priced = format_kitchen_slip(sale, shop.kitchen(), "Rs.")
    assert all(len(line) <= 48 for line in priced.splitlines())
    assert "2 x Zinger Burger" in priced
    assert "Rs. 1,000.00" in priced
    assert "@ Rs. 500.00 each" in priced
    assert "Rs. 100.00" in priced
    assert ">> no onions, extra sauce" in priced


def test_kitchen_slip_wraps_on_58mm_paper(shop: Shop) -> None:
    order = shop.orders.save_order(
        shop.admin,
        order_type="delivery",
        items=[CartItemInput(shop.burger.id, 3, notes="pack separately with ketchup sachets")],
        customer_name="Sara",
        customer_phone="0300-9998888",
        delivery_address="House 12, Street 4, Model Town",
    )
    sale = shop.orders.checkout(shop.admin, order.id, [PaymentInput("cash", order.total_paisa)])
    settings = shop.settings.get_all()
    settings["receipt_width"] = "58"
    settings["kitchen_show_prices"] = "1"
    text = format_kitchen_slip(sale, settings, "Rs.")
    assert all(len(line) <= 32 for line in text.splitlines()), [
        line for line in text.splitlines() if len(line) > 32
    ]
    assert "Rs. 1,500.00" in text
    assert "ketchup" in text


def test_reprint_banner_is_printed_on_kitchen_slip_only(shop: Shop) -> None:
    sale = shop.sale()
    settings = shop.settings.get_all()
    assert "*** REPRINT ***" not in format_receipt(sale, settings, "Rs.")
    assert "*** REPRINT ***" not in format_kitchen_slip(sale, settings, "Rs.")
    assert "*** REPRINT ***" not in format_receipt(sale, settings, "Rs.", is_reprint=True)
    assert "*** REPRINT ***" in format_kitchen_slip(sale, settings, "Rs.", is_reprint=True)


def test_purchase_voucher_template_shows_items_totals_and_void_warning(shop: Shop) -> None:
    purchase = SimpleNamespace(
        purchase_no="PUR-00007",
        supplier_name="Metro Foods",
        invoice_ref="MF-2211",
        posted_at="2026-12-25 10:15:00",
        created_at="2026-12-25 10:15:00",
        paid_from="cash",
        status="posted",
        void_reason="",
        notes="Weekly restock",
        total_paisa=250000,
        paid_paisa=150000,
        items=[
            SimpleNamespace(
                description="Chicken Patty",
                quantity=10,
                unit="pcs",
                unit_cost_paisa=20000,
                line_total_paisa=200000,
            ),
            SimpleNamespace(
                description="Burger Buns",
                quantity=5,
                unit="pack",
                unit_cost_paisa=10000,
                line_total_paisa=50000,
            ),
        ],
    )
    settings = shop.settings.get_all()
    text = format_purchase_voucher(purchase, settings, "Rs.")
    assert all(len(line) <= 48 for line in text.splitlines())
    for expected in (
        "PURCHASE VOUCHER",
        "Purchase: PUR-00007",
        "Supplier: Metro Foods",
        "Invoice Ref: MF-2211",
        "Paid Via: Cash",
        "Status:   Posted",
        "10 pcs x Chicken Patty",
        "@ Rs. 200.00 each",
        "5 pack x Burger Buns",
        "Total",
        "Rs. 2,500.00",
        "Paid",
        "Rs. 1,500.00",
        "Balance Payable",
        "Rs. 1,000.00",
        "Weekly restock",
    ):
        assert expected in text, expected
    assert "Void reason" not in text

    purchase.status = "void"
    purchase.void_reason = "Wrong supplier invoice"
    voided = format_purchase_voucher(purchase, settings, "Rs.", is_reprint=True)
    assert "Status:   VOID" in voided
    assert "Void reason: Wrong supplier invoice" in voided
    assert "*** REPRINT ***" in voided


def test_receipt_wraps_long_restaurant_names_instead_of_truncating(shop: Shop) -> None:
    long_name = "The Grand Spice Garden Family Restaurant And Banquet Hall"
    shop.settings.update(
        shop.admin, {"restaurant_name": long_name, "receipt_width": "58"}
    )
    sale = shop.sale()
    text = format_receipt(sale, shop.settings.get_all(), "Rs.")

    assert all(len(line) <= 32 for line in text.splitlines())
    flat = " ".join(line.strip() for line in text.splitlines() if line.strip())
    assert long_name in flat
    assert "Order Type: Takeaway" in text
    assert all(line.strip() != "Takeaway" for line in text.splitlines())


def test_voucher_wraps_long_supplier_names_and_uses_dash_when_blank(shop: Shop) -> None:
    supplier = "Metro Foods Wholesale and Distribution Company Private Limited"
    purchase = SimpleNamespace(
        purchase_no="PUR-00009",
        supplier_name=supplier,
        invoice_ref="",
        posted_at="2026-12-25 10:15:00",
        created_at="2026-12-25 10:15:00",
        paid_from="cash",
        status="posted",
        void_reason="",
        notes="",
        total_paisa=0,
        paid_paisa=0,
        items=[],
    )
    settings = shop.settings.get_all()
    settings["receipt_width"] = "58"
    text = format_purchase_voucher(purchase, settings, "Rs.")

    assert all(len(line) <= 32 for line in text.splitlines())
    lines = text.splitlines()
    flat = " ".join(line.strip() for line in lines)
    assert supplier in flat
    start = next(index for index, line in enumerate(lines) if line.startswith("Supplier:"))
    assert lines[start + 1].startswith(" " * len("Supplier: "))  # 10-column value margin
    assert "Invoice Ref" not in text

    purchase.supplier_name = ""
    blank = format_purchase_voucher(purchase, settings, "Rs.")
    assert "Supplier: -" in blank


# ----------------------------------------------------------------- ESC/POS bytes
def test_build_escpos_initialises_encodes_and_optionally_cuts() -> None:
    data = build_escpos("Hello ₨\nTotal: Rs. 10.00", cut=True)
    assert data.startswith(b"\x1b\x40")
    assert data.endswith(b"\x1d\x56\x42\x00")
    assert b"Hello ?" in data  # characters outside CP437 are replaced, never crash
    assert b"Total: Rs. 10.00" in data
    assert build_escpos("No cut", cut=False).endswith(b"\n\n\n\n")


def test_build_escpos_styles_codepage_headings_totals_and_separators() -> None:
    text = "\n".join(
        [
            "=" * 20,
            "Forge Grill",
            "=" * 20,
            "Subtotal            Rs. 10.00",
            "TOTAL               Rs. 12.00",
            "Thank you",
        ]
    )
    data = build_escpos(text, cut=False)

    assert b"\x1b\x74\x00" in data  # PC437 code page
    assert b"\x1b\x32" in data  # default line spacing
    assert b"\x1b\x61\x00" in data  # left alignment
    assert b"\x1b\x45\x01Forge Grill\n\x1b\x45\x00" in data
    assert b"\x1b\x45\x01TOTAL               Rs. 12.00\n\x1b\x45\x00" in data
    assert b"\x1b\x45\x01Subtotal            Rs. 10.00\n\x1b\x45\x00" in data
    assert b"\x1b\x45\x01" + ("=" * 20).encode() not in data
    assert b"Thank you" in data and b"\x1b\x45\x01Thank you" not in data


def test_build_logo_raster_encodes_dark_pixels_as_printer_dots(tmp_path) -> None:
    from PIL import Image

    assert build_logo_raster(None) == b""
    assert build_logo_raster(str(tmp_path / "missing.png")) == b""

    bad = tmp_path / "bad.png"
    bad.write_text("not an image", encoding="utf-8")
    assert build_logo_raster(str(bad)) == b""

    # 16 x 4 white image with a black 8 x 2 rectangle in the middle.
    image = Image.new("RGB", (16, 4), (255, 255, 255))
    for x in range(4, 12):
        for y in range(1, 3):
            image.putpixel((x, y), (0, 0, 0))
    logo = tmp_path / "logo.png"
    image.save(logo)

    raster = build_logo_raster(str(logo))
    assert raster.startswith(b"\x1b\x61\x01" + b"\x1d\x76\x30\x00")
    assert raster.endswith(b"\x1b\x61\x00")
    header = raster[7:11]
    width_bytes = header[0] | (header[1] << 8)
    height = header[2] | (header[3] << 8)
    assert (width_bytes, height) == (2, 4)
    rows = raster[11 : 11 + width_bytes * height]
    # Row 0 and row 3 are blank; rows 1 and 2 have dark bits set in x=4..11.
    assert rows[0:2] == b"\x00\x00"
    assert rows[2:4] == bytes((0b00001111, 0b11110000))
    assert rows[4:6] == bytes((0b00001111, 0b11110000))
    assert rows[6:8] == b"\x00\x00"


def test_build_logo_raster_downscales_large_images_and_respects_limits(tmp_path) -> None:
    from PIL import Image

    wide = tmp_path / "wide.png"
    Image.new("RGB", (1200, 100), (0, 0, 0)).save(wide)
    raster = build_logo_raster(str(wide))
    header = raster[7:11]
    width_bytes = header[0] | (header[1] << 8)
    height = header[2] | (header[3] << 8)
    assert width_bytes * 8 <= 384
    assert height == 32  # 1200x100 scaled to 384 wide keeps the aspect ratio
    # prefix + header + bitmap + newline + left-align command
    assert len(raster) == 7 + 4 + width_bytes * height + 4


def test_build_escpos_prepends_logo_after_initialise() -> None:
    logo = b"\x1d\x76\x30\x00\x01\x00\x01\x00\x80"
    plain = build_escpos("Receipt", cut=False)
    with_logo = build_escpos("Receipt", cut=False, logo=logo)
    assert with_logo == plain[:2] + logo + plain[2:]


def test_customer_receipt_prints_logo_but_kitchen_slip_does_not(
    shop: Shop, tmp_path, monkeypatch
) -> None:
    from PIL import Image

    monkeypatch.setenv("FORGEPOS_DATA_DIR", str(tmp_path / "data"))
    source = tmp_path / "logo.png"
    Image.new("RGB", (32, 16), (0, 0, 0)).save(source)
    updated = shop.settings.update(shop.admin, {"restaurant_logo": str(source)})
    assert updated["restaurant_logo"]
    shop.settings.update(
        shop.admin,
        {
            "receipt_printer": "Front Counter",
            "kitchen_printer": "Kitchen",
            "print_mode": "both",
        },
    )
    sale = shop.sale()

    shop.printing.print_order(shop.admin, sale.id)

    receipt = shop.writer.calls[0]["data"]
    kitchen = shop.writer.calls[1]["data"]
    assert b"\x1d\x76\x30\x00" in receipt
    assert b"INV-00001" in receipt
    assert b"\x1d\x76\x30\x00" not in kitchen
    assert b"KITCHEN SLIP" in kitchen

    # A reprint of the receipt still includes the logo.
    shop.writer.calls.clear()
    shop.printing.print_order(shop.admin, sale.id, mode="customer", is_reprint=True)
    assert b"\x1d\x76\x30\x00" in shop.writer.calls[0]["data"]


# ------------------------------------------------------------- service printing
def test_print_order_sends_each_document_to_its_printer_and_logs_jobs(shop: Shop) -> None:
    shop.settings.update(
        shop.admin,
        {
            "receipt_printer": "Front Counter 80mm",
            "kitchen_printer": "Kitchen 80mm",
            "print_mode": "both",
        },
    )
    sale = shop.sale()

    outcome = shop.printing.print_order(shop.admin, sale.id)

    assert [job.job_type for job in outcome.jobs] == ["customer", "kitchen"]
    assert [job.status for job in outcome.jobs] == ["printed", "printed"]
    assert [job.printer_name for job in outcome.jobs] == ["Front Counter 80mm", "Kitchen 80mm"]
    assert not outcome.has_failures and len(outcome.printed) == 2 and outcome.previews == ()

    assert len(shop.writer.calls) == 2
    first, second = shop.writer.calls
    assert first["printer"] == "Front Counter 80mm"
    assert first["title"] == "Receipt INV-00001"
    assert first["copies"] == 1
    assert isinstance(first["data"], bytes) and first["data"].startswith(b"\x1b\x40")
    assert b"INV-00001" in first["data"] and b"TOTAL" in first["data"]
    assert second["printer"] == "Kitchen 80mm"
    assert second["title"] == "Kitchen ORD-00001"
    assert b"KITCHEN SLIP" in second["data"]
    assert b"Zinger Burger" in second["data"]

    rows = shop.rows("SELECT * FROM print_jobs ORDER BY id")
    assert len(rows) == 2
    assert [row["job_type"] for row in rows] == ["customer", "kitchen"]
    assert [row["printer_name"] for row in rows] == ["Front Counter 80mm", "Kitchen 80mm"]
    assert [row["status"] for row in rows] == ["printed", "printed"]
    assert all(row["order_id"] == sale.id for row in rows)
    assert all(row["reference_type"] == "order" and row["reference_id"] == sale.id for row in rows)
    assert all(row["is_reprint"] == 0 and row["created_by"] == shop.admin.id for row in rows)
    assert all(row["error"] == "" for row in rows)
    # The job text is returned for preview but never stored in the database.
    assert "INV-00001" in outcome.jobs[0].text
    assert all("INV-00001" not in str(value) for value in rows[0].values())


def test_print_mode_setting_is_the_default_and_mode_argument_overrides_it(shop: Shop) -> None:
    shop.settings.update(
        shop.admin,
        {"receipt_printer": "Front", "kitchen_printer": "Kitchen", "print_mode": "kitchen"},
    )
    sale = shop.sale()

    default_jobs = shop.printing.print_order(shop.admin, sale.id)
    assert [job.job_type for job in default_jobs.jobs] == ["kitchen"]

    override = shop.printing.print_order(shop.admin, sale.id, mode="customer")
    assert [job.job_type for job in override.jobs] == ["customer"]

    with pytest.raises(ForgeError, match="customer, kitchen or both"):
        shop.printing.print_order(shop.admin, sale.id, mode="email")


def test_blank_printer_creates_preview_jobs_without_calling_the_printer(shop: Shop) -> None:
    sale = shop.sale()

    outcome = shop.printing.print_order(shop.admin, sale.id, mode="both")

    assert [job.status for job in outcome.jobs] == ["preview", "preview"]
    assert all(job.printer_name == "" for job in outcome.jobs)
    assert shop.writer.calls == []
    assert "INV-00001" in outcome.jobs[0].text
    assert "KITCHEN SLIP" in outcome.jobs[1].text
    assert "INV-00001" in outcome.combined_text() and "KITCHEN SLIP" in outcome.combined_text()
    rows = shop.rows("SELECT * FROM print_jobs ORDER BY id")
    assert [row["status"] for row in rows] == ["preview", "preview"]
    assert [row["error"] for row in rows] == ["", ""]


def test_one_blank_printer_prints_the_other_and_previews_the_blank_one(shop: Shop) -> None:
    shop.settings.update(shop.admin, {"receipt_printer": "Front Counter"})
    sale = shop.sale()

    outcome = shop.printing.print_order(shop.admin, sale.id, mode="both")

    assert outcome.jobs[0].status == "printed"  # customer receipt went to Front Counter
    assert outcome.jobs[1].status == "preview"  # kitchen printer not configured yet
    assert len(shop.writer.calls) == 1


def test_printer_failure_is_logged_and_never_raises_or_changes_the_sale(shop: Shop) -> None:
    shop.settings.update(
        shop.admin,
        {"receipt_printer": "Broken Printer", "kitchen_printer": "Kitchen 80mm", "print_mode": "both"},
    )
    sale = shop.sale()
    stock_before = shop.catalog.get_product(shop.burger.id).stock_quantity
    shop.writer.error = ForgeError("Printer 'Broken Printer' is not available (Windows error 1801).")

    outcome = shop.printing.print_order(shop.admin, sale.id)

    assert outcome.has_failures
    assert [job.status for job in outcome.jobs] == ["failed", "failed"]
    assert "not available" in outcome.jobs[0].error
    assert outcome.jobs[0].text  # preview text is still available to show or retry
    rows = shop.rows("SELECT * FROM print_jobs ORDER BY id")
    assert [row["status"] for row in rows] == ["failed", "failed"]
    assert all("not available" in row["error"] for row in rows)
    assert shop.orders.get_order(sale.id).status == "completed"
    assert shop.catalog.get_product(shop.burger.id).stock_quantity == stock_before
    assert shop.rows("SELECT action FROM audit_logs ORDER BY id")[-1]["action"] == "print.failed"

    # Unexpected writer exceptions are also contained (for example a driver crash).
    shop.writer.error = RuntimeError("spooler crashed")
    again = shop.printing.print_order(shop.admin, sale.id, mode="customer")
    assert again.jobs[0].status == "failed"
    assert "spooler crashed" in again.jobs[0].error


def test_reprint_requires_sales_view_and_records_reprint_flag(shop: Shop) -> None:
    shop.settings.update(shop.admin, {"receipt_printer": "Front", "kitchen_printer": "Kitchen"})
    sale = shop.sale()

    with pytest.raises(PermissionDenied):
        shop.printing.print_order(actor_with(shop, "pos.use"), sale.id, is_reprint=True)
    with pytest.raises(PermissionDenied):
        shop.printing.print_order(actor_with(shop), sale.id)
    with pytest.raises(PermissionDenied):
        shop.printing.print_order(actor_with(shop, "sales.view"), sale.id)  # fresh needs pos.use

    first = shop.printing.print_order(actor_with(shop, "pos.use"), sale.id, mode="customer")
    assert first.jobs[0].is_reprint is False
    reprint = shop.printing.print_order(actor_with(shop, "sales.view"), sale.id, mode="both", is_reprint=True)
    assert all(job.is_reprint for job in reprint.jobs)
    assert all("Reprint" in job.title for job in reprint.jobs)
    assert "*** REPRINT ***" not in reprint.jobs[0].text
    assert "*** REPRINT ***" in reprint.jobs[1].text

    history = shop.printing.list_jobs(order_id=sale.id)
    assert [job.is_reprint for job in history] == [True, True, False]
    assert [job.status for job in history] == ["printed", "printed", "printed"]
    rows = shop.rows("SELECT is_reprint FROM print_jobs ORDER BY id")
    assert [row["is_reprint"] for row in rows] == [0, 1, 1]


def test_only_completed_sales_can_be_printed(shop: Shop) -> None:
    open_order = shop.orders.save_order(
        shop.admin, order_type="takeaway", items=[CartItemInput(shop.burger.id, 1)]
    )
    with pytest.raises(ForgeError, match="Only completed sales can be printed"):
        shop.printing.print_order(shop.admin, open_order.id)
    with pytest.raises(ForgeError, match="Order not found"):
        shop.printing.print_order(shop.admin, 99999)
    assert shop.rows("SELECT * FROM print_jobs") == []


def test_print_kitchen_slip_works_for_saved_open_dine_in_orders(shop: Shop) -> None:
    shop.settings.update(shop.admin, {"kitchen_printer": "Kitchen 80mm"})
    table = shop.orders.list_tables()[0]
    order = shop.orders.save_order(
        shop.admin,
        order_type="dine_in",
        table_id=table.id,
        items=[CartItemInput(shop.burger.id, 2, notes="well done")],
    )
    assert order.status == "open"

    job = shop.printing.print_kitchen_slip(shop.admin, order.id)
    assert job.status == "printed"
    assert job.job_type == "kitchen"
    assert job.printer_name == "Kitchen 80mm"
    assert job.title == f"Kitchen {order.order_no}"
    assert job.order_id == order.id
    assert job.reference_type == "order" and job.reference_id == order.id
    assert "KITCHEN SLIP" in job.text
    assert f"Table:    {table.name}" in job.text
    assert "2 x Zinger Burger" in job.text
    assert ">> well done" in job.text
    assert len(shop.writer.calls) == 1
    assert b"KITCHEN SLIP" in shop.writer.calls[0]["data"]

    rows = shop.rows("SELECT * FROM print_jobs WHERE order_id = ?", (order.id,))
    assert len(rows) == 1 and rows[0]["status"] == "printed"
    # Printing never completes the order or moves stock.
    assert shop.orders.get_order(order.id).status == "open"
    assert shop.catalog.get_product(shop.burger.id).stock_quantity == 20


def test_print_kitchen_slip_permissions_reprint_and_cancelled_orders(shop: Shop) -> None:
    order = shop.orders.save_order(
        shop.admin, order_type="takeaway", items=[CartItemInput(shop.burger.id, 1)]
    )
    with pytest.raises(PermissionDenied):
        shop.printing.print_kitchen_slip(actor_with(shop), order.id)
    with pytest.raises(PermissionDenied):
        shop.printing.print_kitchen_slip(actor_with(shop, "pos.use"), order.id, is_reprint=True)
    with pytest.raises(ForgeError, match="Order not found"):
        shop.printing.print_kitchen_slip(shop.admin, 99999)

    first = shop.printing.print_kitchen_slip(actor_with(shop, "pos.use"), order.id)
    assert first.status == "preview" and first.is_reprint is False
    reprint = shop.printing.print_kitchen_slip(
        actor_with(shop, "sales.view"), order.id, is_reprint=True
    )
    assert reprint.status == "preview" and reprint.is_reprint is True
    assert "*** REPRINT ***" in reprint.text
    assert reprint.title.startswith("Reprint Kitchen")

    shop.orders.cancel_order(shop.admin, order.id, "Customer left")
    with pytest.raises(ForgeError, match="Cancelled orders cannot be sent"):
        shop.printing.print_kitchen_slip(shop.admin, order.id)


def test_print_test_page_requires_settings_permission_and_printer_name(shop: Shop) -> None:
    with pytest.raises(PermissionDenied):
        shop.printing.print_test_page(actor_with(shop, "pos.use"), "Front")
    with pytest.raises(ForgeError, match="printer name"):
        shop.printing.print_test_page(shop.admin, "  ")
    assert shop.writer.calls == []

    job = shop.printing.print_test_page(shop.admin, "POS-80")
    assert job.status == "printed"
    assert job.job_type == "report" and job.reference_type == "test"
    assert len(shop.writer.calls) == 1
    call = shop.writer.calls[0]
    assert call["printer"] == "POS-80" and call["title"] == "Printer Test Page"
    text = job.text
    assert "Printer Test Page" in text and "POS-80" in text
    assert "Method:" in text
    assert "Thermal ESC/POS" in text or "Windows printer driver" in text
    assert all(len(line) <= columns_for(shop.settings.get_all()) for line in text.splitlines())

    shop.settings.update(shop.admin, {"receipt_width": "58"})
    narrow = shop.printing.print_test_page(shop.admin, "POS-80")
    assert all(len(line) <= 32 for line in narrow.text.splitlines())


def test_print_report_permission_preview_and_printer_output(shop: Shop) -> None:
    with pytest.raises(PermissionDenied):
        shop.printing.print_report(actor_with(shop, "pos.use"), "Daily Sales", "text")
    with pytest.raises(PermissionDenied):
        shop.printing.print_report(actor_with(shop, "pos.use", "sales.view"), "Daily Sales", "text")

    report_actor = actor_with(shop, "reports.view")
    preview = shop.printing.print_report(report_actor, "Daily Sales  Report", "Sales: Rs. 1,000.00\n")
    assert preview.status == "preview"
    assert preview.job_type == "report"
    assert preview.title == "Daily Sales Report"  # whitespace collapsed
    assert preview.text == "Sales: Rs. 1,000.00\n"
    assert shop.writer.calls == []

    shop.settings.update(shop.admin, {"receipt_printer": "Front"})
    printed = shop.printing.print_report(report_actor, "Daily Sales", "Sales: Rs. 1,000.00\n")
    assert printed.status == "printed"
    assert len(shop.writer.calls) == 1
    assert b"Sales: Rs. 1,000.00" in shop.writer.calls[0]["data"]
    assert shop.printing.list_jobs()[0].job_type == "report"


# ------------------------------------------------------- printer transports
@pytest.mark.parametrize(
    ("info", "expected"),
    [
        (
            {"name": "POS-80", "driver": "POS-80", "port": "USB001", "processor": "winprint"},
            "raw",
        ),
        (
            {"name": "EPSON TM-T20", "driver": "EPSON TM-T20", "port": "USB001", "processor": "winprint"},
            "raw",
        ),
        (
            {
                "name": "Microsoft Print to PDF",
                "driver": "Microsoft Print To PDF",
                "port": "PORTPROMPT:",
                "processor": "winprint",
            },
            "gdi",
        ),
        (
            {
                "name": "Canon LBP6330K PCL5e",
                "driver": "Canon LBP6330K PCL5e",
                "port": "USB001",
                "processor": "winprint",
            },
            "gdi",
        ),
        (
            {
                "name": "OneNote (Desktop)",
                "driver": "Send to Microsoft OneNote 16 Driver",
                "port": "nul:",
                "processor": "winprint",
            },
            "gdi",
        ),
    ],
)
def test_detect_printer_transport_classifies_spooler_info(
    monkeypatch, info: dict[str, str], expected: str
) -> None:
    monkeypatch.setattr(
        "forgepos.modules.printing.service._windows_printer_info",
        lambda name: info,
    )
    assert detect_printer_transport(info["name"]) == expected


def test_detect_printer_transport_returns_none_when_printer_is_unknown_or_blank() -> None:
    assert detect_printer_transport("") is None
    assert detect_printer_transport("   ") is None
    assert detect_printer_transport("ForgePOS No Such Printer 12345") is None


def test_resolve_transport_prefers_manual_override_over_detection(
    shop: Shop, monkeypatch
) -> None:
    calls: list[str] = []

    def fake_detect(name: str) -> str:
        calls.append(name)
        return "gdi"

    monkeypatch.setattr("forgepos.modules.printing.service.detect_printer_transport", fake_detect)
    assert shop.printing.resolve_transport("Office Printer", "raw") == "raw"
    assert shop.printing.resolve_transport("Office Printer", "gdi") == "gdi"
    assert calls == []  # manual setting never queries the spooler
    assert shop.printing.resolve_transport("Office Printer", "auto") == "gdi"
    assert calls == ["Office Printer"]

    monkeypatch.setattr(
        "forgepos.modules.printing.service.detect_printer_transport", lambda name: None
    )
    assert shop.printing.resolve_transport("POS-80", "auto") == "raw"
    assert shop.printing.resolve_transport("POS-80", "gdi") == "gdi"


def test_print_transport_setting_overrides_detected_transport(
    shop: Shop, monkeypatch
) -> None:
    sale = shop.sale()
    monkeypatch.setattr(
        "forgepos.modules.printing.service.detect_printer_transport", lambda name: "gdi"
    )
    shop.settings.update(
        shop.admin,
        {
            "receipt_printer": "POS-80",
            "print_mode": "customer",
            "print_transport": "raw",
        },
    )
    forced_raw = shop.printing.print_order(shop.admin, sale.id)
    assert forced_raw.jobs[0].status == "printed"
    assert len(shop.writer.calls) == 1 and shop.gdi.calls == []

    monkeypatch.setattr(
        "forgepos.modules.printing.service.detect_printer_transport", lambda name: "raw"
    )
    shop.settings.update(shop.admin, {"receipt_printer": "Office Printer", "print_transport": "gdi"})
    forced_gdi = shop.printing.print_order(shop.admin, sale.id, mode="customer")
    assert forced_gdi.jobs[0].status == "printed"
    assert len(shop.gdi.calls) == 1
    assert shop.gdi.calls[0]["printer"] == "Office Printer"
    assert len(shop.writer.calls) == 1  # no extra raw job


def test_gdi_printer_receives_rendered_text_layout_options_and_logo(
    shop: Shop, tmp_path, monkeypatch
) -> None:
    from PIL import Image

    monkeypatch.setenv("FORGEPOS_DATA_DIR", str(tmp_path / "data"))
    source = tmp_path / "logo.png"
    Image.new("RGB", (40, 20), (200, 30, 30)).save(source)
    updated = shop.settings.update(
        shop.admin,
        {
            "restaurant_logo": str(source),
            "receipt_printer": "Office Printer",
            "kitchen_printer": "Office Kitchen",
            "print_mode": "both",
            "receipt_width": "58",
        },
    )
    monkeypatch.setattr(
        "forgepos.modules.printing.service.detect_printer_transport", lambda name: "gdi"
    )
    sale = shop.sale()

    outcome = shop.printing.print_order(shop.admin, sale.id, copies=2)

    assert [job.status for job in outcome.jobs] == ["printed", "printed"]
    assert shop.writer.calls == []
    receipt, kitchen = shop.gdi.calls
    assert receipt["printer"] == "Office Printer"
    assert receipt["title"] == "Receipt INV-00001"
    assert receipt["copies"] == 2
    assert receipt["receipt_width"] == "58"
    assert str(receipt["logo_path"]) == updated["restaurant_logo"]
    assert "INV-00001" in receipt["text"] and "TOTAL" in receipt["text"]
    assert kitchen["printer"] == "Office Kitchen"
    assert kitchen["title"] == "Kitchen ORD-00001"
    assert kitchen["logo_path"] is None
    assert "KITCHEN SLIP" in kitchen["text"]
    assert shop.printing.list_jobs()[0].status == "printed"


def test_gdi_printer_failure_is_logged_and_never_raises(shop: Shop, monkeypatch) -> None:
    monkeypatch.setattr(
        "forgepos.modules.printing.service.detect_printer_transport", lambda name: "gdi"
    )
    shop.settings.update(
        shop.admin, {"receipt_printer": "Office Printer", "print_mode": "customer"}
    )
    sale = shop.sale()
    shop.gdi.error = ForgeError("Printer 'Office Printer' is not available (Windows error 1801).")

    outcome = shop.printing.print_order(shop.admin, sale.id)

    assert outcome.has_failures
    assert [job.status for job in outcome.jobs] == ["failed"]
    assert "not available" in outcome.jobs[0].error
    assert outcome.jobs[0].text  # preview text is still available
    rows = shop.rows("SELECT * FROM print_jobs ORDER BY id")
    assert [row["status"] for row in rows] == ["failed"]
    assert "not available" in rows[0]["error"]
    assert shop.rows("SELECT action FROM audit_logs ORDER BY id")[-1]["action"] == "print.failed"
    assert shop.writer.calls == []


def test_gdi_logo_pixels_converts_rgb_to_padded_bgr_dib(tmp_path) -> None:
    from PIL import Image

    assert _gdi_logo_pixels(None, 100, 100) is None
    assert _gdi_logo_pixels(tmp_path / "missing.png", 100, 100) is None

    source = tmp_path / "logo.png"
    Image.new("RGB", (4, 2), (10, 20, 30)).save(source)
    result = _gdi_logo_pixels(source, 4, 2)
    assert result is not None
    width, height, pixels = result
    assert (width, height) == (4, 2)
    stride = (width * 3 + 3) & ~3
    assert len(pixels) == stride * height
    assert pixels[:3] == bytes((30, 20, 10))  # blue, green, red


# ------------------------------------------------------------- Windows spooler
def test_list_windows_printers_returns_a_list() -> None:
    printers = list_windows_printers()
    assert isinstance(printers, list)
    assert all(isinstance(name, str) and name for name in printers)
    if sys.platform != "win32":
        assert printers == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows spooler only")
def test_windows_raw_print_reports_missing_printer_clearly() -> None:
    with pytest.raises(ForgeError, match="not available"):
        windows_raw_print("ForgePOS No Such Printer 12345", b"hello")
    with pytest.raises(ForgeError, match="No printer name"):
        windows_raw_print("  ", b"hello")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows GDI only")
def test_windows_gdi_print_reports_missing_printer_clearly() -> None:
    with pytest.raises(ForgeError, match="not available"):
        windows_gdi_print("ForgePOS No Such Printer 12345", "hello")
    with pytest.raises(ForgeError, match="No printer name"):
        windows_gdi_print("  ", "hello")
