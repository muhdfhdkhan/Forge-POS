"""Suppliers, purchases (stock-in), purchase voids and business expenses.

Business rules:
- A purchase records what was bought from a supplier. Product-linked lines add
  stock and write an ``inventory_movements`` row (reason ``purchase``) in the
  same transaction; free-text lines only record the cost.
- ``cash`` purchases must be paid from an open register shift and write a
  negative cash movement. ``bank`` purchases are paid in full without touching
  the cash drawer. ``credit`` purchases stay payable to the supplier until the
  purchase is voided (there is no partial supplier payment module yet).
- Voiding a purchase reverses the stock it added (never below zero), refunds
  cash into the currently open shift when it was paid in cash, keeps the
  original paid amount for history and writes an audit entry.
- Expenses paid in cash require an open shift and write a negative cash
  movement; bank expenses do not touch the drawer.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from sqlite3 import Row

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.core.money import format_amount
from forgepos.modules.auth.permissions import require_permission

PAID_FROM_LABELS: dict[str, str] = {
    "cash": "Cash",
    "bank": "Bank",
    "credit": "Supplier Credit (Payable)",
}
PURCHASE_STATUS_LABELS: dict[str, str] = {"posted": "Posted", "void": "Void"}
EXPENSE_CATEGORIES: tuple[str, ...] = (
    "Rent",
    "Electricity",
    "Gas",
    "Internet",
    "Repairs",
    "Transport",
    "Other",
)
EXPENSE_PAID_FROM_LABELS: dict[str, str] = {"cash": "Cash", "bank": "Bank"}


def _actor_fields(actor: object) -> tuple[int | None, str | None]:
    return getattr(actor, "id", None), getattr(actor, "username", None)


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _whole(value: object, message: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool):
        raise ForgeError(message)
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ForgeError(message) from exc
    if minimum is not None and number < minimum:
        raise ForgeError(message)
    return number


def _date(value: object, label: str) -> str | None:
    text = _text(value)
    if not text:
        return None
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise ForgeError(f"{label} must be a valid date (YYYY-MM-DD).") from exc
    return text


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Supplier:
    id: int
    name: str
    contact_person: str
    phone: str
    address: str
    notes: str
    is_active: bool
    created_at: str
    updated_at: str

    @classmethod
    def from_row(cls, row: Row) -> "Supplier":
        return cls(
            id=int(row["id"]),
            name=str(row["name"]),
            contact_person=str(row["contact_person"]),
            phone=str(row["phone"]),
            address=str(row["address"]),
            notes=str(row["notes"]),
            is_active=bool(row["is_active"]),
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )


@dataclass(frozen=True)
class PurchaseItemInput:
    """One purchase line. Give ``product_id`` to add stock, or a description."""

    product_id: int | None = None
    quantity: int = 1
    unit_cost_paisa: int = 0
    unit: str = "pcs"
    description: str = ""


@dataclass(frozen=True)
class PurchaseItem:
    id: int
    purchase_id: int
    product_id: int | None
    description: str
    quantity: int
    unit: str
    unit_cost_paisa: int
    line_total_paisa: int

    @classmethod
    def from_row(cls, row: Row) -> "PurchaseItem":
        return cls(
            id=int(row["id"]),
            purchase_id=int(row["purchase_id"]),
            product_id=int(row["product_id"]) if row["product_id"] is not None else None,
            description=str(row["description"]),
            quantity=int(row["quantity"]),
            unit=str(row["unit"]) or "pcs",
            unit_cost_paisa=int(row["unit_cost_paisa"]),
            line_total_paisa=int(row["line_total_paisa"]),
        )


@dataclass(frozen=True)
class Purchase:
    id: int
    purchase_no: str
    supplier_id: int | None
    supplier_name: str
    invoice_ref: str
    paid_from: str
    total_paisa: int
    paid_paisa: int
    notes: str
    status: str
    created_by: int | None
    created_by_name: str
    created_at: str
    posted_at: str
    void_reason: str
    voided_at: str
    items: tuple[PurchaseItem, ...] = ()

    @property
    def due_paisa(self) -> int:
        if self.status != "posted":
            return 0
        return max(0, self.total_paisa - self.paid_paisa)

    @property
    def paid_from_label(self) -> str:
        return PAID_FROM_LABELS.get(self.paid_from, self.paid_from.title())

    @property
    def status_label(self) -> str:
        return PURCHASE_STATUS_LABELS.get(self.status, self.status.title())

    @property
    def item_count(self) -> int:
        return len(self.items)

    @property
    def is_void(self) -> bool:
        return self.status == "void"


@dataclass(frozen=True)
class Expense:
    id: int
    category: str
    description: str
    amount_paisa: int
    paid_from: str
    shift_id: int | None
    payee: str
    notes: str
    created_by: int | None
    created_by_name: str
    created_at: str

    @property
    def paid_from_label(self) -> str:
        return EXPENSE_PAID_FROM_LABELS.get(self.paid_from, self.paid_from.title())


_PURCHASE_SELECT = """
    SELECT p.*, COALESCE(u.username, '') AS created_by_name
    FROM purchases p
    LEFT JOIN users u ON u.id = p.created_by
"""

_EXPENSE_SELECT = """
    SELECT e.*, COALESCE(u.username, '') AS created_by_name
    FROM expenses e
    LEFT JOIN users u ON u.id = e.created_by
"""


class PurchaseService:
    def __init__(self, db: Database, audit: AuditRepository | None = None) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)

    # -------------------------------------------------------------- suppliers
    def list_suppliers(self, *, include_inactive: bool = False) -> list[Supplier]:
        sql = "SELECT * FROM suppliers"
        if not include_inactive:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY name COLLATE NOCASE, id"
        with closing(self._db.connect()) as conn:
            return [Supplier.from_row(row) for row in conn.execute(sql)]

    def get_supplier(self, supplier_id: int) -> Supplier:
        with closing(self._db.connect()) as conn:
            row = conn.execute("SELECT * FROM suppliers WHERE id = ?", (supplier_id,)).fetchone()
        if row is None:
            raise ForgeError("Supplier not found.")
        return Supplier.from_row(row)

    def create_supplier(
        self,
        actor: object,
        *,
        name: str,
        contact_person: str = "",
        phone: str = "",
        address: str = "",
        notes: str = "",
    ) -> Supplier:
        require_permission(actor, "purchases.manage")
        name = _text(name)
        if not name:
            raise ForgeError("Supplier name is required.")
        contact_person = _text(contact_person)
        phone = _text(phone)
        address = _text(address)
        notes = _text(notes)
        actor_id, actor_name = _actor_fields(actor)
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                duplicate = conn.execute(
                    "SELECT 1 FROM suppliers WHERE name = ? COLLATE NOCASE LIMIT 1", (name,)
                ).fetchone()
                if duplicate is not None:
                    raise ForgeError("A supplier with that name already exists.")
                try:
                    cursor = conn.execute(
                        """
                        INSERT INTO suppliers (name, contact_person, phone, address, notes)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (name, contact_person, phone, address, notes),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ForgeError("A supplier with that name already exists.") from exc
                supplier_id = int(cursor.lastrowid)
                self._audit.log(
                    "supplier.created",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="supplier",
                    entity_id=supplier_id,
                    detail=f"name={name}",
                    conn=conn,
                )
        return self.get_supplier(supplier_id)

    def update_supplier(
        self,
        actor: object,
        supplier_id: int,
        *,
        name: str,
        contact_person: str = "",
        phone: str = "",
        address: str = "",
        notes: str = "",
        is_active: bool = True,
    ) -> Supplier:
        require_permission(actor, "purchases.manage")
        name = _text(name)
        if not name:
            raise ForgeError("Supplier name is required.")
        contact_person = _text(contact_person)
        phone = _text(phone)
        address = _text(address)
        notes = _text(notes)
        actor_id, actor_name = _actor_fields(actor)
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT * FROM suppliers WHERE id = ?", (supplier_id,)
                ).fetchone()
                if existing is None:
                    raise ForgeError("Supplier not found.")
                duplicate = conn.execute(
                    "SELECT 1 FROM suppliers WHERE name = ? COLLATE NOCASE AND id != ? LIMIT 1",
                    (name, supplier_id),
                ).fetchone()
                if duplicate is not None:
                    raise ForgeError("A supplier with that name already exists.")
                try:
                    conn.execute(
                        """
                        UPDATE suppliers
                        SET name = ?, contact_person = ?, phone = ?, address = ?,
                            notes = ?, is_active = ?,
                            updated_at = datetime('now', 'localtime')
                        WHERE id = ?
                        """,
                        (
                            name,
                            contact_person,
                            phone,
                            address,
                            notes,
                            1 if is_active else 0,
                            supplier_id,
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ForgeError("A supplier with that name already exists.") from exc
                self._audit.log(
                    "supplier.updated",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="supplier",
                    entity_id=supplier_id,
                    detail=(
                        f"name={name}, active={int(bool(is_active))}, "
                        f"was_active={int(bool(existing['is_active']))}"
                    ),
                    conn=conn,
                )
        return self.get_supplier(supplier_id)

    # -------------------------------------------------------------- purchases
    def get_purchase(self, purchase_id: int) -> Purchase:
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                _PURCHASE_SELECT + " WHERE p.id = ?", (purchase_id,)
            ).fetchone()
            if row is None:
                raise ForgeError("Purchase not found.")
            return self._hydrate(conn, row)

    @staticmethod
    def _hydrate(conn: sqlite3.Connection, row: Row) -> Purchase:
        items = conn.execute(
            "SELECT * FROM purchase_items WHERE purchase_id = ? ORDER BY id",
            (int(row["id"]),),
        ).fetchall()
        return Purchase(
            id=int(row["id"]),
            purchase_no=str(row["purchase_no"] or f"PUR-{int(row['id']):05d}"),
            supplier_id=int(row["supplier_id"]) if row["supplier_id"] is not None else None,
            supplier_name=str(row["supplier_name"]),
            invoice_ref=str(row["invoice_ref"]),
            paid_from=str(row["paid_from"] or "cash"),
            total_paisa=int(row["total_paisa"]),
            paid_paisa=int(row["paid_paisa"]),
            notes=str(row["notes"]),
            status=str(row["status"]),
            created_by=int(row["created_by"]) if row["created_by"] is not None else None,
            created_by_name=str(row["created_by_name"] or ""),
            created_at=str(row["created_at"]),
            posted_at=str(row["posted_at"] or row["created_at"]),
            void_reason=str(row["void_reason"] or ""),
            voided_at=str(row["voided_at"] or ""),
            items=tuple(PurchaseItem.from_row(item) for item in items),
        )

    def _normalise_items(
        self, conn: sqlite3.Connection, items: list[PurchaseItemInput]
    ) -> list[dict[str, object]]:
        if not items:
            raise ForgeError("Add at least one item to the purchase.")
        normalised: list[dict[str, object]] = []
        for item in items:
            if not isinstance(item, PurchaseItemInput):
                raise ForgeError("Invalid purchase item.")
            quantity = _whole(
                item.quantity, "Quantity must be a whole number greater than zero.", minimum=1
            )
            unit_cost = _whole(
                item.unit_cost_paisa, "Unit cost must be zero or more.", minimum=0
            )
            unit = _text(item.unit) or "pcs"
            description = _text(item.description)
            product_id: int | None = None
            if item.product_id not in (None, "", 0, "0"):
                try:
                    product_id = int(item.product_id)  # type: ignore[arg-type]
                except (TypeError, ValueError) as exc:
                    raise ForgeError("Select a valid product for the purchase line.") from exc
                product = conn.execute(
                    "SELECT id, name, is_active, made_to_order FROM products WHERE id = ?",
                    (product_id,),
                ).fetchone()
                if product is None:
                    raise ForgeError("Select a valid product for the purchase line.")
                if not product["is_active"]:
                    raise ForgeError(
                        f"{product['name']} is inactive. Reactivate it before buying stock for it."
                    )
                if product["made_to_order"]:
                    raise ForgeError(
                        f"{product['name']} is made to order and does not track stock. "
                        "Use a custom line or a stock product instead."
                    )
                if not description:
                    description = str(product["name"])
            if not description:
                raise ForgeError("Enter a description for each purchase item.")
            normalised.append(
                {
                    "product_id": product_id,
                    "description": description,
                    "quantity": quantity,
                    "unit": unit,
                    "unit_cost": unit_cost,
                    "line_total": quantity * unit_cost,
                }
            )
        return normalised

    def create_purchase(
        self,
        actor: object,
        *,
        items: list[PurchaseItemInput],
        supplier_id: object = None,
        supplier_name: str = "",
        invoice_ref: str = "",
        paid_from: str = "cash",
        notes: str = "",
    ) -> Purchase:
        require_permission(actor, "purchases.manage")
        actor_id, actor_name = _actor_fields(actor)
        if actor_id is None:
            raise ForgeError("Sign in before recording a purchase.")
        invoice_ref = _text(invoice_ref)
        notes = _text(notes)
        method = _text(paid_from).lower() or "cash"
        if method not in PAID_FROM_LABELS:
            raise ForgeError("Paid from must be cash, bank or credit.")

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                sid: int | None = None
                name = _text(supplier_name)
                if supplier_id not in (None, "", 0, "0"):
                    try:
                        sid = int(supplier_id)  # type: ignore[arg-type]
                    except (TypeError, ValueError) as exc:
                        raise ForgeError("Select a valid supplier.") from exc
                    supplier = conn.execute(
                        "SELECT * FROM suppliers WHERE id = ?", (sid,)
                    ).fetchone()
                    if supplier is None:
                        raise ForgeError("Select a valid supplier.")
                    if not supplier["is_active"]:
                        raise ForgeError("That supplier is inactive. Reactivate it first.")
                    name = str(supplier["name"])
                elif supplier_id in (None, "", 0, "0"):
                    sid = None
                if not name:
                    raise ForgeError("Select a supplier or enter a supplier name.")

                lines = self._normalise_items(conn, list(items))
                total = sum(int(line["line_total"]) for line in lines)  # type: ignore[arg-type]

                shift_id: int | None = None
                if method == "cash":
                    shift = conn.execute(
                        "SELECT id FROM shifts WHERE status = 'open' LIMIT 1"
                    ).fetchone()
                    if shift is None:
                        raise ForgeError(
                            "Open a register shift before paying for a purchase in cash."
                        )
                    shift_id = int(shift["id"])
                paid = 0 if method == "credit" else total

                cursor = conn.execute(
                    """
                    INSERT INTO purchases
                        (supplier_id, supplier_name, invoice_ref, total_paisa, paid_paisa,
                         notes, status, paid_from, created_by, posted_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'posted', ?, ?, datetime('now', 'localtime'))
                    """,
                    (sid, name, invoice_ref, total, paid, notes, method, actor_id),
                )
                purchase_id = int(cursor.lastrowid)
                purchase_no = f"PUR-{purchase_id:05d}"
                conn.execute(
                    "UPDATE purchases SET purchase_no = ? WHERE id = ?",
                    (purchase_no, purchase_id),
                )

                for line in lines:
                    product_id = line["product_id"]  # type: ignore[assignment]
                    quantity = int(line["quantity"])  # type: ignore[arg-type]
                    conn.execute(
                        """
                        INSERT INTO purchase_items
                            (purchase_id, product_id, description, quantity, unit,
                             unit_cost_paisa, line_total_paisa)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            purchase_id,
                            product_id,
                            line["description"],
                            quantity,
                            line["unit"],
                            line["unit_cost"],
                            line["line_total"],
                        ),
                    )
                    if product_id is None:
                        continue
                    product = conn.execute(
                        "SELECT stock_quantity FROM products WHERE id = ?", (product_id,)
                    ).fetchone()
                    after = int(product["stock_quantity"]) + quantity
                    conn.execute(
                        """
                        UPDATE products
                        SET stock_quantity = ?, updated_at = datetime('now', 'localtime')
                        WHERE id = ?
                        """,
                        (after, product_id),
                    )
                    conn.execute(
                        """
                        INSERT INTO inventory_movements
                            (product_id, change_qty, quantity_after, reason, reference_type,
                             reference_id, note, user_id)
                        VALUES (?, ?, ?, 'purchase', 'purchase', ?, ?, ?)
                        """,
                        (
                            product_id,
                            quantity,
                            after,
                            purchase_id,
                            f"Purchase {purchase_no} from {name}",
                            actor_id,
                        ),
                    )

                if method == "cash" and total > 0 and shift_id is not None:
                    conn.execute(
                        """
                        INSERT INTO cash_movements
                            (shift_id, movement_type, amount_paisa, reference_type,
                             reference_id, note, created_by)
                        VALUES (?, 'expense', ?, 'purchase', ?, ?, ?)
                        """,
                        (
                            shift_id,
                            -total,
                            purchase_id,
                            f"Cash purchase {purchase_no} from {name}",
                            actor_id,
                        ),
                    )

                self._audit.log(
                    "purchase.posted",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="purchase",
                    entity_id=purchase_id,
                    detail=(
                        f"purchase_no={purchase_no}, supplier={name}, total={format_amount(total)}, "
                        f"paid_from={method}, paid={format_amount(paid)}"
                    ),
                    conn=conn,
                )
        return self.get_purchase(purchase_id)

    def void_purchase(self, actor: object, purchase_id: int, reason: str) -> Purchase:
        require_permission(actor, "purchases.manage")
        reason = _text(reason)
        if not reason:
            raise ForgeError("Enter a reason for voiding the purchase.")
        actor_id, actor_name = _actor_fields(actor)
        if actor_id is None:
            raise ForgeError("Sign in before voiding a purchase.")

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT * FROM purchases WHERE id = ?", (purchase_id,)
                ).fetchone()
                if row is None:
                    raise ForgeError("Purchase not found.")
                if row["status"] == "void":
                    raise ForgeError("That purchase is already void.")
                if row["status"] != "posted":
                    raise ForgeError("Only posted purchases can be voided.")
                purchase_no = str(row["purchase_no"] or f"PUR-{purchase_id:05d}")
                items = conn.execute(
                    "SELECT * FROM purchase_items WHERE purchase_id = ? ORDER BY id",
                    (purchase_id,),
                ).fetchall()

                # Validate every product-linked stock reversal before changing anything.
                needed: dict[int, int] = {}
                for item in items:
                    if item["product_id"] is not None:
                        pid = int(item["product_id"])
                        needed[pid] = needed.get(pid, 0) + int(item["quantity"])
                products: dict[int, Row] = {}
                for pid, quantity in needed.items():
                    product = conn.execute(
                        """
                        SELECT id, name, stock_quantity, made_to_order
                        FROM products WHERE id = ?
                        """,
                        (pid,),
                    ).fetchone()
                    if product is None:
                        raise ForgeError(
                            "A product on this purchase no longer exists, so stock cannot be reversed."
                        )
                    if product["made_to_order"]:
                        # Stock was never added for a made-to-order product.
                        continue
                    if int(product["stock_quantity"]) < quantity:
                        raise ForgeError(
                            f"Not enough stock to void this purchase: {product['name']} has "
                            f"{product['stock_quantity']} in stock but the purchase added {quantity}."
                        )
                    products[pid] = product

                for pid, product in products.items():
                    quantity = needed[pid]
                    after = int(product["stock_quantity"]) - quantity
                    conn.execute(
                        """
                        UPDATE products
                        SET stock_quantity = ?, updated_at = datetime('now', 'localtime')
                        WHERE id = ?
                        """,
                        (after, pid),
                    )
                    conn.execute(
                        """
                        INSERT INTO inventory_movements
                            (product_id, change_qty, quantity_after, reason, reference_type,
                             reference_id, note, user_id)
                        VALUES (?, ?, ?, 'adjustment', 'purchase_void', ?, ?, ?)
                        """,
                        (
                            pid,
                            -quantity,
                            after,
                            purchase_id,
                            f"Void purchase {purchase_no}: {reason}",
                            actor_id,
                        ),
                    )

                paid = int(row["paid_paisa"])
                method = str(row["paid_from"] or "cash")
                shift_id: int | None = None
                if method == "cash" and paid > 0:
                    shift = conn.execute(
                        "SELECT id FROM shifts WHERE status = 'open' LIMIT 1"
                    ).fetchone()
                    if shift is None:
                        raise ForgeError(
                            "Open a register shift before voiding a cash purchase "
                            "(the paid cash must be refunded into the drawer)."
                        )
                    shift_id = int(shift["id"])
                    conn.execute(
                        """
                        INSERT INTO cash_movements
                            (shift_id, movement_type, amount_paisa, reference_type,
                             reference_id, note, created_by)
                        VALUES (?, 'deposit', ?, 'purchase_void', ?, ?, ?)
                        """,
                        (
                            shift_id,
                            paid,
                            purchase_id,
                            f"Refund for void purchase {purchase_no}: {reason}",
                            actor_id,
                        ),
                    )

                conn.execute(
                    """
                    UPDATE purchases
                    SET status = 'void', void_reason = ?, voided_at = datetime('now', 'localtime')
                    WHERE id = ? AND status = 'posted'
                    """,
                    (reason, purchase_id),
                )
                self._audit.log(
                    "purchase.voided",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="purchase",
                    entity_id=purchase_id,
                    detail=(
                        f"purchase_no={purchase_no}, reason={reason}, "
                        f"refund={format_amount(paid if method == 'cash' else 0)}"
                    ),
                    conn=conn,
                )
        return self.get_purchase(purchase_id)

    def list_purchases(
        self,
        actor: object,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        supplier_id: int | None = None,
        status: str | None = None,
        search: str | None = None,
        limit: int = 200,
    ) -> list[Purchase]:
        require_permission(actor, "purchases.manage")
        start = _date(date_from, "From date")
        end = _date(date_to, "To date")
        if start and end and start > end:
            raise ForgeError("From date cannot be after To date.")
        limit = max(1, min(int(limit), 1000))

        sql = _PURCHASE_SELECT + " WHERE 1 = 1"
        params: list[object] = []
        if start:
            sql += " AND date(COALESCE(p.posted_at, p.created_at)) >= ?"
            params.append(start)
        if end:
            sql += " AND date(COALESCE(p.posted_at, p.created_at)) <= ?"
            params.append(end)
        if supplier_id is not None:
            sql += " AND p.supplier_id = ?"
            params.append(int(supplier_id))
        if status:
            clean_status = _text(status).lower()
            if clean_status not in PURCHASE_STATUS_LABELS:
                raise ForgeError("Status must be posted or void.")
            sql += " AND p.status = ?"
            params.append(clean_status)
        needle = _text(search)
        if needle:
            sql += (
                " AND (p.purchase_no LIKE ? OR p.supplier_name LIKE ? "
                "OR p.invoice_ref LIKE ? OR p.notes LIKE ?)"
            )
            pattern = f"%{needle}%"
            params.extend([pattern, pattern, pattern, pattern])
        sql += " ORDER BY COALESCE(p.posted_at, p.created_at) DESC, p.id DESC LIMIT ?"
        params.append(limit)
        with closing(self._db.connect()) as conn:
            return [self._hydrate(conn, row) for row in conn.execute(sql, params)]

    # --------------------------------------------------------------- expenses
    def record_expense(
        self,
        actor: object,
        *,
        category: str,
        description: str,
        amount_paisa: object,
        paid_from: str = "cash",
        payee: str = "",
        notes: str = "",
    ) -> Expense:
        require_permission(actor, "purchases.manage")
        actor_id, actor_name = _actor_fields(actor)
        if actor_id is None:
            raise ForgeError("Sign in before recording an expense.")
        category = _text(category)
        if category not in EXPENSE_CATEGORIES:
            raise ForgeError(
                "Select a valid expense category: " + ", ".join(EXPENSE_CATEGORIES) + "."
            )
        description = _text(description)
        if not description:
            raise ForgeError("Enter an expense description.")
        amount = _whole(amount_paisa, "Expense amount must be greater than zero.", minimum=1)
        method = _text(paid_from).lower() or "cash"
        if method not in EXPENSE_PAID_FROM_LABELS:
            raise ForgeError("Paid from must be cash or bank.")
        payee = _text(payee)
        notes = _text(notes)

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                shift_id: int | None = None
                if method == "cash":
                    shift = conn.execute(
                        "SELECT id FROM shifts WHERE status = 'open' LIMIT 1"
                    ).fetchone()
                    if shift is None:
                        raise ForgeError(
                            "Open a register shift before recording a cash expense."
                        )
                    shift_id = int(shift["id"])
                cursor = conn.execute(
                    """
                    INSERT INTO expenses
                        (category, description, amount_paisa, paid_from, shift_id,
                         payee, notes, created_by)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        category,
                        description,
                        amount,
                        method,
                        shift_id,
                        payee,
                        notes,
                        actor_id,
                    ),
                )
                expense_id = int(cursor.lastrowid)
                if method == "cash" and shift_id is not None:
                    conn.execute(
                        """
                        INSERT INTO cash_movements
                            (shift_id, movement_type, amount_paisa, reference_type,
                             reference_id, note, created_by)
                        VALUES (?, 'expense', ?, 'expense', ?, ?, ?)
                        """,
                        (
                            shift_id,
                            -amount,
                            expense_id,
                            f"Expense: {category} - {description}",
                            actor_id,
                        ),
                    )
                self._audit.log(
                    "expense.recorded",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="expense",
                    entity_id=expense_id,
                    detail=(
                        f"category={category}, amount={format_amount(amount)}, "
                        f"paid_from={method}, description={description}"
                    ),
                    conn=conn,
                )
        return self.get_expense(expense_id)

    def get_expense(self, expense_id: int) -> Expense:
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                _EXPENSE_SELECT + " WHERE e.id = ?", (expense_id,)
            ).fetchone()
        if row is None:
            raise ForgeError("Expense not found.")
        return self._expense_from_row(row)

    @staticmethod
    def _expense_from_row(row: Row) -> Expense:
        return Expense(
            id=int(row["id"]),
            category=str(row["category"]),
            description=str(row["description"]),
            amount_paisa=int(row["amount_paisa"]),
            paid_from=str(row["paid_from"]),
            shift_id=int(row["shift_id"]) if row["shift_id"] is not None else None,
            payee=str(row["payee"]),
            notes=str(row["notes"]),
            created_by=int(row["created_by"]) if row["created_by"] is not None else None,
            created_by_name=str(row["created_by_name"] or ""),
            created_at=str(row["created_at"]),
        )

    def list_expenses(
        self,
        actor: object,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        paid_from: str | None = None,
        category: str | None = None,
        search: str | None = None,
        limit: int = 200,
    ) -> list[Expense]:
        require_permission(actor, "purchases.manage")
        start = _date(date_from, "From date")
        end = _date(date_to, "To date")
        if start and end and start > end:
            raise ForgeError("From date cannot be after To date.")
        limit = max(1, min(int(limit), 1000))

        sql = _EXPENSE_SELECT + " WHERE 1 = 1"
        params: list[object] = []
        if start:
            sql += " AND date(e.created_at) >= ?"
            params.append(start)
        if end:
            sql += " AND date(e.created_at) <= ?"
            params.append(end)
        method = _text(paid_from).lower()
        if method:
            if method not in EXPENSE_PAID_FROM_LABELS:
                raise ForgeError("Paid from must be cash or bank.")
            sql += " AND e.paid_from = ?"
            params.append(method)
        category_clean = _text(category)
        if category_clean:
            sql += " AND e.category = ?"
            params.append(category_clean)
        needle = _text(search)
        if needle:
            sql += (
                " AND (e.description LIKE ? OR e.category LIKE ? OR e.payee LIKE ? "
                "OR e.notes LIKE ?)"
            )
            pattern = f"%{needle}%"
            params.extend([pattern, pattern, pattern, pattern])
        sql += " ORDER BY e.created_at DESC, e.id DESC LIMIT ?"
        params.append(limit)
        with closing(self._db.connect()) as conn:
            return [self._expense_from_row(row) for row in conn.execute(sql, params)]
