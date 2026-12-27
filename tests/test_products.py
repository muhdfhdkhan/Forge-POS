"""Tests for category, product, pricing and stock-ledger rules."""

from __future__ import annotations

from contextlib import closing
from types import SimpleNamespace

import pytest

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.modules.products import ProductService


@pytest.fixture()
def catalog(db: Database, audit: AuditRepository) -> ProductService:
    return ProductService(db, audit)


def restricted_actor() -> SimpleNamespace:
    return SimpleNamespace(id=902, username="cashier1", role="cashier", permissions=frozenset())


def movements(db: Database, product_id: int) -> list[dict]:
    with closing(db.connect()) as conn:
        return [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM inventory_movements WHERE product_id = ? ORDER BY id", (product_id,)
            )
        ]


def category_id(catalog: ProductService, name: str = "Burgers") -> int:
    return {c.name: c for c in catalog.list_categories()}[name].id


def make_product(catalog: ProductService, admin, **overrides):
    values = {
        "sku": "BRG-001",
        "name": "Zinger Burger",
        "price_paisa": 55000,
        "category_id": category_id(catalog),
        "stock_quantity": 10,
        "description": "Crispy chicken burger",
    }
    values.update(overrides)
    return catalog.create_product(admin, **values)


# ------------------------------------------------------------------ categories
def test_seeded_categories_are_listed_in_sort_order(catalog: ProductService) -> None:
    categories = catalog.list_categories()
    assert [c.name for c in categories] == [
        "Burgers",
        "Pizza",
        "Sandwiches",
        "Fries & Sides",
        "Drinks",
        "Desserts",
    ]
    assert all(c.product_count == 0 for c in categories)


def test_create_update_and_delete_category(catalog: ProductService, admin, audit_actions) -> None:
    created = catalog.create_category(admin, name="  BBQ  ", sort_order=7)
    assert created.name == "BBQ"
    assert created.sort_order == 7

    updated = catalog.update_category(admin, created.id, name="BBQ Grill", sort_order=2, is_active=False)
    assert updated.name == "BBQ Grill"
    assert updated.is_active is False
    assert created.id not in [c.id for c in catalog.list_categories()]
    assert created.id in [c.id for c in catalog.list_categories(include_inactive=True)]

    assert catalog.delete_category(admin, created.id) == "Category deleted."
    assert audit_actions()[-3:] == ["category.created", "category.updated", "category.deleted"]


def test_category_name_must_be_unique_case_insensitively(catalog: ProductService, admin) -> None:
    with pytest.raises(ForgeError, match="already exists"):
        catalog.create_category(admin, name="burgers")
    other = catalog.create_category(admin, name="Wraps")
    with pytest.raises(ForgeError, match="already exists"):
        catalog.update_category(admin, other.id, name="BURGERS")


def test_category_requires_name_and_permission(catalog: ProductService, admin) -> None:
    with pytest.raises(ForgeError, match="Category name is required"):
        catalog.create_category(admin, name="   ")
    with pytest.raises(ForgeError, match="Sort order"):
        catalog.create_category(admin, name="Specials", sort_order="abc")
    with pytest.raises(PermissionDenied):
        catalog.create_category(restricted_actor(), name="Specials")
    with pytest.raises(PermissionDenied):
        catalog.delete_category(restricted_actor(), category_id(catalog))


def test_category_with_products_cannot_be_deleted(catalog: ProductService, admin) -> None:
    make_product(catalog, admin)
    with pytest.raises(ForgeError, match="still has products"):
        catalog.delete_category(admin, category_id(catalog))


# -------------------------------------------------------------------- products
def test_create_product_records_opening_stock_movement(
    catalog: ProductService, admin, db: Database, audit_actions
) -> None:
    product = make_product(catalog, admin)
    assert product.sku == "BRG-001"
    assert product.name == "Zinger Burger"
    assert product.category_name == "Burgers"
    assert product.price_paisa == 55000
    assert product.stock_quantity == 10
    assert product.is_active is True
    assert product.in_stock is True

    rows = movements(db, product.id)
    assert len(rows) == 1
    assert rows[0]["reason"] == "opening"
    assert rows[0]["change_qty"] == 10
    assert rows[0]["quantity_after"] == 10
    assert rows[0]["user_id"] == admin.id
    assert audit_actions()[-1] == "product.created"


def test_create_product_with_zero_stock_writes_no_movement(catalog: ProductService, admin, db: Database) -> None:
    product = make_product(catalog, admin, sku="PIZ-001", name="Pizza", stock_quantity=0)
    assert product.stock_quantity == 0
    assert product.in_stock is False
    assert movements(db, product.id) == []


def test_product_can_exist_without_category(catalog: ProductService, admin) -> None:
    product = make_product(catalog, admin, category_id=None)
    assert product.category_id is None
    assert product.category_name == ""


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"sku": "  "}, "SKU / code is required"),
        ({"name": "  "}, "Product name is required"),
        ({"price_paisa": -1}, "Price must be zero or more"),
        ({"price_paisa": "abc"}, "Price must be zero or more"),
        ({"price_paisa": True}, "Price must be zero or more"),
        ({"stock_quantity": -5}, "Stock quantity must be a whole number"),
        ({"stock_quantity": "many"}, "Stock quantity must be a whole number"),
        ({"stock_quantity": 1.5}, "Stock quantity must be a whole number"),
        ({"category_id": 9999}, "Select a valid category"),
    ],
)
def test_create_product_validation(catalog: ProductService, admin, overrides, message) -> None:
    with pytest.raises(ForgeError, match=message):
        make_product(catalog, admin, **overrides)
    assert catalog.list_products() == []


def test_sku_must_be_unique_case_insensitively(catalog: ProductService, admin) -> None:
    make_product(catalog, admin, sku="BRG-001")
    with pytest.raises(ForgeError, match="already exists"):
        make_product(catalog, admin, sku="brg-001", name="Another Burger", stock_quantity=0)
    second = catalog.create_product(
        admin, sku="PIZ-001", name="Pizza", price_paisa=120000, stock_quantity=0
    )
    with pytest.raises(ForgeError, match="already exists"):
        catalog.update_product(
            admin, second.id, sku="BRG-001", name="Pizza", price_paisa=120000, stock_quantity=0
        )


def test_product_writes_require_permission(catalog: ProductService) -> None:
    actor = restricted_actor()
    with pytest.raises(PermissionDenied):
        catalog.create_product(actor, sku="X-1", name="X", price_paisa=100)
    with pytest.raises(PermissionDenied):
        catalog.update_product(actor, 1, sku="X-1", name="X", price_paisa=100)
    with pytest.raises(PermissionDenied):
        catalog.delete_product(actor, 1)


# ------------------------------------------------------------------ browsing
def test_list_products_filters_by_search_category_and_stock(catalog: ProductService, admin) -> None:
    drinks = category_id(catalog, "Drinks")
    burger = make_product(catalog, admin, sku="BRG-001", name="Zinger Burger")
    cola = make_product(catalog, admin, sku="DRK-001", name="Cola 500ml", price_paisa=10000, category_id=drinks, stock_quantity=3, description="Chilled fizzy drink")
    empty = make_product(catalog, admin, sku="DRK-002", name="Mint Lemonade", price_paisa=12000, category_id=drinks, stock_quantity=0, description="Fresh mint and lemon")

    assert [p.id for p in catalog.list_products()] == [cola.id, empty.id, burger.id]
    assert [p.id for p in catalog.list_products(search="zinger")] == [burger.id]
    assert [p.id for p in catalog.list_products(search="DRK-00")] == sorted([cola.id, empty.id])
    assert [p.id for p in catalog.list_products(search="burger")] == [burger.id]  # description match
    assert [p.id for p in catalog.list_products(category_id=drinks)] == [cola.id, empty.id]
    assert [p.id for p in catalog.list_products(in_stock_only=True)] == [cola.id, burger.id]


def test_inactive_products_are_hidden_from_default_listing(catalog: ProductService, admin) -> None:
    product = make_product(catalog, admin)
    updated = catalog.update_product(
        admin,
        product.id,
        sku=product.sku,
        name=product.name,
        price_paisa=product.price_paisa,
        category_id=product.category_id,
        stock_quantity=10,
        is_active=False,
    )
    assert updated.is_active is False
    assert catalog.list_products() == []
    assert [p.id for p in catalog.list_products(include_inactive=True)] == [product.id]


# -------------------------------------------------------------- edit & ledger
def test_update_product_adjusts_stock_and_writes_ledger(catalog: ProductService, admin, db: Database) -> None:
    product = make_product(catalog, admin, stock_quantity=10)

    # Same stock supplied -> no adjustment movement.
    catalog.update_product(
        admin, product.id, sku=product.sku, name="Zinger Burger Deluxe", price_paisa=60000,
        category_id=product.category_id, stock_quantity=10, description="New recipe",
    )
    assert [m["reason"] for m in movements(db, product.id)] == ["opening"]

    # Stock raised and then lowered; each delta is recorded with the resulting balance.
    catalog.update_product(
        admin, product.id, sku=product.sku, name="Zinger Burger Deluxe", price_paisa=60000,
        category_id=product.category_id, stock_quantity=15,
    )
    updated = catalog.update_product(
        admin, product.id, sku=product.sku, name="Zinger Burger Deluxe", price_paisa=62000,
        category_id=product.category_id, stock_quantity=12,
    )
    assert updated.stock_quantity == 12
    assert updated.price_paisa == 62000
    rows = movements(db, product.id)
    assert [(m["reason"], m["change_qty"], m["quantity_after"]) for m in rows] == [
        ("opening", 10, 10),
        ("adjustment", 5, 15),
        ("adjustment", -3, 12),
    ]


def test_update_product_rejects_negative_stock(catalog: ProductService, admin) -> None:
    product = make_product(catalog, admin)
    with pytest.raises(ForgeError, match="Stock quantity"):
        catalog.update_product(
            admin, product.id, sku=product.sku, name=product.name, price_paisa=product.price_paisa,
            category_id=product.category_id, stock_quantity=-1,
        )
    assert catalog.get_product(product.id).stock_quantity == 10


def test_delete_unreferenced_product_removes_it(catalog: ProductService, admin, audit_actions) -> None:
    product = make_product(catalog, admin, stock_quantity=0)
    assert catalog.delete_product(admin, product.id) == "Product deleted."
    with pytest.raises(ForgeError, match="Product not found"):
        catalog.get_product(product.id)
    assert audit_actions()[-1] == "product.deleted"


def test_delete_product_with_stock_history_deactivates_instead(
    catalog: ProductService, admin, db: Database, audit_actions
) -> None:
    product = make_product(catalog, admin, stock_quantity=4)
    message = catalog.delete_product(admin, product.id)
    assert "hidden from the menu" in message
    assert catalog.list_products() == []
    inactive = catalog.get_product(product.id)
    assert inactive.is_active is False
    assert inactive.stock_quantity == 4
    assert db is not None
    assert audit_actions()[-1] == "product.deactivated"


def test_unknown_entities_raise_clear_errors(catalog: ProductService, admin) -> None:
    with pytest.raises(ForgeError, match="Product not found"):
        catalog.get_product(999)
    with pytest.raises(ForgeError, match="Category not found"):
        catalog.get_category(999)
    with pytest.raises(ForgeError, match="Category not found"):
        catalog.update_category(admin, 999, name="Missing")
    with pytest.raises(ForgeError, match="Category not found"):
        catalog.delete_category(admin, 999)


# ------------------------------------------------------------- made to order
def test_made_to_order_product_has_no_stock_and_no_opening_movement(
    catalog: ProductService, admin, db: Database
) -> None:
    pizza = make_product(
        catalog,
        admin,
        sku="PIZ-001",
        name="Fresh Pizza",
        price_paisa=120000,
        stock_quantity=25,
        made_to_order=True,
    )
    assert pizza.made_to_order is True
    assert pizza.stock_quantity == 0
    assert pizza.in_stock is True
    assert pizza.stock_label == "Made to order"
    assert movements(db, pizza.id) == []
    assert pizza.id in [p.id for p in catalog.list_products(in_stock_only=True)]


def test_switching_product_to_made_to_order_clears_stock_with_adjustment(
    catalog: ProductService, admin, db: Database, audit_actions
) -> None:
    burger = make_product(catalog, admin, stock_quantity=10)
    updated = catalog.update_product(
        admin,
        burger.id,
        sku=burger.sku,
        name=burger.name,
        price_paisa=burger.price_paisa,
        stock_quantity=7,
        made_to_order=True,
    )
    assert updated.made_to_order is True
    assert updated.stock_quantity == 0
    rows = movements(db, burger.id)
    assert rows[-1]["change_qty"] == -10
    assert rows[-1]["quantity_after"] == 0
    assert "made to order" in rows[-1]["note"].lower()
    assert "product.updated" in audit_actions()

    # Stock input is ignored while made to order; toggling back allows stock again.
    still_made = catalog.update_product(
        admin,
        burger.id,
        sku=burger.sku,
        name=burger.name,
        price_paisa=burger.price_paisa,
        stock_quantity=7,
        made_to_order=True,
    )
    assert still_made.stock_quantity == 0
    restocked = catalog.update_product(
        admin,
        burger.id,
        sku=burger.sku,
        name=burger.name,
        price_paisa=burger.price_paisa,
        stock_quantity=4,
        made_to_order=False,
    )
    assert restocked.made_to_order is False
    assert restocked.stock_quantity == 4
