"""Orders, payments and sales records.

Business rules:
- A sale is completed atomically in ``checkout``: stock is deducted, inventory
  movements, payment rows, cash-register movements, credit balances and the
  order status are all written in one transaction.
- Tender amounts must add up to the order total. Cash payments capture the
  amount handed over and any change; change is never counted as revenue.
- A credit (udhaar) payment requires a registered, non-default customer and
  increases that customer's outstanding balance by the credit amount.
- Once an order is completed it is never edited or deleted. Open orders can be
  edited, and cancelled only with a reason (which frees any dine-in table).
- Only one open order may exist per dining table and one open shift may exist.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from sqlite3 import Row

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.core.money import format_amount, format_money
from forgepos.modules.auth.permissions import require_permission
from forgepos.modules.customers.service import WALK_IN_ID
from forgepos.modules.settings.service import SettingsService

ORDER_TYPE_LABELS: dict[str, str] = {
    "takeaway": "Takeaway",
    "delivery": "Delivery",
    "dine_in": "Dine-in",
}

PAYMENT_METHOD_LABELS: dict[str, str] = {
    "cash": "Cash",
    "card": "Card",
    "bank": "Bank Transfer",
    "credit": "Credit (Udhaar)",
}

ORDER_STATUS_LABELS: dict[str, str] = {
    "open": "Open",
    "completed": "Completed",
    "cancelled": "Cancelled",
}


# --------------------------------------------------------------------- models
@dataclass(frozen=True)
class TableInfo:
    id: int
    name: str
    capacity: int
    is_active: bool
    open_order_id: int | None = None
    open_order_no: str = ""

    @property
    def is_occupied(self) -> bool:
        return self.open_order_id is not None


@dataclass(frozen=True)
class OrderItem:
    id: int
    product_id: int | None
    product_name: str
    sku: str
    unit_price_paisa: int
    quantity: int
    line_total_paisa: int
    notes: str


@dataclass(frozen=True)
class Payment:
    id: int
    method: str
    amount_paisa: int
    reference: str
    received_paisa: int | None
    change_paisa: int
    created_at: str

    @property
    def method_label(self) -> str:
        return PAYMENT_METHOD_LABELS.get(self.method, self.method.title())


@dataclass(frozen=True)
class Order:
    id: int
    order_no: str
    invoice_no: str | None
    order_type: str
    status: str
    table_id: int | None
    table_name: str
    customer_id: int | None
    customer_name: str
    customer_phone: str
    delivery_address: str
    delivery_charge_paisa: int
    notes: str
    subtotal_paisa: int
    discount_paisa: int
    tax_paisa: int
    total_paisa: int
    paid_paisa: int
    due_paisa: int
    shift_id: int | None
    created_by: int
    cashier_name: str
    created_at: str
    updated_at: str
    completed_at: str | None
    cancelled_at: str | None
    cancel_reason: str
    payment_summary: str
    items: tuple[OrderItem, ...] = field(default_factory=tuple)
    payments: tuple[Payment, ...] = field(default_factory=tuple)

    # ---- display helpers -------------------------------------------------
    @property
    def order_type_label(self) -> str:
        return ORDER_TYPE_LABELS.get(self.order_type, self.order_type.replace("_", "-").title())

    @property
    def status_label(self) -> str:
        return ORDER_STATUS_LABELS.get(self.status, self.status.title())

    @property
    def display_ref(self) -> str:
        return self.invoice_no or self.order_no or f"Order #{self.id}"

    @property
    def customer_display(self) -> str:
        return self.customer_name or "Walk-in Customer"

    @property
    def table_display(self) -> str:
        return self.table_name or "—"

    @property
    def payment_status(self) -> str:
        if self.status == "completed":
            return "Paid" if self.due_paisa == 0 else "Credit due"
        if self.status == "open":
            return "Unpaid"
        return "Cancelled"

    @property
    def total_quantity(self) -> int:
        return sum(item.quantity for item in self.items)

    @property
    def is_credit_sale(self) -> bool:
        return self.status == "completed" and self.due_paisa > 0


@dataclass(frozen=True)
class CartItemInput:
    product_id: int
    quantity: int = 1
    notes: str = ""


@dataclass(frozen=True)
class PaymentInput:
    method: str
    amount_paisa: int
    reference: str = ""
    received_paisa: int | None = None


# --------------------------------------------------------------------- helpers
def _actor_fields(actor: object) -> tuple[int | None, str | None]:
    return getattr(actor, "id", None), getattr(actor, "username", None)


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _compute_tax(taxable_paisa: int, settings: dict[str, str]) -> int:
    """Tax on the discounted subtotal, rounded to the nearest paisa (half up)."""
    if settings.get("tax_enabled") != "1":
        return 0
    try:
        percent = Decimal(str(settings.get("tax_percent", "0") or "0"))
    except InvalidOperation:
        return 0
    if not percent.is_finite() or percent <= 0 or taxable_paisa <= 0:
        return 0
    tax = (Decimal(taxable_paisa) * percent / Decimal(100)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    return int(tax)


_ORDER_SELECT = """
    SELECT o.*, t.name AS table_name, u.full_name AS cashier_name
    FROM orders o
    LEFT JOIN dining_tables t ON t.id = o.table_id
    LEFT JOIN users u ON u.id = o.created_by
"""


def _hydrate_order(conn: sqlite3.Connection, row: Row) -> Order:
    order_id = int(row["id"])
    items = tuple(
        OrderItem(
            id=int(item["id"]),
            product_id=int(item["product_id"]) if item["product_id"] is not None else None,
            product_name=str(item["product_name"]),
            sku=str(item["sku"]),
            unit_price_paisa=int(item["unit_price_paisa"]),
            quantity=int(item["quantity"]),
            line_total_paisa=int(item["line_total_paisa"]),
            notes=str(item["notes"]),
        )
        for item in conn.execute("SELECT * FROM order_items WHERE order_id = ? ORDER BY id", (order_id,))
    )
    payments = tuple(
        Payment(
            id=int(pay["id"]),
            method=str(pay["method"]),
            amount_paisa=int(pay["amount_paisa"]),
            reference=str(pay["reference"]),
            received_paisa=int(pay["received_paisa"]) if pay["received_paisa"] is not None else None,
            change_paisa=int(pay["change_paisa"]),
            created_at=str(pay["created_at"]),
        )
        for pay in conn.execute("SELECT * FROM payments WHERE order_id = ? ORDER BY id", (order_id,))
    )
    return Order(
        id=order_id,
        order_no=str(row["order_no"] or ""),
        invoice_no=row["invoice_no"],
        order_type=str(row["order_type"]),
        status=str(row["status"]),
        table_id=int(row["table_id"]) if row["table_id"] is not None else None,
        table_name=str(row["table_name"] or ""),
        customer_id=int(row["customer_id"]) if row["customer_id"] is not None else None,
        customer_name=str(row["customer_name"]),
        customer_phone=str(row["customer_phone"]),
        delivery_address=str(row["delivery_address"]),
        delivery_charge_paisa=int(row["delivery_charge_paisa"]),
        notes=str(row["notes"]),
        subtotal_paisa=int(row["subtotal_paisa"]),
        discount_paisa=int(row["discount_paisa"]),
        tax_paisa=int(row["tax_paisa"]),
        total_paisa=int(row["total_paisa"]),
        paid_paisa=int(row["paid_paisa"]),
        due_paisa=int(row["due_paisa"]),
        shift_id=int(row["shift_id"]) if row["shift_id"] is not None else None,
        created_by=int(row["created_by"]),
        cashier_name=str(row["cashier_name"] or ""),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        completed_at=row["completed_at"],
        cancelled_at=row["cancelled_at"],
        cancel_reason=str(row["cancel_reason"]),
        payment_summary=str(row["payment_summary"]),
        items=items,
        payments=payments,
    )


def _validate_date(value: object, label: str) -> str | None:
    text = _text(value)
    if not text:
        return None
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError as exc:
        raise ForgeError(f"{label} must use the YYYY-MM-DD format.") from exc
    return text


def _positive_int(value: object, message: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ForgeError(message)
    return value


def _non_negative_int(value: object, message: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ForgeError(message)
    return value


class OrderService:
    def __init__(
        self,
        db: Database,
        audit: AuditRepository | None = None,
        settings: SettingsService | None = None,
    ) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)
        self._settings = settings or SettingsService(db, self._audit)

    # ------------------------------------------------------------------- reads
    def get_order(self, order_id: int) -> Order:
        with closing(self._db.connect()) as conn:
            row = conn.execute(_ORDER_SELECT + " WHERE o.id = ?", (order_id,)).fetchone()
            if row is None:
                raise ForgeError("Order not found.")
            return _hydrate_order(conn, row)

    def list_tables(self) -> list[TableInfo]:
        with closing(self._db.connect()) as conn:
            rows = conn.execute(
                """
                SELECT t.*, o.id AS open_order_id, o.order_no AS open_order_no
                FROM dining_tables t
                LEFT JOIN orders o ON o.table_id = t.id AND o.status = 'open'
                WHERE t.is_active = 1
                ORDER BY t.name
                """
            ).fetchall()
        return [
            TableInfo(
                id=int(row["id"]),
                name=str(row["name"]),
                capacity=int(row["capacity"]),
                is_active=bool(row["is_active"]),
                open_order_id=int(row["open_order_id"]) if row["open_order_id"] is not None else None,
                open_order_no=str(row["open_order_no"] or ""),
            )
            for row in rows
        ]

    def get_open_order_for_table(self, table_id: int) -> Order | None:
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                _ORDER_SELECT + " WHERE o.table_id = ? AND o.status = 'open' LIMIT 1",
                (table_id,),
            ).fetchone()
            if row is None:
                return None
            return _hydrate_order(conn, row)

    def list_open_orders(self, order_type: str | None = None) -> list[Order]:
        sql = _ORDER_SELECT + " WHERE o.status = 'open'"
        params: list[object] = []
        if order_type is not None:
            if order_type not in ORDER_TYPE_LABELS:
                raise ForgeError("Select a valid order type.")
            sql += " AND o.order_type = ?"
            params.append(order_type)
        sql += " ORDER BY o.created_at, o.id"
        with closing(self._db.connect()) as conn:
            return [_hydrate_order(conn, row) for row in conn.execute(sql, params)]

    def list_recent_completed(self, limit: int = 10, order_type: str | None = None) -> list[Order]:
        limit = max(1, min(int(limit), 100))
        sql = _ORDER_SELECT + " WHERE o.status = 'completed'"
        params: list[object] = []
        if order_type is not None:
            if order_type not in ORDER_TYPE_LABELS:
                raise ForgeError("Select a valid order type.")
            sql += " AND o.order_type = ?"
            params.append(order_type)
        sql += " ORDER BY o.completed_at DESC, o.id DESC LIMIT ?"
        params.append(limit)
        with closing(self._db.connect()) as conn:
            return [_hydrate_order(conn, row) for row in conn.execute(sql, params)]

    def list_sales(
        self,
        actor: object,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        search: str | None = None,
        order_type: str | None = None,
        limit: int = 200,
    ) -> list[Order]:
        require_permission(actor, "sales.view")
        start = _validate_date(date_from, "From date")
        end = _validate_date(date_to, "To date")
        if start and end and start > end:
            raise ForgeError("From date cannot be after To date.")
        limit = max(1, min(int(limit), 1000))

        sql = _ORDER_SELECT + " WHERE o.status = 'completed'"
        params: list[object] = []
        if start:
            sql += " AND date(o.completed_at) >= ?"
            params.append(start)
        if end:
            sql += " AND date(o.completed_at) <= ?"
            params.append(end)
        if order_type:
            if order_type not in ORDER_TYPE_LABELS:
                raise ForgeError("Select a valid order type.")
            sql += " AND o.order_type = ?"
            params.append(order_type)
        needle = _text(search)
        if needle:
            like = f"%{needle}%"
            sql += (
                " AND (o.invoice_no LIKE ? OR o.order_no LIKE ? OR o.customer_name LIKE ?"
                " OR o.customer_phone LIKE ? OR t.name LIKE ?)"
            )
            params.extend([like, like, like, like, like])
        sql += " ORDER BY o.completed_at DESC, o.id DESC LIMIT ?"
        params.append(limit)
        with closing(self._db.connect()) as conn:
            return [_hydrate_order(conn, row) for row in conn.execute(sql, params)]

    def dashboard_stats(self) -> dict[str, object]:
        """Read-only operational summary computed from recorded transactions."""
        with closing(self._db.connect()) as conn:
            today = conn.execute(
                """
                SELECT COUNT(*) AS order_count, COALESCE(SUM(total_paisa), 0) AS total
                FROM orders
                WHERE status = 'completed' AND date(completed_at) = date('now', 'localtime')
                """
            ).fetchone()
            by_method: dict[str, int] = {method: 0 for method in PAYMENT_METHOD_LABELS}
            for row in conn.execute(
                """
                SELECT p.method, COALESCE(SUM(p.amount_paisa), 0) AS total
                FROM payments p JOIN orders o ON o.id = p.order_id
                WHERE o.status = 'completed' AND date(o.completed_at) = date('now', 'localtime')
                GROUP BY p.method
                """
            ):
                by_method[str(row["method"])] = int(row["total"])

            open_orders = int(
                conn.execute("SELECT COUNT(*) FROM orders WHERE status = 'open'").fetchone()[0]
            )
            open_types = {
                str(row["order_type"]): int(row["total"])
                for row in conn.execute(
                    "SELECT order_type, COUNT(*) AS total FROM orders WHERE status = 'open' GROUP BY order_type"
                )
            }
            occupied_tables = int(
                conn.execute(
                    "SELECT COUNT(*) FROM orders WHERE status = 'open' AND order_type = 'dine_in' AND table_id IS NOT NULL"
                ).fetchone()[0]
            )
            active_products = int(
                conn.execute("SELECT COUNT(*) FROM products WHERE is_active = 1").fetchone()[0]
            )
            out_of_stock = int(
                conn.execute(
                    "SELECT COUNT(*) FROM products "
                    "WHERE is_active = 1 AND made_to_order = 0 AND stock_quantity <= 0"
                ).fetchone()[0]
            )
            active_customers = int(
                conn.execute(
                    "SELECT COUNT(*) FROM customers WHERE is_active = 1 AND is_default = 0"
                ).fetchone()[0]
            )
            credit_outstanding = int(
                conn.execute(
                    "SELECT COALESCE(SUM(balance_paisa), 0) FROM customers WHERE balance_paisa > 0"
                ).fetchone()[0]
            )

        return {
            "today_total_paisa": int(today["total"]),
            "today_order_count": int(today["order_count"]),
            "today_payments": by_method,
            "open_orders": open_orders,
            "open_takeaway": open_types.get("takeaway", 0),
            "open_delivery": open_types.get("delivery", 0),
            "open_dine_in": open_types.get("dine_in", 0),
            "occupied_tables": occupied_tables,
            "active_products": active_products,
            "out_of_stock": out_of_stock,
            "active_customers": active_customers,
            "credit_outstanding_paisa": credit_outstanding,
        }

    def dashboard_charts(self) -> dict[str, object]:
        """Read-only chart series for the dashboard.

        Returns the last seven days of completed sales, today's payment mix,
        today's order-type mix and today's top five products by quantity.
        """
        today = datetime.now().date()
        days = [today - timedelta(days=offset) for offset in range(6, -1, -1)]
        start = days[0].isoformat()
        end = today.isoformat()
        with closing(self._db.connect()) as conn:
            totals = {
                str(row["day"]): (int(row["total"]), int(row["orders"]))
                for row in conn.execute(
                    """
                    SELECT date(completed_at) AS day, COALESCE(SUM(total_paisa), 0) AS total,
                           COUNT(*) AS orders
                    FROM orders
                    WHERE status = 'completed' AND date(completed_at) BETWEEN ? AND ?
                    GROUP BY date(completed_at)
                    """,
                    (start, end),
                )
            }
            payment_rows = conn.execute(
                """
                SELECT p.method, COALESCE(SUM(p.amount_paisa), 0) AS total
                FROM payments p JOIN orders o ON o.id = p.order_id
                WHERE o.status = 'completed' AND date(o.completed_at) = date('now', 'localtime')
                GROUP BY p.method
                """
            ).fetchall()
            type_rows = conn.execute(
                """
                SELECT order_type, COUNT(*) AS orders, COALESCE(SUM(total_paisa), 0) AS total
                FROM orders
                WHERE status = 'completed' AND date(completed_at) = date('now', 'localtime')
                GROUP BY order_type
                """
            ).fetchall()
            product_rows = conn.execute(
                """
                SELECT oi.product_name AS name, SUM(oi.quantity) AS qty,
                       SUM(oi.line_total_paisa) AS total
                FROM order_items oi JOIN orders o ON o.id = oi.order_id
                WHERE o.status = 'completed' AND date(o.completed_at) = date('now', 'localtime')
                GROUP BY oi.product_name
                ORDER BY qty DESC, total DESC, oi.product_name COLLATE NOCASE
                LIMIT 5
                """
            ).fetchall()

        trend = []
        for day in days:
            total, count = totals.get(day.isoformat(), (0, 0))
            trend.append(
                {
                    "date": day.isoformat(),
                    "label": day.strftime("%a %d"),
                    "total_paisa": total,
                    "order_count": count,
                }
            )
        payment_totals = {method: 0 for method in PAYMENT_METHOD_LABELS}
        for row in payment_rows:
            payment_totals[str(row["method"])] = int(row["total"])
        type_map = {
            str(row["order_type"]): (int(row["orders"]), int(row["total"]))
            for row in type_rows
        }
        order_type_mix = [
            {
                "order_type": key,
                "label": ORDER_TYPE_LABELS[key],
                "count": type_map.get(key, (0, 0))[0],
                "total_paisa": type_map.get(key, (0, 0))[1],
            }
            for key in ORDER_TYPE_LABELS
        ]
        top_products = [
            {
                "name": str(row["name"]),
                "quantity": int(row["qty"]),
                "total_paisa": int(row["total"]),
            }
            for row in product_rows
        ]
        return {
            "trend": trend,
            "payment_mix": [
                {
                    "method": key,
                    "label": label,
                    "amount_paisa": payment_totals.get(key, 0),
                }
                for key, label in PAYMENT_METHOD_LABELS.items()
            ],
            "order_type_mix": order_type_mix,
            "top_products": top_products,
        }

    def quote_totals(
        self,
        *,
        subtotal_paisa: int,
        discount_paisa: int = 0,
        delivery_charge_paisa: int = 0,
    ) -> dict[str, int]:
        """Preview order totals using the current tax settings (no writes)."""
        subtotal = _non_negative_int(subtotal_paisa, "Subtotal must be zero or more.")
        discount = _non_negative_int(discount_paisa, "Discount must be zero or more.")
        delivery = _non_negative_int(delivery_charge_paisa, "Delivery charge must be zero or more.")
        if discount > subtotal:
            raise ForgeError("Discount cannot be more than the subtotal.")
        tax = _compute_tax(subtotal - discount, self._settings.get_all())
        return {
            "subtotal_paisa": subtotal,
            "discount_paisa": discount,
            "delivery_charge_paisa": delivery,
            "tax_paisa": tax,
            "total_paisa": subtotal - discount + delivery + tax,
        }

    # ------------------------------------------------------------------ writes
    def save_order(
        self,
        actor: object,
        *,
        order_type: str,
        items: list[CartItemInput],
        order_id: int | None = None,
        customer_id: int | None = None,
        table_id: int | None = None,
        customer_name: str = "",
        customer_phone: str = "",
        delivery_address: str = "",
        delivery_charge_paisa: int = 0,
        notes: str = "",
        discount_paisa: int = 0,
    ) -> Order:
        """Create a running order, or replace an existing open order's contents."""
        require_permission(actor, "pos.use")
        if order_id is not None:
            require_permission(actor, "orders.manage")

        if order_type not in ORDER_TYPE_LABELS:
            raise ForgeError("Select a valid order type (Takeaway, Delivery or Dine-in).")
        if not items:
            raise ForgeError("Add at least one product to the order.")
        discount = _non_negative_int(discount_paisa, "Discount must be zero or more.")
        delivery_charge = _non_negative_int(
            delivery_charge_paisa, "Delivery charge must be zero or more."
        )
        customer_name = _text(customer_name)
        customer_phone = _text(customer_phone)
        delivery_address = _text(delivery_address)
        notes = _text(notes)
        actor_id, actor_name = _actor_fields(actor)
        if actor_id is None:
            raise ForgeError("Sign in before saving an order.")

        # Validate and merge cart inputs: identical product + note lines combine.
        merged: dict[tuple[int, str], int] = {}
        for raw in items:
            if not isinstance(raw, CartItemInput):
                raise ForgeError("Invalid cart item.")
            quantity = _positive_int(
                raw.quantity, "Item quantities must be whole numbers greater than zero."
            )
            try:
                product_id = int(raw.product_id)
            except (TypeError, ValueError) as exc:
                raise ForgeError("Invalid cart item.") from exc
            key = (product_id, _text(raw.notes))
            merged[key] = merged.get(key, 0) + quantity

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                open_shift = conn.execute(
                    "SELECT id FROM shifts WHERE status = 'open' LIMIT 1"
                ).fetchone()
                if open_shift is None:
                    raise ForgeError("Open a register shift before taking orders.")

                existing: Row | None = None
                if order_id is not None:
                    existing = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
                    if existing is None:
                        raise ForgeError("Order not found.")
                    if existing["status"] != "open":
                        raise ForgeError(
                            "Only open orders can be edited. Completed sales are never changed."
                        )

                # ---- customer ------------------------------------------------
                customer: Row | None = None
                cid: int | None = None
                if customer_id not in (None, "", 0, "0"):
                    try:
                        cid = int(customer_id)  # type: ignore[arg-type]
                    except (TypeError, ValueError) as exc:
                        raise ForgeError("Select a valid customer.") from exc
                    customer = conn.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone()
                    if customer is None:
                        raise ForgeError("Select a valid customer.")
                    if not customer["is_active"]:
                        raise ForgeError("That customer account is inactive.")
                    customer_name = customer_name or str(customer["name"])
                    customer_phone = customer_phone or str(customer["phone"])

                # ---- order type specific fields -------------------------------
                tid: int | None = None
                if order_type != "delivery":
                    # Delivery fields only apply to delivery orders and are never carried over.
                    delivery_address = ""
                    delivery_charge = 0
                if order_type == "dine_in":
                    if table_id in (None, "", 0, "0"):
                        raise ForgeError("Select a table for a dine-in order.")
                    try:
                        tid = int(table_id)  # type: ignore[arg-type]
                    except (TypeError, ValueError) as exc:
                        raise ForgeError("Select a valid table.") from exc
                    table = conn.execute("SELECT * FROM dining_tables WHERE id = ?", (tid,)).fetchone()
                    if table is None or not table["is_active"]:
                        raise ForgeError("Select a valid active table.")
                    clash = conn.execute(
                        """
                        SELECT order_no FROM orders
                        WHERE table_id = ? AND status = 'open' AND id != ?
                        LIMIT 1
                        """,
                        (tid, order_id if order_id is not None else -1),
                    ).fetchone()
                    if clash is not None:
                        raise ForgeError(
                            f"Table {table['name']} already has an open order ({clash['order_no']}). "
                            "Open that order instead."
                        )
                else:
                    tid = None
                    if order_type == "delivery":
                        if customer is not None:
                            delivery_address = delivery_address or str(customer["address"])
                        if not customer_name:
                            raise ForgeError("Customer name is required for delivery orders.")
                        if not customer_phone:
                            raise ForgeError("Phone number is required for delivery orders.")
                        if not delivery_address:
                            raise ForgeError("Delivery address is required for delivery orders.")

                # ---- products, prices and stock --------------------------------
                product_rows: dict[int, Row] = {}
                for pid in {pid for pid, _note in merged}:
                    row = conn.execute("SELECT * FROM products WHERE id = ?", (pid,)).fetchone()
                    if row is None or not row["is_active"]:
                        raise ForgeError(
                            "One of the products is no longer available. Remove it from the order."
                        )
                    product_rows[pid] = row

                required_by_product: dict[int, int] = {}
                for (pid, _note), quantity in merged.items():
                    required_by_product[pid] = required_by_product.get(pid, 0) + quantity
                for pid, required in required_by_product.items():
                    if product_rows[pid]["made_to_order"]:
                        continue
                    available = int(product_rows[pid]["stock_quantity"])
                    if required > available:
                        raise ForgeError(
                            f"Not enough stock for {product_rows[pid]['name']}. "
                            f"Available: {available}, requested: {required}."
                        )

                # Lines that already exist on a running order keep their captured price.
                held_prices: dict[int, int] = {}
                if existing is not None:
                    for row in conn.execute(
                        "SELECT product_id, unit_price_paisa FROM order_items WHERE order_id = ? ORDER BY id",
                        (existing["id"],),
                    ):
                        if row["product_id"] is not None:
                            held_prices.setdefault(int(row["product_id"]), int(row["unit_price_paisa"]))

                lines: list[tuple[int, str, str, str, int, int, int]] = []
                subtotal = 0
                for (pid, note), quantity in merged.items():
                    product = product_rows[pid]
                    unit_price = held_prices.get(pid, int(product["price_paisa"]))
                    line_total = unit_price * quantity
                    subtotal += line_total
                    lines.append(
                        (
                            pid,
                            str(product["name"]),
                            str(product["sku"]),
                            note,
                            unit_price,
                            quantity,
                            line_total,
                        )
                    )

                if discount > subtotal:
                    raise ForgeError("Discount cannot be more than the subtotal.")
                tax = _compute_tax(subtotal - discount, self._settings.get_all())
                total = subtotal - discount + delivery_charge + tax

                if existing is None:
                    cursor = conn.execute(
                        """
                        INSERT INTO orders
                            (order_type, status, table_id, customer_id, customer_name,
                             customer_phone, delivery_address, delivery_charge_paisa, notes,
                             subtotal_paisa, discount_paisa, tax_paisa, total_paisa, created_by)
                        VALUES (?, 'open', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            order_type,
                            tid,
                            cid,
                            customer_name,
                            customer_phone,
                            delivery_address,
                            delivery_charge,
                            notes,
                            subtotal,
                            discount,
                            tax,
                            total,
                            actor_id,
                        ),
                    )
                    saved_id = int(cursor.lastrowid)
                    order_no = f"ORD-{saved_id:05d}"
                    conn.execute("UPDATE orders SET order_no = ? WHERE id = ?", (order_no, saved_id))
                    action = "order.created"
                else:
                    saved_id = int(existing["id"])
                    order_no = str(existing["order_no"])
                    conn.execute(
                        """
                        UPDATE orders
                        SET order_type = ?, table_id = ?, customer_id = ?, customer_name = ?,
                            customer_phone = ?, delivery_address = ?,
                            delivery_charge_paisa = ?, notes = ?, subtotal_paisa = ?,
                            discount_paisa = ?, tax_paisa = ?, total_paisa = ?,
                            updated_at = datetime('now', 'localtime')
                        WHERE id = ? AND status = 'open'
                        """,
                        (
                            order_type,
                            tid,
                            cid,
                            customer_name,
                            customer_phone,
                            delivery_address,
                            delivery_charge,
                            notes,
                            subtotal,
                            discount,
                            tax,
                            total,
                            saved_id,
                        ),
                    )
                    conn.execute("DELETE FROM order_items WHERE order_id = ?", (saved_id,))
                    action = "order.updated"

                for pid, product_name, sku, note, unit_price, quantity, line_total in lines:
                    conn.execute(
                        """
                        INSERT INTO order_items
                            (order_id, product_id, product_name, sku, unit_price_paisa,
                             quantity, line_total_paisa, notes)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (saved_id, pid, product_name, sku, unit_price, quantity, line_total, note),
                    )

                self._audit.log(
                    action,
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="order",
                    entity_id=saved_id,
                    detail=(
                        f"order_no={order_no}, type={order_type}, total={format_amount(total)}"
                    ),
                    conn=conn,
                )
        return self.get_order(saved_id)

    def checkout(
        self,
        actor: object,
        order_id: int,
        payments: list[PaymentInput],
        *,
        customer_id: int | None = None,
    ) -> Order:
        """Complete a sale atomically: stock, payments, cash drawer, credit and invoice.

        ``customer_id`` optionally sets or replaces the customer on the order at
        payment time (used when a credit/udhaar sale picks the customer in the
        checkout popup instead of on the POS screen).
        """
        require_permission(actor, "pos.use")
        actor_id, actor_name = _actor_fields(actor)
        if actor_id is None:
            raise ForgeError("Sign in before taking payments.")

        normalised: list[dict[str, object]] = []
        for payment in payments:
            if not isinstance(payment, PaymentInput):
                raise ForgeError("Invalid payment.")
            if payment.method not in PAYMENT_METHOD_LABELS:
                raise ForgeError("Select a valid payment method.")
            amount = _positive_int(payment.amount_paisa, "Each payment amount must be greater than zero.")
            reference = _text(payment.reference)
            received: int | None = None
            change = 0
            if payment.method == "cash":
                received = amount if payment.received_paisa is None else payment.received_paisa
                if isinstance(received, bool) or not isinstance(received, int):
                    raise ForgeError("Cash received must be a whole number of paisa.")
                if received < amount:
                    raise ForgeError("Cash received cannot be less than the cash payment amount.")
                change = received - amount
            normalised.append(
                {
                    "method": payment.method,
                    "amount": amount,
                    "reference": reference,
                    "received": received,
                    "change": change,
                }
            )

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
                if row is None:
                    raise ForgeError("Order not found.")
                if row["status"] == "completed":
                    raise ForgeError(
                        f"Order {row['order_no']} is already completed (invoice {row['invoice_no']})."
                    )
                if row["status"] != "open":
                    raise ForgeError("Only open orders can be checked out.")

                shift = conn.execute("SELECT id FROM shifts WHERE status = 'open' LIMIT 1").fetchone()
                if shift is None:
                    raise ForgeError("Open a register shift before taking payments.")
                shift_id = int(shift["id"])

                order_no = str(row["order_no"] or f"ORD-{int(row['id']):05d}")
                invoice_no = f"INV-{order_id:05d}"
                total = int(row["total_paisa"])
                effective_customer_id = (
                    int(row["customer_id"]) if row["customer_id"] is not None else None
                )
                symbol = self._settings.get("currency_symbol") or "Rs."

                if total > 0 and not normalised:
                    raise ForgeError("Add at least one payment before completing the sale.")
                payment_total = sum(int(p["amount"]) for p in normalised)  # type: ignore[arg-type]
                if payment_total != total:
                    raise ForgeError(
                        f"Payments must equal the order total of {format_money(total, symbol)}. "
                        f"Entered: {format_money(payment_total, symbol)}."
                    )

                customer_row: Row | None = None
                if customer_id is not None:
                    try:
                        override_id = int(customer_id)
                    except (TypeError, ValueError) as exc:
                        raise ForgeError("Select a valid customer.") from exc
                    customer_row = conn.execute(
                        "SELECT * FROM customers WHERE id = ?", (override_id,)
                    ).fetchone()
                    if (
                        customer_row is None
                        or customer_row["is_default"]
                        or override_id == WALK_IN_ID
                    ):
                        raise ForgeError(
                            "Select a registered customer. The Walk-in Customer cannot have credit (udhaar)."
                        )
                    if not customer_row["is_active"]:
                        raise ForgeError(
                            "That customer account is inactive, so credit cannot be given."
                        )
                    effective_customer_id = override_id
                    conn.execute(
                        """
                        UPDATE orders
                        SET customer_id = ?, customer_name = ?, customer_phone = ?,
                            updated_at = datetime('now', 'localtime')
                        WHERE id = ?
                        """,
                        (
                            override_id,
                            str(customer_row["name"]),
                            str(customer_row["phone"]),
                            order_id,
                        ),
                    )

                credit_total = sum(
                    int(p["amount"]) for p in normalised if p["method"] == "credit"  # type: ignore[arg-type]
                )
                if credit_total > 0:
                    if effective_customer_id is None:
                        raise ForgeError(
                            "Credit sales need a registered customer. Select or add a customer instead of Walk-in Customer."
                        )
                    if customer_row is None or int(customer_row["id"]) != effective_customer_id:
                        customer_row = conn.execute(
                            "SELECT * FROM customers WHERE id = ?", (effective_customer_id,)
                        ).fetchone()
                    if (
                        customer_row is None
                        or customer_row["is_default"]
                        or effective_customer_id == WALK_IN_ID
                    ):
                        raise ForgeError(
                            "Credit sales need a registered customer. Select or add a customer instead of Walk-in Customer."
                        )
                    if not customer_row["is_active"]:
                        raise ForgeError("That customer account is inactive, so credit cannot be given.")

                # ---- stock check and deduction --------------------------------
                items = conn.execute(
                    "SELECT * FROM order_items WHERE order_id = ? ORDER BY id", (order_id,)
                ).fetchall()
                if not items:
                    raise ForgeError("Add at least one product before taking payment.")
                required: dict[int, int] = {}
                for item in items:
                    if item["product_id"] is None:
                        continue
                    pid = int(item["product_id"])
                    required[pid] = required.get(pid, 0) + int(item["quantity"])
                product_stock: dict[int, int] = {}
                for pid, quantity in required.items():
                    product = conn.execute(
                        """
                        SELECT name, stock_quantity, is_active, made_to_order
                        FROM products WHERE id = ?
                        """,
                        (pid,),
                    ).fetchone()
                    if product is None or not product["is_active"]:
                        raise ForgeError(
                            f"One of the products on this order is no longer available (item #{pid})."
                        )
                    if product["made_to_order"]:
                        continue
                    if quantity > int(product["stock_quantity"]):
                        raise ForgeError(
                            f"Not enough stock for {product['name']}. Available: {product['stock_quantity']}, "
                            f"required: {quantity}."
                        )
                    product_stock[pid] = int(product["stock_quantity"])

                for pid, stock_before in product_stock.items():
                    quantity = required[pid]
                    after = stock_before - quantity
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
                        VALUES (?, ?, ?, 'sale', 'order', ?, ?, ?)
                        """,
                        (pid, -quantity, after, order_id, f"Sale {order_no}", actor_id),
                    )

                # ---- customer credit -------------------------------------------
                if credit_total > 0 and customer_row is not None:
                    new_balance = int(customer_row["balance_paisa"]) + credit_total
                    conn.execute(
                        """
                        UPDATE customers
                        SET balance_paisa = ?, updated_at = datetime('now', 'localtime')
                        WHERE id = ?
                        """,
                        (new_balance, effective_customer_id),
                    )
                    conn.execute(
                        """
                        INSERT INTO customer_ledger
                            (customer_id, entry_type, amount_paisa, balance_after_paisa,
                             reference_type, reference_id, note, created_by)
                        VALUES (?, 'credit_sale', ?, ?, 'order', ?, ?, ?)
                        """,
                        (
                            effective_customer_id,
                            credit_total,
                            new_balance,
                            order_id,
                            f"Credit sale {invoice_no} ({order_no})",
                            actor_id,
                        ),
                    )

                # ---- payments, cash drawer and invoice ---------------------------
                totals_by_method: dict[str, int] = {}
                for entry in normalised:
                    method = str(entry["method"])
                    amount = int(entry["amount"])  # type: ignore[arg-type]
                    totals_by_method[method] = totals_by_method.get(method, 0) + amount
                    cursor = conn.execute(
                        """
                        INSERT INTO payments
                            (order_id, method, amount_paisa, reference, received_paisa,
                             change_paisa, shift_id, created_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            order_id,
                            method,
                            amount,
                            str(entry["reference"]),
                            entry["received"],
                            int(entry["change"]),  # type: ignore[arg-type]
                            shift_id,
                            actor_id,
                        ),
                    )
                    if method == "cash":
                        conn.execute(
                            """
                            INSERT INTO cash_movements
                                (shift_id, movement_type, amount_paisa, reference_type,
                                 reference_id, note, created_by)
                            VALUES (?, 'sale', ?, 'payment', ?, ?, ?)
                            """,
                            (
                                shift_id,
                                amount,
                                int(cursor.lastrowid),
                                f"Cash sale {invoice_no} ({order_no})",
                                actor_id,
                            ),
                        )

                payment_summary = " + ".join(
                    f"{PAYMENT_METHOD_LABELS[method]} {format_amount(totals_by_method[method])}"
                    for method in PAYMENT_METHOD_LABELS
                    if method in totals_by_method
                )
                if not payment_summary:
                    payment_summary = "No payment due"
                paid = total - credit_total
                conn.execute(
                    """
                    UPDATE orders
                    SET status = 'completed', invoice_no = ?, paid_paisa = ?, due_paisa = ?,
                        payment_summary = ?, shift_id = ?, completed_at = datetime('now', 'localtime'),
                        updated_at = datetime('now', 'localtime')
                    WHERE id = ? AND status = 'open'
                    """,
                    (invoice_no, paid, credit_total, payment_summary, shift_id, order_id),
                )
                self._audit.log(
                    "sale.completed",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="order",
                    entity_id=order_id,
                    detail=(
                        f"invoice={invoice_no}, total={format_amount(total)}, "
                        f"payments={payment_summary}"
                    ),
                    conn=conn,
                )
        return self.get_order(order_id)

    def _reverse_completed_sale(
        self, actor: object, order_id: int, reason: str, *, target_status: str
    ) -> Order:
        """Shared reversal for reopening (``open``) or voiding (``cancelled``) a sale.

        The sale must belong to the currently open register shift so cash is
        refunded from the same drawer and no closed shift is altered. Stock,
        cash, customer credit, payments and the order record change together.
        """
        require_permission(actor, "sales.void")
        verb = "reopen" if target_status == "open" else "void"
        reason = _text(reason)
        if not reason:
            raise ForgeError(f"Enter a reason to {verb} this sale.")
        actor_id, actor_name = _actor_fields(actor)
        if actor_id is None:
            raise ForgeError(f"Sign in before you {verb} a sale.")

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
                if row is None:
                    raise ForgeError("Order not found.")
                if row["status"] != "completed":
                    raise ForgeError(f"Only completed sales can be {verb}ed.")
                shift = conn.execute(
                    "SELECT id FROM shifts WHERE status = 'open' LIMIT 1"
                ).fetchone()
                if shift is None:
                    raise ForgeError(
                        f"Open the register shift before you {verb} a sale. "
                        "Cash and shift totals must be reversed in the active shift."
                    )
                current_shift_id = int(shift["id"])
                if row["shift_id"] is None or int(row["shift_id"]) != current_shift_id:
                    raise ForgeError(
                        f"Only sales from the currently open register shift can be {verb}ed. "
                        "This sale belongs to an earlier, closed shift."
                    )

                invoice_no = str(row["invoice_no"] or f"INV-{order_id:05d}")
                order_no = str(row["order_no"] or f"ORD-{order_id:05d}")
                note_action = "Reopened" if target_status == "open" else "Voided"
                movement_ref = "sale_reopen" if target_status == "open" else "sale_void"

                # ---- put the sold stock back ----------------------------------
                items = conn.execute(
                    "SELECT product_id, quantity FROM order_items WHERE order_id = ? ORDER BY id",
                    (order_id,),
                ).fetchall()
                restored_units = 0
                for item in items:
                    if item["product_id"] is None:
                        continue
                    pid = int(item["product_id"])
                    quantity = int(item["quantity"])
                    product = conn.execute(
                        "SELECT name, stock_quantity, made_to_order FROM products WHERE id = ?",
                        (pid,),
                    ).fetchone()
                    if product is None:
                        raise ForgeError(
                            "A product on this sale no longer exists, so its stock cannot be restored."
                        )
                    if product["made_to_order"]:
                        # Made-to-order products never deducted stock, so nothing to restore.
                        continue
                    after = int(product["stock_quantity"]) + quantity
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
                        VALUES (?, ?, ?, 'adjustment', ?, ?, ?, ?)
                        """,
                        (
                            pid,
                            quantity,
                            after,
                            movement_ref,
                            order_id,
                            f"{note_action} {invoice_no}: {reason}",
                            actor_id,
                        ),
                    )
                    restored_units += quantity

                # ---- reverse payments, cash and customer credit ---------------
                payments = conn.execute(
                    "SELECT method, amount_paisa FROM payments WHERE order_id = ? ORDER BY id",
                    (order_id,),
                ).fetchall()
                cash_total = sum(
                    int(pay["amount_paisa"]) for pay in payments if pay["method"] == "cash"
                )
                credit_total = sum(
                    int(pay["amount_paisa"]) for pay in payments if pay["method"] == "credit"
                )
                if cash_total > 0:
                    conn.execute(
                        """
                        INSERT INTO cash_movements
                            (shift_id, movement_type, amount_paisa, reference_type,
                             reference_id, note, created_by)
                        VALUES (?, 'refund', ?, ?, ?, ?, ?)
                        """,
                        (
                            current_shift_id,
                            -cash_total,
                            movement_ref,
                            order_id,
                            f"{note_action} {invoice_no}: {reason}",
                            actor_id,
                        ),
                    )
                if credit_total > 0 and row["customer_id"] is not None:
                    customer_id = int(row["customer_id"])
                    customer = conn.execute(
                        "SELECT name, balance_paisa FROM customers WHERE id = ?", (customer_id,)
                    ).fetchone()
                    if customer is None:
                        raise ForgeError(
                            "The customer on this credit sale no longer exists, "
                            "so the udhaar balance cannot be reversed."
                        )
                    new_balance = int(customer["balance_paisa"]) - credit_total
                    conn.execute(
                        """
                        UPDATE customers
                        SET balance_paisa = ?, updated_at = datetime('now', 'localtime')
                        WHERE id = ?
                        """,
                        (new_balance, customer_id),
                    )
                    conn.execute(
                        """
                        INSERT INTO customer_ledger
                            (customer_id, entry_type, amount_paisa, balance_after_paisa,
                             reference_type, reference_id, note, created_by)
                        VALUES (?, 'reopen', ?, ?, 'order', ?, ?, ?)
                        """,
                        (
                            customer_id,
                            -credit_total,
                            new_balance,
                            order_id,
                            f"{note_action} {invoice_no}: {reason}",
                            actor_id,
                        ),
                    )
                conn.execute("DELETE FROM payments WHERE order_id = ?", (order_id,))

                if target_status == "open":
                    conn.execute(
                        """
                        UPDATE orders
                        SET status = 'open', invoice_no = NULL, paid_paisa = 0, due_paisa = 0,
                            payment_summary = '', shift_id = NULL, completed_at = NULL,
                            updated_at = datetime('now', 'localtime')
                        WHERE id = ? AND status = 'completed'
                        """,
                        (order_id,),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE orders
                        SET status = 'cancelled',
                            cancelled_at = datetime('now', 'localtime'),
                            cancel_reason = ?,
                            updated_at = datetime('now', 'localtime')
                        WHERE id = ? AND status = 'completed'
                        """,
                        (f"Voided: {reason}", order_id),
                    )
                self._audit.log(
                    "sale.reopened" if target_status == "open" else "sale.voided",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="order",
                    entity_id=order_id,
                    detail=(
                        f"invoice={invoice_no}, order_no={order_no}, reason={reason}, "
                        f"cash_refund={format_amount(cash_total)}, "
                        f"credit_reversed={format_amount(credit_total)}, "
                        f"stock_units_restored={restored_units}"
                    ),
                    conn=conn,
                )
        return self.get_order(order_id)

    def reopen_sale(self, actor: object, order_id: int, reason: str) -> Order:
        """Reverse a completed sale and put it back on the POS as an open order.

        Requires ``sales.void``, a reason, an open register shift and a sale
        that belongs to that same open shift. Stock is restored, cash is
        refunded from the drawer, customer udhaar is credited back and the
        payments are removed so the corrected order can be checked out again.
        """
        return self._reverse_completed_sale(actor, order_id, reason, target_status="open")

    def void_sale(self, actor: object, order_id: int, reason: str) -> Order:
        """Reverse a completed sale and cancel it permanently (keeps the invoice number)."""
        return self._reverse_completed_sale(actor, order_id, reason, target_status="cancelled")

    def cancel_order(self, actor: object, order_id: int, reason: str) -> Order:
        """Cancel an open order with a reason. Completed sales cannot be cancelled here."""
        require_permission(actor, "orders.manage")
        reason = _text(reason)
        if not reason:
            raise ForgeError("Enter a reason for cancelling the order.")
        actor_id, actor_name = _actor_fields(actor)

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
                if row is None:
                    raise ForgeError("Order not found.")
                if row["status"] != "open":
                    raise ForgeError(
                        "Only open orders can be cancelled. Completed sales are corrected through a reversal."
                    )
                conn.execute(
                    """
                    UPDATE orders
                    SET status = 'cancelled', cancelled_at = datetime('now', 'localtime'),
                        cancel_reason = ?, updated_at = datetime('now', 'localtime')
                    WHERE id = ? AND status = 'open'
                    """,
                    (reason, order_id),
                )
                self._audit.log(
                    "order.cancelled",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="order",
                    entity_id=order_id,
                    detail=f"order_no={row['order_no']}, reason={reason}",
                    conn=conn,
                )
        return self.get_order(order_id)
