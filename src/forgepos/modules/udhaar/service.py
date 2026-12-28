"""Udhaar (credit) ledgers: customer balances and employee advances.

Two completely separate ledgers live here:

* **Customer udhaar** — credit sales increase what the customer owes; payments
  received reduce it. Balances are stored on ``customers.balance_paisa`` and
  every change is recorded in ``customer_ledger`` with the running balance.
  Cash payments require an open register shift and add to the cash drawer.
* **Employee advances** — money paid to staff (advance) and repaid by them.
  Balances live on ``users.advance_balance_paisa`` with history in
  ``employee_ledger``. They are never mixed with customer sales. Cash advances
  and repayments require an open register shift and write cash movements.

Adjustments always need a reason and can never push a balance below zero.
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
from forgepos.modules.auth.models import ROLE_LABELS
from forgepos.modules.auth.permissions import require_any_permission, require_permission

PAYMENT_METHOD_LABELS: dict[str, str] = {
    "cash": "Cash",
    "card": "Card",
    "bank": "Bank Transfer",
}
CUSTOMER_ENTRY_LABELS: dict[str, str] = {
    "opening": "Opening balance",
    "credit_sale": "Credit sale",
    "payment": "Payment received",
    "adjustment": "Adjustment",
    "reopen": "Sale reopened",
}
EMPLOYEE_ENTRY_LABELS: dict[str, str] = {
    "advance": "Advance paid",
    "repayment": "Repayment received",
    "adjustment": "Adjustment",
}


def _actor_fields(actor: object) -> tuple[int | None, str | None]:
    return getattr(actor, "id", None), getattr(actor, "username", None)


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _positive_paisa(value: object, message: str) -> int:
    if isinstance(value, bool):
        raise ForgeError(message)
    try:
        number = int(value)  # type: ignore[arg-type]
        if isinstance(value, float) and number != value:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ForgeError(message) from exc
    if number <= 0:
        raise ForgeError(message)
    return number


def _signed_paisa(value: object, message: str) -> int:
    if isinstance(value, bool):
        raise ForgeError(message)
    try:
        number = int(value)  # type: ignore[arg-type]
        if isinstance(value, float) and number != value:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ForgeError(message) from exc
    if number == 0:
        raise ForgeError(message)
    return number


def _require_actor(actor: object, message: str) -> tuple[int, str | None]:
    actor_id, actor_name = _actor_fields(actor)
    if actor_id is None:
        raise ForgeError(message)
    return int(actor_id), actor_name


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CustomerAccount:
    id: int
    name: str
    phone: str
    balance_paisa: int
    is_active: bool
    last_entry_at: str = ""

    @property
    def has_balance(self) -> bool:
        return self.balance_paisa > 0

    @classmethod
    def from_row(cls, row: Row) -> "CustomerAccount":
        keys = row.keys()
        return cls(
            id=int(row["id"]),
            name=str(row["name"]),
            phone=str(row["phone"]),
            balance_paisa=int(row["balance_paisa"]),
            is_active=bool(row["is_active"]),
            last_entry_at=str(row["last_entry_at"]) if "last_entry_at" in keys and row["last_entry_at"] else "",
        )


@dataclass(frozen=True)
class CustomerLedgerEntry:
    id: int
    customer_id: int
    entry_type: str
    amount_paisa: int
    balance_after_paisa: int
    reference_type: str
    reference_id: int | None
    note: str
    created_by: int | None
    created_by_name: str
    created_at: str

    @property
    def entry_type_label(self) -> str:
        return CUSTOMER_ENTRY_LABELS.get(self.entry_type, self.entry_type.replace("_", " ").title())

    @property
    def debit_paisa(self) -> int:
        """Amount added to what the customer owes (credit sale / positive adjustment)."""
        return self.amount_paisa if self.amount_paisa > 0 else 0

    @property
    def credit_paisa(self) -> int:
        """Amount that reduced what the customer owes (payment / reopening)."""
        return -self.amount_paisa if self.amount_paisa < 0 else 0

    @classmethod
    def from_row(cls, row: Row) -> "CustomerLedgerEntry":
        return cls(
            id=int(row["id"]),
            customer_id=int(row["customer_id"]),
            entry_type=str(row["entry_type"]),
            amount_paisa=int(row["amount_paisa"]),
            balance_after_paisa=int(row["balance_after_paisa"]),
            reference_type=str(row["reference_type"]),
            reference_id=int(row["reference_id"]) if row["reference_id"] is not None else None,
            note=str(row["note"]),
            created_by=int(row["created_by"]) if row["created_by"] is not None else None,
            created_by_name=str(row["created_by_name"] or ""),
            created_at=str(row["created_at"]),
        )


@dataclass(frozen=True)
class EmployeeAccount:
    id: int
    username: str
    full_name: str
    role: str
    is_active: bool
    advance_balance_paisa: int

    @property
    def role_label(self) -> str:
        return ROLE_LABELS.get(self.role, self.role.replace("_", " ").title())

    @property
    def has_balance(self) -> bool:
        return self.advance_balance_paisa > 0

    @classmethod
    def from_row(cls, row: Row) -> "EmployeeAccount":
        return cls(
            id=int(row["id"]),
            username=str(row["username"]),
            full_name=str(row["full_name"]),
            role=str(row["role"]),
            is_active=bool(row["is_active"]),
            advance_balance_paisa=int(row["advance_balance_paisa"]),
        )


@dataclass(frozen=True)
class EmployeeLedgerEntry:
    id: int
    user_id: int
    entry_type: str
    amount_paisa: int
    balance_after_paisa: int
    note: str
    created_by: int | None
    created_by_name: str
    created_at: str

    @property
    def entry_type_label(self) -> str:
        return EMPLOYEE_ENTRY_LABELS.get(
            self.entry_type, self.entry_type.replace("_", " ").title()
        )

    @property
    def debit_paisa(self) -> int:
        """Advance added to what the employee owes."""
        return self.amount_paisa if self.amount_paisa > 0 else 0

    @property
    def credit_paisa(self) -> int:
        """Repayment that reduced what the employee owes."""
        return -self.amount_paisa if self.amount_paisa < 0 else 0

    @classmethod
    def from_row(cls, row: Row) -> "EmployeeLedgerEntry":
        return cls(
            id=int(row["id"]),
            user_id=int(row["user_id"]),
            entry_type=str(row["entry_type"]),
            amount_paisa=int(row["amount_paisa"]),
            balance_after_paisa=int(row["balance_after_paisa"]),
            note=str(row["note"]),
            created_by=int(row["created_by"]) if row["created_by"] is not None else None,
            created_by_name=str(row["created_by_name"] or ""),
            created_at=str(row["created_at"]),
        )


_CUSTOMER_ENTRY_SELECT = """
    SELECT l.*, COALESCE(u.username, '') AS created_by_name
    FROM customer_ledger l
    LEFT JOIN users u ON u.id = l.created_by
"""

_EMPLOYEE_ENTRY_SELECT = """
    SELECT l.*, COALESCE(u.username, '') AS created_by_name
    FROM employee_ledger l
    LEFT JOIN users u ON u.id = l.created_by
"""


class UdhaarService:
    def __init__(self, db: Database, audit: AuditRepository | None = None) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)

    # ==================================================================
    # Customer udhaar
    # ==================================================================
    def list_customer_accounts(
        self,
        actor: object,
        *,
        search: str | None = None,
        only_with_balance: bool = False,
        include_inactive: bool = False,
    ) -> list[CustomerAccount]:
        require_permission(actor, "udhaar.manage")
        sql = """
            SELECT c.id, c.name, c.phone, c.balance_paisa, c.is_active,
                   COALESCE((SELECT MAX(l.created_at) FROM customer_ledger l
                             WHERE l.customer_id = c.id), '') AS last_entry_at
            FROM customers c
            WHERE c.is_default = 0
        """
        params: list[object] = []
        if not include_inactive:
            sql += " AND c.is_active = 1"
        if only_with_balance:
            sql += " AND c.balance_paisa > 0"
        needle = _text(search)
        if needle:
            pattern = f"%{needle}%"
            sql += " AND (c.name LIKE ? OR c.phone LIKE ?)"
            params.extend([pattern, pattern])
        sql += " ORDER BY (c.balance_paisa > 0) DESC, c.name COLLATE NOCASE, c.id"
        with closing(self._db.connect()) as conn:
            return [CustomerAccount.from_row(row) for row in conn.execute(sql, params)]

    def get_customer_account(self, actor: object, customer_id: int) -> CustomerAccount:
        require_any_permission(actor, "udhaar.manage", "customers.manage")
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                """
                SELECT c.id, c.name, c.phone, c.balance_paisa, c.is_active,
                       COALESCE((SELECT MAX(l.created_at) FROM customer_ledger l
                                 WHERE l.customer_id = c.id), '') AS last_entry_at
                FROM customers c WHERE c.id = ?
                """,
                (customer_id,),
            ).fetchone()
        if row is None:
            raise ForgeError("Customer not found.")
        return CustomerAccount.from_row(row)

    @staticmethod
    def _customer_entry(conn: sqlite3.Connection, entry_id: int) -> CustomerLedgerEntry:
        row = conn.execute(
            _CUSTOMER_ENTRY_SELECT + " WHERE l.id = ?", (entry_id,)
        ).fetchone()
        if row is None:
            raise ForgeError("Ledger entry not found.")
        return CustomerLedgerEntry.from_row(row)

    def get_customer_ledger(
        self, actor: object, customer_id: int, *, limit: int = 500
    ) -> list[CustomerLedgerEntry]:
        # Reading the ledger is also allowed from the Customers page.
        require_any_permission(actor, "udhaar.manage", "customers.manage")
        limit = max(1, min(int(limit), 2000))
        with closing(self._db.connect()) as conn:
            customer = conn.execute(
                "SELECT id FROM customers WHERE id = ?", (customer_id,)
            ).fetchone()
            if customer is None:
                raise ForgeError("Customer not found.")
            rows = conn.execute(
                _CUSTOMER_ENTRY_SELECT
                + " WHERE l.customer_id = ? ORDER BY l.id DESC LIMIT ?",
                (customer_id, limit),
            ).fetchall()
        return [CustomerLedgerEntry.from_row(row) for row in reversed(rows)]

    def receive_customer_payment(
        self,
        actor: object,
        customer_id: int,
        amount_paisa: object,
        *,
        method: str = "cash",
        reference: str = "",
        note: str = "",
    ) -> CustomerLedgerEntry:
        """Record money received from a customer against their udhaar balance."""
        require_permission(actor, "udhaar.manage")
        actor_id, actor_name = _require_actor(actor, "Sign in before receiving a payment.")
        amount = _positive_paisa(
            amount_paisa, "Payment amount must be greater than zero."
        )
        code = _text(method).lower() or "cash"
        if code not in PAYMENT_METHOD_LABELS:
            raise ForgeError("Payment method must be cash, card or bank.")
        reference = _text(reference)
        note = _text(note)
        method_label = PAYMENT_METHOD_LABELS[code]

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                customer = conn.execute(
                    "SELECT * FROM customers WHERE id = ?", (customer_id,)
                ).fetchone()
                if customer is None:
                    raise ForgeError("Customer not found.")
                if customer["is_default"]:
                    raise ForgeError("The Walk-in Customer does not have an udhaar account.")
                if not customer["is_active"]:
                    raise ForgeError("That customer account is inactive.")
                balance = int(customer["balance_paisa"])
                if balance <= 0:
                    raise ForgeError("This customer has no outstanding udhaar balance.")
                if amount > balance:
                    raise ForgeError(
                        f"Payment cannot be more than the outstanding udhaar balance of "
                        f"Rs. {format_amount(balance)}."
                    )
                shift_id: int | None = None
                if code == "cash":
                    shift = conn.execute(
                        "SELECT id FROM shifts WHERE status = 'open' LIMIT 1"
                    ).fetchone()
                    if shift is None:
                        raise ForgeError(
                            "Open a register shift before receiving a cash payment."
                        )
                    shift_id = int(shift["id"])

                new_balance = balance - amount
                extras: list[str] = []
                if reference:
                    extras.append(f"Ref: {reference}")
                if note:
                    extras.append(note)
                entry_note = f"{method_label} payment"
                if extras:
                    entry_note += " - " + " - ".join(extras)

                cursor = conn.execute(
                    """
                    INSERT INTO customer_ledger
                        (customer_id, entry_type, amount_paisa, balance_after_paisa,
                         reference_type, reference_id, note, created_by)
                    VALUES (?, 'payment', ?, ?, 'customer_payment', NULL, ?, ?)
                    """,
                    (customer_id, -amount, new_balance, entry_note, actor_id),
                )
                entry_id = int(cursor.lastrowid)
                conn.execute(
                    """
                    UPDATE customers
                    SET balance_paisa = ?, updated_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (new_balance, customer_id),
                )
                if code == "cash" and shift_id is not None:
                    conn.execute(
                        """
                        INSERT INTO cash_movements
                            (shift_id, movement_type, amount_paisa, reference_type,
                             reference_id, note, created_by)
                        VALUES (?, 'deposit', ?, 'customer_payment', ?, ?, ?)
                        """,
                        (
                            shift_id,
                            amount,
                            entry_id,
                            f"Udhaar payment from {customer['name']}"
                            + (f" ({reference})" if reference else ""),
                            actor_id,
                        ),
                    )
                self._audit.log(
                    "udhaar.customer_payment",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="customer",
                    entity_id=customer_id,
                    detail=(
                        f"customer={customer['name']}, amount={format_amount(amount)}, "
                        f"method={code}, balance_after={format_amount(new_balance)}"
                    ),
                    conn=conn,
                )
                return self._customer_entry(conn, entry_id)

    def adjust_customer_balance(
        self,
        actor: object,
        customer_id: int,
        amount_paisa: object,
        reason: str,
    ) -> CustomerLedgerEntry:
        """Apply a signed correction (positive adds udhaar, negative reduces it)."""
        require_permission(actor, "udhaar.manage")
        actor_id, actor_name = _require_actor(actor, "Sign in before adjusting udhaar.")
        amount = _signed_paisa(amount_paisa, "Adjustment amount must be a non-zero amount.")
        reason = _text(reason)
        if not reason:
            raise ForgeError("Enter a reason for the udhaar adjustment.")

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                customer = conn.execute(
                    "SELECT * FROM customers WHERE id = ?", (customer_id,)
                ).fetchone()
                if customer is None:
                    raise ForgeError("Customer not found.")
                if customer["is_default"]:
                    raise ForgeError("The Walk-in Customer does not have an udhaar account.")
                if not customer["is_active"]:
                    raise ForgeError("That customer account is inactive.")
                balance = int(customer["balance_paisa"])
                new_balance = balance + amount
                if new_balance < 0:
                    raise ForgeError(
                        "Adjustment cannot make the udhaar balance negative. The outstanding "
                        f"balance is Rs. {format_amount(balance)}."
                    )
                cursor = conn.execute(
                    """
                    INSERT INTO customer_ledger
                        (customer_id, entry_type, amount_paisa, balance_after_paisa,
                         reference_type, reference_id, note, created_by)
                    VALUES (?, 'adjustment', ?, ?, 'adjustment', NULL, ?, ?)
                    """,
                    (customer_id, amount, new_balance, reason, actor_id),
                )
                entry_id = int(cursor.lastrowid)
                conn.execute(
                    """
                    UPDATE customers
                    SET balance_paisa = ?, updated_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (new_balance, customer_id),
                )
                self._audit.log(
                    "udhaar.customer_adjustment",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="customer",
                    entity_id=customer_id,
                    detail=(
                        f"customer={customer['name']}, amount={format_amount(amount)}, "
                        f"balance_after={format_amount(new_balance)}, reason={reason}"
                    ),
                    conn=conn,
                )
                return self._customer_entry(conn, entry_id)

    # ==================================================================
    # Employee advances
    # ==================================================================
    def list_employee_accounts(
        self,
        actor: object,
        *,
        search: str | None = None,
        include_inactive: bool = False,
        only_with_balance: bool = False,
    ) -> list[EmployeeAccount]:
        require_permission(actor, "udhaar.manage")
        sql = """
            SELECT id, username, full_name, role, is_active, advance_balance_paisa
            FROM users WHERE 1 = 1
        """
        params: list[object] = []
        if not include_inactive:
            sql += " AND is_active = 1"
        if only_with_balance:
            sql += " AND advance_balance_paisa > 0"
        needle = _text(search)
        if needle:
            pattern = f"%{needle}%"
            sql += " AND (full_name LIKE ? OR username LIKE ?)"
            params.extend([pattern, pattern])
        sql += " ORDER BY (advance_balance_paisa > 0) DESC, full_name COLLATE NOCASE, id"
        with closing(self._db.connect()) as conn:
            return [EmployeeAccount.from_row(row) for row in conn.execute(sql, params)]

    def get_employee_account(self, actor: object, user_id: int) -> EmployeeAccount:
        require_any_permission(actor, "udhaar.manage", "users.manage")
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                """
                SELECT id, username, full_name, role, is_active, advance_balance_paisa
                FROM users WHERE id = ?
                """,
                (user_id,),
            ).fetchone()
        if row is None:
            raise ForgeError("Staff account not found.")
        return EmployeeAccount.from_row(row)

    @staticmethod
    def _employee_entry(conn: sqlite3.Connection, entry_id: int) -> EmployeeLedgerEntry:
        row = conn.execute(
            _EMPLOYEE_ENTRY_SELECT + " WHERE l.id = ?", (entry_id,)
        ).fetchone()
        if row is None:
            raise ForgeError("Ledger entry not found.")
        return EmployeeLedgerEntry.from_row(row)

    def get_employee_ledger(
        self, actor: object, user_id: int, *, limit: int = 500
    ) -> list[EmployeeLedgerEntry]:
        # Reading the ledger is also allowed from the Users & Roles page.
        require_any_permission(actor, "udhaar.manage", "users.manage")
        limit = max(1, min(int(limit), 2000))
        with closing(self._db.connect()) as conn:
            user = conn.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
            if user is None:
                raise ForgeError("Staff account not found.")
            rows = conn.execute(
                _EMPLOYEE_ENTRY_SELECT
                + " WHERE l.user_id = ? ORDER BY l.id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        return [EmployeeLedgerEntry.from_row(row) for row in reversed(rows)]

    def record_employee_advance(
        self,
        actor: object,
        user_id: int,
        amount_paisa: object,
        *,
        reason: str,
        paid_from: str = "cash",
        reference: str = "",
    ) -> EmployeeLedgerEntry:
        """Give a staff member an advance (increases what they owe the business)."""
        require_permission(actor, "udhaar.manage")
        actor_id, actor_name = _require_actor(actor, "Sign in before recording an advance.")
        amount = _positive_paisa(amount_paisa, "Advance amount must be greater than zero.")
        reason = _text(reason)
        if not reason:
            raise ForgeError("Enter a reason for the employee advance.")
        code = _text(paid_from).lower() or "cash"
        if code not in ("cash", "bank"):
            raise ForgeError("Advance paid from must be cash or bank.")
        reference = _text(reference)

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                user = conn.execute(
                    "SELECT * FROM users WHERE id = ?", (user_id,)
                ).fetchone()
                if user is None:
                    raise ForgeError("Staff account not found.")
                if not user["is_active"]:
                    raise ForgeError("That staff account is inactive.")
                shift_id: int | None = None
                if code == "cash":
                    shift = conn.execute(
                        "SELECT id FROM shifts WHERE status = 'open' LIMIT 1"
                    ).fetchone()
                    if shift is None:
                        raise ForgeError(
                            "Open a register shift before paying a cash advance."
                        )
                    shift_id = int(shift["id"])

                new_balance = int(user["advance_balance_paisa"]) + amount
                entry_note = reason + (f" - Ref: {reference}" if reference else "")
                cursor = conn.execute(
                    """
                    INSERT INTO employee_ledger
                        (user_id, entry_type, amount_paisa, balance_after_paisa,
                         note, created_by)
                    VALUES (?, 'advance', ?, ?, ?, ?)
                    """,
                    (user_id, amount, new_balance, entry_note, actor_id),
                )
                entry_id = int(cursor.lastrowid)
                conn.execute(
                    """
                    UPDATE users
                    SET advance_balance_paisa = ?, updated_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (new_balance, user_id),
                )
                if code == "cash" and shift_id is not None:
                    conn.execute(
                        """
                        INSERT INTO cash_movements
                            (shift_id, movement_type, amount_paisa, reference_type,
                             reference_id, note, created_by)
                        VALUES (?, 'expense', ?, 'employee_advance', ?, ?, ?)
                        """,
                        (
                            shift_id,
                            -amount,
                            entry_id,
                            f"Advance to {user['full_name']}: {reason}",
                            actor_id,
                        ),
                    )
                self._audit.log(
                    "udhaar.employee_advance",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="user",
                    entity_id=user_id,
                    detail=(
                        f"employee={user['username']}, amount={format_amount(amount)}, "
                        f"paid_from={code}, balance_after={format_amount(new_balance)}, "
                        f"reason={reason}"
                    ),
                    conn=conn,
                )
                return self._employee_entry(conn, entry_id)

    def record_employee_repayment(
        self,
        actor: object,
        user_id: int,
        amount_paisa: object,
        *,
        method: str = "cash",
        reason: str = "",
        reference: str = "",
    ) -> EmployeeLedgerEntry:
        """Record a repayment from a staff member against their outstanding advance."""
        require_permission(actor, "udhaar.manage")
        actor_id, actor_name = _require_actor(actor, "Sign in before recording a repayment.")
        amount = _positive_paisa(amount_paisa, "Repayment amount must be greater than zero.")
        code = _text(method).lower() or "cash"
        if code not in PAYMENT_METHOD_LABELS:
            raise ForgeError("Payment method must be cash, card or bank.")
        reason = _text(reason)
        reference = _text(reference)
        method_label = PAYMENT_METHOD_LABELS[code]

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                user = conn.execute(
                    "SELECT * FROM users WHERE id = ?", (user_id,)
                ).fetchone()
                if user is None:
                    raise ForgeError("Staff account not found.")
                balance = int(user["advance_balance_paisa"])
                if balance <= 0:
                    raise ForgeError("This employee has no outstanding advance.")
                if amount > balance:
                    raise ForgeError(
                        f"Repayment cannot be more than the outstanding advance of "
                        f"Rs. {format_amount(balance)}."
                    )
                shift_id: int | None = None
                if code == "cash":
                    shift = conn.execute(
                        "SELECT id FROM shifts WHERE status = 'open' LIMIT 1"
                    ).fetchone()
                    if shift is None:
                        raise ForgeError(
                            "Open a register shift before receiving a cash repayment."
                        )
                    shift_id = int(shift["id"])

                new_balance = balance - amount
                extras: list[str] = []
                if reason:
                    extras.append(reason)
                if reference:
                    extras.append(f"Ref: {reference}")
                entry_note = f"{method_label} repayment"
                if extras:
                    entry_note += " - " + " - ".join(extras)
                cursor = conn.execute(
                    """
                    INSERT INTO employee_ledger
                        (user_id, entry_type, amount_paisa, balance_after_paisa,
                         note, created_by)
                    VALUES (?, 'repayment', ?, ?, ?, ?)
                    """,
                    (user_id, -amount, new_balance, entry_note, actor_id),
                )
                entry_id = int(cursor.lastrowid)
                conn.execute(
                    """
                    UPDATE users
                    SET advance_balance_paisa = ?, updated_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (new_balance, user_id),
                )
                if code == "cash" and shift_id is not None:
                    conn.execute(
                        """
                        INSERT INTO cash_movements
                            (shift_id, movement_type, amount_paisa, reference_type,
                             reference_id, note, created_by)
                        VALUES (?, 'deposit', ?, 'employee_repayment', ?, ?, ?)
                        """,
                        (
                            shift_id,
                            amount,
                            entry_id,
                            f"Advance repayment from {user['full_name']}"
                            + (f" ({reference})" if reference else ""),
                            actor_id,
                        ),
                    )
                self._audit.log(
                    "udhaar.employee_repayment",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="user",
                    entity_id=user_id,
                    detail=(
                        f"employee={user['username']}, amount={format_amount(amount)}, "
                        f"method={code}, balance_after={format_amount(new_balance)}"
                    ),
                    conn=conn,
                )
                return self._employee_entry(conn, entry_id)

    def adjust_employee_advance(
        self,
        actor: object,
        user_id: int,
        amount_paisa: object,
        reason: str,
    ) -> EmployeeLedgerEntry:
        """Apply a signed correction to an employee advance (never below zero)."""
        require_permission(actor, "udhaar.manage")
        actor_id, actor_name = _require_actor(actor, "Sign in before adjusting an advance.")
        amount = _signed_paisa(amount_paisa, "Adjustment amount must be a non-zero amount.")
        reason = _text(reason)
        if not reason:
            raise ForgeError("Enter a reason for the advance adjustment.")

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                user = conn.execute(
                    "SELECT * FROM users WHERE id = ?", (user_id,)
                ).fetchone()
                if user is None:
                    raise ForgeError("Staff account not found.")
                balance = int(user["advance_balance_paisa"])
                new_balance = balance + amount
                if new_balance < 0:
                    raise ForgeError(
                        "Adjustment cannot make the employee advance balance negative. "
                        f"The outstanding advance is Rs. {format_amount(balance)}."
                    )
                cursor = conn.execute(
                    """
                    INSERT INTO employee_ledger
                        (user_id, entry_type, amount_paisa, balance_after_paisa,
                         note, created_by)
                    VALUES (?, 'adjustment', ?, ?, ?, ?)
                    """,
                    (user_id, amount, new_balance, reason, actor_id),
                )
                entry_id = int(cursor.lastrowid)
                conn.execute(
                    """
                    UPDATE users
                    SET advance_balance_paisa = ?, updated_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (new_balance, user_id),
                )
                self._audit.log(
                    "udhaar.employee_adjustment",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="user",
                    entity_id=user_id,
                    detail=(
                        f"employee={user['username']}, amount={format_amount(amount)}, "
                        f"balance_after={format_amount(new_balance)}, reason={reason}"
                    ),
                    conn=conn,
                )
                return self._employee_entry(conn, entry_id)
