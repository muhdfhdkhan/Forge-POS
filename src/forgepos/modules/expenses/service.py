"""Business expenses module: recording, editing, voiding and listing expenses.

Business rules:
- ``posted`` expenses count towards reports and profit & loss. ``void`` expenses
  stay in the database for history but are excluded from totals.
- A ``cash`` expense must be paid from an open register shift and writes a
  negative ``cash_movements`` row. ``bank`` expenses do not touch the drawer.
- Editing a cash expense is only allowed while its register shift is open, so a
  closed shift's cash history cannot be rewritten. Changing a cash expense to
  bank removes its drawer movement; changing bank to cash requires an open
  shift and writes a new drawer movement.
- Voiding a cash expense refunds the amount into the currently open shift with
  a positive ``deposit`` movement. Voiding requires a reason and never deletes
  the original record; it writes ``expense.voided`` to the audit log.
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
EXPENSE_STATUS_LABELS: dict[str, str] = {"posted": "Posted", "void": "Void"}

_UNSET = object()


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
    status: str = "posted"
    void_reason: str = ""
    voided_at: str | None = None
    voided_by: int | None = None
    voided_by_name: str = ""
    updated_at: str | None = None

    @property
    def paid_from_label(self) -> str:
        return EXPENSE_PAID_FROM_LABELS.get(self.paid_from, self.paid_from.title())

    @property
    def status_label(self) -> str:
        return EXPENSE_STATUS_LABELS.get(self.status, self.status.title())

    @property
    def is_void(self) -> bool:
        return self.status == "void"


_EXPENSE_SELECT = """
    SELECT e.*, COALESCE(u.username, '') AS created_by_name,
           COALESCE(vu.username, '') AS voided_by_name
    FROM expenses e
    LEFT JOIN users u ON u.id = e.created_by
    LEFT JOIN users vu ON vu.id = e.voided_by
"""


class ExpenseService:
    """Records and manages business expenses independently of purchases."""

    def __init__(self, db: Database, audit: AuditRepository | None = None) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _from_row(row: Row) -> Expense:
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
            status=str(row["status"] or "posted"),
            void_reason=str(row["void_reason"] or ""),
            voided_at=str(row["voided_at"]) if row["voided_at"] is not None else None,
            voided_by=int(row["voided_by"]) if row["voided_by"] is not None else None,
            voided_by_name=str(row["voided_by_name"] or ""),
            updated_at=str(row["updated_at"]) if row["updated_at"] is not None else None,
        )

    @staticmethod
    def _validate_category(category: object) -> str:
        clean = _text(category)
        if clean not in EXPENSE_CATEGORIES:
            raise ForgeError(
                "Select a valid expense category: " + ", ".join(EXPENSE_CATEGORIES) + "."
            )
        return clean

    @staticmethod
    def _validate_method(paid_from: object) -> str:
        method = _text(paid_from).lower() or "cash"
        if method not in EXPENSE_PAID_FROM_LABELS:
            raise ForgeError("Paid from must be cash or bank.")
        return method

    @staticmethod
    def _open_shift(conn: sqlite3.Connection) -> int | None:
        shift = conn.execute(
            "SELECT id FROM shifts WHERE status = 'open' LIMIT 1"
        ).fetchone()
        return int(shift["id"]) if shift is not None else None

    # ---------------------------------------------------------------- record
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
        category = self._validate_category(category)
        description = _text(description)
        if not description:
            raise ForgeError("Enter an expense description.")
        amount = _whole(amount_paisa, "Expense amount must be greater than zero.", minimum=1)
        method = self._validate_method(paid_from)
        payee = _text(payee)
        notes = _text(notes)

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                shift_id: int | None = None
                if method == "cash":
                    shift_id = self._open_shift(conn)
                    if shift_id is None:
                        raise ForgeError(
                            "Open a register shift before recording a cash expense."
                        )
                cursor = conn.execute(
                    """
                    INSERT INTO expenses
                        (category, description, amount_paisa, paid_from, shift_id,
                         payee, notes, created_by, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'posted')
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

    # ------------------------------------------------------------------ read
    def get_expense(self, expense_id: int) -> Expense:
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                _EXPENSE_SELECT + " WHERE e.id = ?", (expense_id,)
            ).fetchone()
        if row is None:
            raise ForgeError("Expense not found.")
        return self._from_row(row)

    def list_expenses(
        self,
        actor: object,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        paid_from: str | None = None,
        category: str | None = None,
        status: str | None = "posted",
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
        status_clean = _text(status).lower()
        if status_clean and status_clean != "all":
            if status_clean not in EXPENSE_STATUS_LABELS:
                raise ForgeError("Status must be posted, void or all.")
            sql += " AND e.status = ?"
            params.append(status_clean)
        needle = _text(search)
        if needle:
            sql += (
                " AND (e.description LIKE ? OR e.category LIKE ? OR e.payee LIKE ? "
                "OR e.notes LIKE ? OR e.void_reason LIKE ?)"
            )
            pattern = f"%{needle}%"
            params.extend([pattern, pattern, pattern, pattern, pattern])
        sql += " ORDER BY e.created_at DESC, e.id DESC LIMIT ?"
        params.append(limit)
        with closing(self._db.connect()) as conn:
            return [self._from_row(row) for row in conn.execute(sql, params)]

    # ------------------------------------------------------------------ edit
    def update_expense(
        self,
        actor: object,
        expense_id: int,
        *,
        category: object = _UNSET,
        description: object = _UNSET,
        amount_paisa: object = _UNSET,
        paid_from: object = _UNSET,
        payee: object = _UNSET,
        notes: object = _UNSET,
    ) -> Expense:
        require_permission(actor, "purchases.manage")
        actor_id, actor_name = _actor_fields(actor)
        if actor_id is None:
            raise ForgeError("Sign in before editing an expense.")

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    """
                    SELECT e.*, s.status AS shift_status
                    FROM expenses e
                    LEFT JOIN shifts s ON s.id = e.shift_id
                    WHERE e.id = ?
                    """,
                    (expense_id,),
                ).fetchone()
                if row is None:
                    raise ForgeError("Expense not found.")
                if str(row["status"] or "posted") == "void":
                    raise ForgeError("Voided expenses cannot be edited.")

                old_category = str(row["category"])
                old_description = str(row["description"])
                old_amount = int(row["amount_paisa"])
                old_method = str(row["paid_from"])
                old_payee = str(row["payee"])
                old_notes = str(row["notes"])
                old_shift_id = int(row["shift_id"]) if row["shift_id"] is not None else None
                shift_status = str(row["shift_status"] or "")

                new_category = (
                    old_category
                    if category is _UNSET
                    else self._validate_category(category)
                )
                if description is _UNSET:
                    new_description = old_description
                else:
                    new_description = _text(description)
                    if not new_description:
                        raise ForgeError("Enter an expense description.")
                new_amount = (
                    old_amount
                    if amount_paisa is _UNSET
                    else _whole(
                        amount_paisa,
                        "Expense amount must be greater than zero.",
                        minimum=1,
                    )
                )
                new_method = (
                    old_method if paid_from is _UNSET else self._validate_method(paid_from)
                )
                new_payee = old_payee if payee is _UNSET else _text(payee)
                new_notes = old_notes if notes is _UNSET else _text(notes)

                cash_changed = (
                    old_method != new_method
                    or (new_method == "cash" and new_amount != old_amount)
                )
                if old_method == "cash" and cash_changed and shift_status != "open":
                    raise ForgeError(
                        "Cash expenses from a closed register shift cannot be changed. "
                        "Record an adjustment or void the expense while a shift is open."
                    )

                new_shift_id = old_shift_id
                if old_method == "cash" and new_method == "bank":
                    conn.execute(
                        """
                        DELETE FROM cash_movements
                        WHERE reference_type = 'expense' AND reference_id = ?
                          AND movement_type = 'expense'
                        """,
                        (expense_id,),
                    )
                    new_shift_id = None
                elif old_method == "bank" and new_method == "cash":
                    new_shift_id = self._open_shift(conn)
                    if new_shift_id is None:
                        raise ForgeError(
                            "Open a register shift before changing an expense to cash."
                        )
                    conn.execute(
                        """
                        INSERT INTO cash_movements
                            (shift_id, movement_type, amount_paisa, reference_type,
                             reference_id, note, created_by)
                        VALUES (?, 'expense', ?, 'expense', ?, ?, ?)
                        """,
                        (
                            new_shift_id,
                            -new_amount,
                            expense_id,
                            f"Expense: {new_category} - {new_description}",
                            actor_id,
                        ),
                    )
                elif old_method == "cash" and new_method == "cash":
                    if shift_status == "open":
                        if new_amount != old_amount:
                            conn.execute(
                                """
                                UPDATE cash_movements
                                SET amount_paisa = ?, note = ?
                                WHERE reference_type = 'expense' AND reference_id = ?
                                  AND movement_type = 'expense'
                                """,
                                (
                                    -new_amount,
                                    f"Expense: {new_category} - {new_description}",
                                    expense_id,
                                ),
                            )
                        else:
                            conn.execute(
                                """
                                UPDATE cash_movements
                                SET note = ?
                                WHERE reference_type = 'expense' AND reference_id = ?
                                  AND movement_type = 'expense'
                                """,
                                (
                                    f"Expense: {new_category} - {new_description}",
                                    expense_id,
                                ),
                            )

                conn.execute(
                    """
                    UPDATE expenses
                    SET category = ?, description = ?, amount_paisa = ?, paid_from = ?,
                        shift_id = ?, payee = ?, notes = ?,
                        updated_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (
                        new_category,
                        new_description,
                        new_amount,
                        new_method,
                        new_shift_id,
                        new_payee,
                        new_notes,
                        expense_id,
                    ),
                )
                self._audit.log(
                    "expense.updated",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="expense",
                    entity_id=expense_id,
                    detail=(
                        f"category={old_category}->{new_category}, "
                        f"amount={format_amount(old_amount)}->{format_amount(new_amount)}, "
                        f"paid_from={old_method}->{new_method}, "
                        f"description={new_description}"
                    ),
                    conn=conn,
                )
        return self.get_expense(expense_id)

    # ------------------------------------------------------------------ void
    def void_expense(self, actor: object, expense_id: int, reason: str) -> Expense:
        require_permission(actor, "purchases.manage")
        actor_id, actor_name = _actor_fields(actor)
        if actor_id is None:
            raise ForgeError("Sign in before voiding an expense.")
        reason = _text(reason)
        if not reason:
            raise ForgeError("Enter a reason for voiding the expense.")

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT * FROM expenses WHERE id = ?", (expense_id,)
                ).fetchone()
                if row is None:
                    raise ForgeError("Expense not found.")
                if str(row["status"] or "posted") == "void":
                    raise ForgeError("That expense is already void.")
                amount = int(row["amount_paisa"])
                method = str(row["paid_from"] or "cash")
                refund = 0
                if method == "cash":
                    shift_id = self._open_shift(conn)
                    if shift_id is None:
                        raise ForgeError(
                            "Open a register shift before voiding a cash expense "
                            "(the paid cash must be refunded into the drawer)."
                        )
                    conn.execute(
                        """
                        INSERT INTO cash_movements
                            (shift_id, movement_type, amount_paisa, reference_type,
                             reference_id, note, created_by)
                        VALUES (?, 'deposit', ?, 'expense_void', ?, ?, ?)
                        """,
                        (
                            shift_id,
                            amount,
                            expense_id,
                            f"Refund for void expense #{expense_id}: {reason}",
                            actor_id,
                        ),
                    )
                    refund = amount
                conn.execute(
                    """
                    UPDATE expenses
                    SET status = 'void', void_reason = ?, voided_by = ?,
                        voided_at = datetime('now', 'localtime'),
                        updated_at = datetime('now', 'localtime')
                    WHERE id = ? AND status = 'posted'
                    """,
                    (reason, actor_id, expense_id),
                )
                self._audit.log(
                    "expense.voided",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="expense",
                    entity_id=expense_id,
                    detail=(
                        f"category={row['category']}, amount={format_amount(amount)}, "
                        f"refund={format_amount(refund)}, reason={reason}"
                    ),
                    conn=conn,
                )
        return self.get_expense(expense_id)
