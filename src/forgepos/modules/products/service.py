"""Product catalogue: categories, menu products, prices and stock levels.

Rules:
- Category names and product SKUs are unique (case-insensitive).
- Prices are integer paisa; stock is a whole number that may not go negative.
- Stock changes are always written to ``inventory_movements`` as a ledger so
  the stock figure can always be traced back to recorded changes.
- Made-to-order products (for example pizzas) do not track stock: their stock
  quantity is always zero and is skipped by sales, purchases and stock reports.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from sqlite3 import Row

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.core.money import format_amount
from forgepos.modules.auth.permissions import require_permission


@dataclass(frozen=True)
class Category:
    id: int
    name: str
    sort_order: int
    is_active: bool
    product_count: int
    created_at: str

    @classmethod
    def from_row(cls, row: Row) -> "Category":
        keys = row.keys()
        return cls(
            id=int(row["id"]),
            name=str(row["name"]),
            sort_order=int(row["sort_order"]),
            is_active=bool(row["is_active"]),
            product_count=int(row["product_count"]) if "product_count" in keys else 0,
            created_at=str(row["created_at"]),
        )


@dataclass(frozen=True)
class Product:
    id: int
    sku: str
    name: str
    description: str
    category_id: int | None
    category_name: str
    price_paisa: int
    stock_quantity: int
    is_active: bool
    made_to_order: bool
    created_at: str
    updated_at: str

    @property
    def in_stock(self) -> bool:
        return self.made_to_order or self.stock_quantity > 0

    @property
    def stock_label(self) -> str:
        if self.made_to_order:
            return "Made to order"
        if self.stock_quantity <= 0:
            return "Out of stock"
        return f"Stock {self.stock_quantity}"

    @classmethod
    def from_row(cls, row: Row) -> "Product":
        keys = row.keys()
        return cls(
            id=int(row["id"]),
            sku=str(row["sku"]),
            name=str(row["name"]),
            description=str(row["description"]),
            category_id=int(row["category_id"]) if row["category_id"] is not None else None,
            category_name=str(row["category_name"]) if "category_name" in keys and row["category_name"] else "",
            price_paisa=int(row["price_paisa"]),
            stock_quantity=int(row["stock_quantity"]),
            is_active=bool(row["is_active"]),
            made_to_order=bool(row["made_to_order"]) if "made_to_order" in keys else False,
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )


def _actor_fields(actor: object) -> tuple[int | None, str | None]:
    return getattr(actor, "id", None), getattr(actor, "username", None)


def _clean_text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _clean_stock(value: object) -> int:
    if isinstance(value, bool):
        raise ForgeError("Stock quantity must be a whole number of 0 or more.")
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ForgeError("Stock quantity must be a whole number of 0 or more.") from exc
    if number < 0:
        raise ForgeError("Stock quantity must be a whole number of 0 or more.")
    return number


def _clean_sort_order(value: object) -> int:
    try:
        return int(str(value).strip() or "0")
    except (TypeError, ValueError) as exc:
        raise ForgeError("Sort order must be a whole number.") from exc


_PRODUCT_SELECT = """
    SELECT p.*, c.name AS category_name
    FROM products p
    LEFT JOIN categories c ON c.id = p.category_id
"""


class ProductService:
    def __init__(self, db: Database, audit: AuditRepository | None = None) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)

    # -------------------------------------------------------------- categories
    def list_categories(self, include_inactive: bool = False) -> list[Category]:
        sql = """
            SELECT c.*,
                   (SELECT COUNT(*) FROM products p
                    WHERE p.category_id = c.id AND p.is_active = 1) AS product_count
            FROM categories c
            WHERE 1 = 1
        """
        if not include_inactive:
            sql += " AND c.is_active = 1"
        sql += " ORDER BY c.sort_order, c.name COLLATE NOCASE"
        with closing(self._db.connect()) as conn:
            return [Category.from_row(row) for row in conn.execute(sql)]

    def get_category(self, category_id: int) -> Category:
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                """
                SELECT c.*,
                       (SELECT COUNT(*) FROM products p
                        WHERE p.category_id = c.id AND p.is_active = 1) AS product_count
                FROM categories c WHERE c.id = ?
                """,
                (category_id,),
            ).fetchone()
        if row is None:
            raise ForgeError("Category not found.")
        return Category.from_row(row)

    def create_category(self, actor: object, *, name: str, sort_order: object = 0) -> Category:
        require_permission(actor, "products.manage")
        name = _clean_text(name)
        if not name:
            raise ForgeError("Category name is required.")
        order = _clean_sort_order(sort_order)
        actor_id, actor_name = _actor_fields(actor)
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                duplicate = conn.execute(
                    "SELECT 1 FROM categories WHERE name = ? COLLATE NOCASE LIMIT 1", (name,)
                ).fetchone()
                if duplicate is not None:
                    raise ForgeError("A category with that name already exists.")
                try:
                    cursor = conn.execute(
                        "INSERT INTO categories (name, sort_order) VALUES (?, ?)", (name, order)
                    )
                except sqlite3.IntegrityError as exc:
                    raise ForgeError("A category with that name already exists.") from exc
                category_id = int(cursor.lastrowid)
                self._audit.log(
                    "category.created",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="category",
                    entity_id=category_id,
                    detail=f"name={name}",
                    conn=conn,
                )
        return self.get_category(category_id)

    def update_category(
        self,
        actor: object,
        category_id: int,
        *,
        name: str,
        sort_order: object = 0,
        is_active: bool = True,
    ) -> Category:
        require_permission(actor, "products.manage")
        name = _clean_text(name)
        if not name:
            raise ForgeError("Category name is required.")
        order = _clean_sort_order(sort_order)
        actor_id, actor_name = _actor_fields(actor)
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT * FROM categories WHERE id = ?", (category_id,)
                ).fetchone()
                if existing is None:
                    raise ForgeError("Category not found.")
                duplicate = conn.execute(
                    "SELECT 1 FROM categories WHERE name = ? COLLATE NOCASE AND id != ? LIMIT 1",
                    (name, category_id),
                ).fetchone()
                if duplicate is not None:
                    raise ForgeError("A category with that name already exists.")
                try:
                    conn.execute(
                        """
                        UPDATE categories
                        SET name = ?, sort_order = ?, is_active = ?,
                            updated_at = datetime('now', 'localtime')
                        WHERE id = ?
                        """,
                        (name, order, 1 if is_active else 0, category_id),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ForgeError("A category with that name already exists.") from exc
                self._audit.log(
                    "category.updated",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="category",
                    entity_id=category_id,
                    detail=f"name={name}, active={int(is_active)}",
                    conn=conn,
                )
        return self.get_category(category_id)

    def delete_category(self, actor: object, category_id: int) -> str:
        require_permission(actor, "products.manage")
        actor_id, actor_name = _actor_fields(actor)
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT * FROM categories WHERE id = ?", (category_id,)
                ).fetchone()
                if existing is None:
                    raise ForgeError("Category not found.")
                in_use = conn.execute(
                    "SELECT 1 FROM products WHERE category_id = ? LIMIT 1", (category_id,)
                ).fetchone()
                if in_use is not None:
                    raise ForgeError(
                        "This category still has products. Move or delete those products first."
                    )
                conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
                self._audit.log(
                    "category.deleted",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="category",
                    entity_id=category_id,
                    detail=f"name={existing['name']}",
                    conn=conn,
                )
        return "Category deleted."

    # ---------------------------------------------------------------- products
    def list_products(
        self,
        *,
        search: str | None = None,
        category_id: int | None = None,
        include_inactive: bool = False,
        in_stock_only: bool = False,
    ) -> list[Product]:
        sql = _PRODUCT_SELECT + " WHERE 1 = 1"
        params: list[object] = []
        if not include_inactive:
            sql += " AND p.is_active = 1"
        if in_stock_only:
            sql += " AND (p.made_to_order = 1 OR p.stock_quantity > 0)"
        if category_id is not None:
            sql += " AND p.category_id = ?"
            params.append(category_id)
        if search and search.strip():
            needle = f"%{search.strip()}%"
            sql += " AND (p.name LIKE ? OR p.sku LIKE ? OR p.description LIKE ?)"
            params.extend([needle, needle, needle])
        sql += " ORDER BY p.name COLLATE NOCASE, p.id"
        with closing(self._db.connect()) as conn:
            return [Product.from_row(row) for row in conn.execute(sql, params)]

    def get_product(self, product_id: int) -> Product:
        with closing(self._db.connect()) as conn:
            row = conn.execute(_PRODUCT_SELECT + " WHERE p.id = ?", (product_id,)).fetchone()
        if row is None:
            raise ForgeError("Product not found.")
        return Product.from_row(row)

    def _validate_category(self, conn: sqlite3.Connection, category_id: object) -> int | None:
        if category_id in (None, "", 0, "0"):
            return None
        try:
            cid = int(category_id)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ForgeError("Select a valid category.") from exc
        row = conn.execute("SELECT 1 FROM categories WHERE id = ?", (cid,)).fetchone()
        if row is None:
            raise ForgeError("Select a valid category.")
        return cid

    @staticmethod
    def _clean_price(value: object) -> int:
        if isinstance(value, bool):
            raise ForgeError("Price must be zero or more.")
        try:
            price = int(value)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise ForgeError("Price must be zero or more.") from exc
        if price < 0:
            raise ForgeError("Price must be zero or more.")
        return price

    def create_product(
        self,
        actor: object,
        *,
        sku: str,
        name: str,
        price_paisa: int,
        category_id: object = None,
        stock_quantity: object = 0,
        description: str = "",
        is_active: bool = True,
        made_to_order: bool = False,
    ) -> Product:
        require_permission(actor, "products.manage")
        sku = _clean_text(sku)
        name = _clean_text(name)
        if not sku:
            raise ForgeError("SKU / code is required.")
        if not name:
            raise ForgeError("Product name is required.")
        price = self._clean_price(price_paisa)
        made_to_order = bool(made_to_order)
        stock = 0 if made_to_order else _clean_stock(stock_quantity)
        description = _clean_text(description)
        actor_id, actor_name = _actor_fields(actor)

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                category = self._validate_category(conn, category_id)
                duplicate = conn.execute(
                    "SELECT 1 FROM products WHERE sku = ? COLLATE NOCASE LIMIT 1", (sku,)
                ).fetchone()
                if duplicate is not None:
                    raise ForgeError("A product with that SKU / code already exists.")
                try:
                    cursor = conn.execute(
                        """
                        INSERT INTO products
                            (sku, name, description, category_id, price_paisa,
                             stock_quantity, is_active, made_to_order)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            sku,
                            name,
                            description,
                            category,
                            price,
                            stock,
                            1 if is_active else 0,
                            1 if made_to_order else 0,
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ForgeError("A product with that SKU / code already exists.") from exc
                product_id = int(cursor.lastrowid)
                if stock > 0:
                    conn.execute(
                        """
                        INSERT INTO inventory_movements
                            (product_id, change_qty, quantity_after, reason, reference_type,
                             reference_id, note, user_id)
                        VALUES (?, ?, ?, 'opening', 'product', ?, 'Opening stock', ?)
                        """,
                        (product_id, stock, stock, product_id, actor_id),
                    )
                self._audit.log(
                    "product.created",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="product",
                    entity_id=product_id,
                    detail=(
                        f"sku={sku}, price={format_amount(price)}, stock={stock}"
                        + (", made_to_order=1" if made_to_order else "")
                    ),
                    conn=conn,
                )
        return self.get_product(product_id)

    def update_product(
        self,
        actor: object,
        product_id: int,
        *,
        sku: str,
        name: str,
        price_paisa: int,
        category_id: object = None,
        stock_quantity: object | None = None,
        description: str = "",
        is_active: bool = True,
        made_to_order: bool = False,
    ) -> Product:
        require_permission(actor, "products.manage")
        sku = _clean_text(sku)
        name = _clean_text(name)
        if not sku:
            raise ForgeError("SKU / code is required.")
        if not name:
            raise ForgeError("Product name is required.")
        price = self._clean_price(price_paisa)
        made_to_order = bool(made_to_order)
        description = _clean_text(description)
        actor_id, actor_name = _actor_fields(actor)

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT * FROM products WHERE id = ?", (product_id,)
                ).fetchone()
                if existing is None:
                    raise ForgeError("Product not found.")
                category = self._validate_category(conn, category_id)
                duplicate = conn.execute(
                    "SELECT 1 FROM products WHERE sku = ? COLLATE NOCASE AND id != ? LIMIT 1",
                    (sku, product_id),
                ).fetchone()
                if duplicate is not None:
                    raise ForgeError("A product with that SKU / code already exists.")

                old_stock = int(existing["stock_quantity"])
                if made_to_order:
                    new_stock = 0
                elif stock_quantity is None:
                    new_stock = old_stock
                else:
                    new_stock = _clean_stock(stock_quantity)
                try:
                    conn.execute(
                        """
                        UPDATE products
                        SET sku = ?, name = ?, description = ?, category_id = ?,
                            price_paisa = ?, stock_quantity = ?, is_active = ?,
                            made_to_order = ?, updated_at = datetime('now', 'localtime')
                        WHERE id = ?
                        """,
                        (
                            sku,
                            name,
                            description,
                            category,
                            price,
                            new_stock,
                            1 if is_active else 0,
                            1 if made_to_order else 0,
                            product_id,
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ForgeError("A product with that SKU / code already exists.") from exc

                delta = new_stock - old_stock
                if delta != 0:
                    note = f"Stock adjusted from {old_stock} to {new_stock}"
                    if made_to_order:
                        note = (
                            f"Stock cleared ({old_stock} to 0): product is made to order"
                        )
                    conn.execute(
                        """
                        INSERT INTO inventory_movements
                            (product_id, change_qty, quantity_after, reason, reference_type,
                             reference_id, note, user_id)
                        VALUES (?, ?, ?, 'adjustment', 'product', ?, ?, ?)
                        """,
                        (
                            product_id,
                            delta,
                            new_stock,
                            product_id,
                            note,
                            actor_id,
                        ),
                    )
                details = [f"sku={sku}", f"price={format_amount(price)}"]
                if delta != 0:
                    details.append(f"stock {old_stock}->{new_stock}")
                if int(existing["price_paisa"]) != price:
                    details.append(f"old_price={format_amount(int(existing['price_paisa']))}")
                if bool(existing["is_active"]) != bool(is_active):
                    details.append(f"active={int(is_active)}")
                if bool(existing["made_to_order"]) != made_to_order:
                    details.append(f"made_to_order={int(made_to_order)}")
                self._audit.log(
                    "product.updated",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="product",
                    entity_id=product_id,
                    detail=", ".join(details),
                    conn=conn,
                )
        return self.get_product(product_id)

    def delete_product(self, actor: object, product_id: int) -> str:
        """Delete an unreferenced product, or deactivate one that has history."""
        require_permission(actor, "products.manage")
        actor_id, actor_name = _actor_fields(actor)
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT * FROM products WHERE id = ?", (product_id,)
                ).fetchone()
                if existing is None:
                    raise ForgeError("Product not found.")
                referenced = (
                    conn.execute(
                        "SELECT 1 FROM order_items WHERE product_id = ? LIMIT 1", (product_id,)
                    ).fetchone()
                    is not None
                    or conn.execute(
                        "SELECT 1 FROM inventory_movements WHERE product_id = ? LIMIT 1",
                        (product_id,),
                    ).fetchone()
                    is not None
                )
                if referenced:
                    conn.execute(
                        "UPDATE products SET is_active = 0, updated_at = datetime('now', 'localtime') WHERE id = ?",
                        (product_id,),
                    )
                    action = "product.deactivated"
                    message = "Product hidden from the menu because stock or sales history references it."
                else:
                    conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
                    action = "product.deleted"
                    message = "Product deleted."
                self._audit.log(
                    action,
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="product",
                    entity_id=product_id,
                    detail=f"sku={existing['sku']}, name={existing['name']}",
                    conn=conn,
                )
        return message
