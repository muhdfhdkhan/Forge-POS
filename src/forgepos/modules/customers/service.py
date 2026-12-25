"""Customer records and credit balances."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from sqlite3 import Row

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.modules.auth.permissions import require_permission

WALK_IN_ID = 1


@dataclass(frozen=True)
class Customer:
    id: int
    name: str
    phone: str
    address: str
    notes: str
    balance_paisa: int
    is_active: bool
    is_default: bool
    created_at: str

    @classmethod
    def from_row(cls, row: Row) -> "Customer":
        return cls(
            id=int(row["id"]),
            name=str(row["name"]),
            phone=str(row["phone"]),
            address=str(row["address"]),
            notes=str(row["notes"]),
            balance_paisa=int(row["balance_paisa"]),
            is_active=bool(row["is_active"]),
            is_default=bool(row["is_default"]),
            created_at=str(row["created_at"]),
        )


class CustomerService:
    def __init__(self, db: Database, audit: AuditRepository | None = None) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)

    # ------------------------------------------------------------------ reads
    def list_customers(self, search: str | None = None, include_inactive: bool = False) -> list[Customer]:
        sql = "SELECT * FROM customers WHERE 1 = 1"
        params: list[object] = []
        if not include_inactive:
            sql += " AND is_active = 1"
        if search and search.strip():
            sql += " AND (name LIKE ? OR phone LIKE ?)"
            needle = f"%{search.strip()}%"
            params.extend([needle, needle])
        sql += " ORDER BY is_default DESC, name COLLATE NOCASE"
        with closing(self._db.connect()) as conn:
            return [Customer.from_row(row) for row in conn.execute(sql, params)]

    def get_customer(self, customer_id: int) -> Customer:
        with closing(self._db.connect()) as conn:
            row = conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
        if row is None:
            raise ForgeError("Customer not found.")
        return Customer.from_row(row)

    def default_customer(self) -> Customer:
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                "SELECT * FROM customers WHERE is_default = 1 ORDER BY id LIMIT 1"
            ).fetchone()
        if row is None:
            return self.get_customer(WALK_IN_ID)
        return Customer.from_row(row)

    # ----------------------------------------------------------------- writes
    def create_customer(
        self,
        actor: object,
        *,
        name: str,
        phone: str = "",
        address: str = "",
        notes: str = "",
    ) -> Customer:
        require_permission(actor, "customers.manage")
        name = name.strip()
        if not name:
            raise ForgeError("Customer name is required.")
        with closing(self._db.connect()) as conn:
            with conn:
                cursor = conn.execute(
                    "INSERT INTO customers (name, phone, address, notes) VALUES (?, ?, ?, ?)",
                    (name, phone.strip(), address.strip(), notes.strip()),
                )
                customer_id = int(cursor.lastrowid)
                self._audit.log(
                    "customer.created",
                    user_id=getattr(actor, "id", None),
                    username=getattr(actor, "username", None),
                    entity_type="customer",
                    entity_id=customer_id,
                    detail=f"name={name}",
                    conn=conn,
                )
        return self.get_customer(customer_id)

    def update_customer(
        self,
        actor: object,
        customer_id: int,
        *,
        name: str,
        phone: str = "",
        address: str = "",
        notes: str = "",
    ) -> Customer:
        require_permission(actor, "customers.manage")
        existing = self.get_customer(customer_id)
        if existing.is_default:
            raise ForgeError("The Walk-in Customer record cannot be edited.")
        name = name.strip()
        if not name:
            raise ForgeError("Customer name is required.")
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute(
                    """
                    UPDATE customers
                    SET name = ?, phone = ?, address = ?, notes = ?,
                        updated_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (name, phone.strip(), address.strip(), notes.strip(), customer_id),
                )
                self._audit.log(
                    "customer.updated",
                    user_id=getattr(actor, "id", None),
                    username=getattr(actor, "username", None),
                    entity_type="customer",
                    entity_id=customer_id,
                    detail=f"name={name}",
                    conn=conn,
                )
        return self.get_customer(customer_id)

    def delete_customer(self, actor: object, customer_id: int) -> str:
        """Delete a customer, or deactivate it when sales reference it."""
        require_permission(actor, "customers.manage")
        existing = self.get_customer(customer_id)
        if existing.is_default:
            raise ForgeError("The Walk-in Customer record cannot be deleted.")
        if existing.balance_paisa != 0:
            raise ForgeError(
                "This customer has an outstanding credit balance and cannot be deleted."
            )

        with closing(self._db.connect()) as conn:
            with conn:
                referenced = conn.execute(
                    "SELECT 1 FROM orders WHERE customer_id = ? LIMIT 1", (customer_id,)
                ).fetchone() is not None
                if referenced:
                    conn.execute(
                        "UPDATE customers SET is_active = 0, updated_at = datetime('now', 'localtime') WHERE id = ?",
                        (customer_id,),
                    )
                    action = "customer.deactivated"
                    message = "Customer deactivated because sales history references this account."
                else:
                    conn.execute("DELETE FROM customers WHERE id = ?", (customer_id,))
                    action = "customer.deleted"
                    message = "Customer deleted."
                self._audit.log(
                    action,
                    user_id=getattr(actor, "id", None),
                    username=getattr(actor, "username", None),
                    entity_type="customer",
                    entity_id=customer_id,
                    detail=f"name={existing.name}",
                    conn=conn,
                )
        return message
