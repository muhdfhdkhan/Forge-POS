"""Register shift management: opening cash, cash movements, closing and auto-close.

Rules:
- Only one register shift may be open on this terminal at a time.
- Expected cash = opening cash + every recorded cash movement for the shift
  (cash sales add to it; expenses, refunds and withdrawals reduce it).
- A cashier may only close a shift by entering the counted cash. If the counted
  cash differs from expected, a note explaining the variance is required.
- Automatic closing never invents a counted amount: the shift is marked
  ``auto_closed`` with the expected cash recorded and counted/difference left
  empty, and the reason is written to the audit log.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from sqlite3 import Row

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.core.money import format_amount
from forgepos.modules.auth.permissions import require_permission
from forgepos.modules.settings.service import SettingsService

STATUS_LABELS: dict[str, str] = {
    "open": "Open",
    "closed": "Closed",
    "auto_closed": "Auto-closed",
}

MOVEMENT_LABELS: dict[str, str] = {
    "sale": "Cash sale",
    "expense": "Expense",
    "refund": "Refund",
    "deposit": "Cash in",
    "withdrawal": "Cash out",
}


@dataclass(frozen=True)
class Shift:
    id: int
    opened_by: int
    opened_by_name: str
    opened_at: str
    opening_cash_paisa: int
    closed_by: int | None
    closed_by_name: str
    closed_at: str | None
    expected_cash_paisa: int | None
    counted_cash_paisa: int | None
    difference_paisa: int | None
    closing_note: str
    close_reason: str
    status: str

    @property
    def is_open(self) -> bool:
        return self.status == "open"

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status.replace("_", " ").title())

    @staticmethod
    def _from_row(row: Row) -> "Shift":
        keys = row.keys()
        return Shift(
            id=int(row["id"]),
            opened_by=int(row["opened_by"]),
            opened_by_name=str(row["opened_by_name"]) if "opened_by_name" in keys and row["opened_by_name"] else f"User #{row['opened_by']}",
            opened_at=str(row["opened_at"]),
            opening_cash_paisa=int(row["opening_cash_paisa"]),
            closed_by=int(row["closed_by"]) if row["closed_by"] is not None else None,
            closed_by_name=str(row["closed_by_name"]) if "closed_by_name" in keys and row["closed_by_name"] else "",
            closed_at=row["closed_at"],
            expected_cash_paisa=(
                int(row["expected_cash_paisa"]) if row["expected_cash_paisa"] is not None else None
            ),
            counted_cash_paisa=(
                int(row["counted_cash_paisa"]) if row["counted_cash_paisa"] is not None else None
            ),
            difference_paisa=(
                int(row["difference_paisa"]) if row["difference_paisa"] is not None else None
            ),
            closing_note=str(row["closing_note"]),
            close_reason=str(row["close_reason"]),
            status=str(row["status"]),
        )


@dataclass(frozen=True)
class CashMovement:
    id: int
    movement_type: str
    amount_paisa: int
    reference_type: str
    reference_id: int | None
    note: str
    created_by_name: str
    created_at: str

    @property
    def type_label(self) -> str:
        return MOVEMENT_LABELS.get(self.movement_type, self.movement_type.title())

    @staticmethod
    def _from_row(row: Row) -> "CashMovement":
        return CashMovement(
            id=int(row["id"]),
            movement_type=str(row["movement_type"]),
            amount_paisa=int(row["amount_paisa"]),
            reference_type=str(row["reference_type"] or ""),
            reference_id=int(row["reference_id"]) if row["reference_id"] is not None else None,
            note=str(row["note"]),
            created_by_name=str(row["created_by_name"] or ""),
            created_at=str(row["created_at"]),
        )


_SHIFT_SELECT = """
    SELECT s.*,
           ou.full_name AS opened_by_name,
           cu.full_name AS closed_by_name
    FROM shifts s
    LEFT JOIN users ou ON ou.id = s.opened_by
    LEFT JOIN users cu ON cu.id = s.closed_by
"""


def _actor_fields(actor: object) -> tuple[int | None, str | None]:
    return getattr(actor, "id", None), getattr(actor, "username", None)


def _parse_local(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")


def _clean_cash(value: object, label: str) -> int:
    if isinstance(value, bool):
        raise ForgeError(f"{label} must be zero or more.")
    try:
        amount = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ForgeError(f"{label} must be zero or more.") from exc
    if amount < 0:
        raise ForgeError(f"{label} must be zero or more.")
    return amount


class RegisterService:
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
    def get_open_shift(self) -> Shift | None:
        with closing(self._db.connect()) as conn:
            row = conn.execute(_SHIFT_SELECT + " WHERE s.status = 'open' ORDER BY s.id DESC LIMIT 1").fetchone()
        return Shift._from_row(row) if row is not None else None

    def get_shift(self, shift_id: int) -> Shift:
        with closing(self._db.connect()) as conn:
            row = conn.execute(_SHIFT_SELECT + " WHERE s.id = ?", (shift_id,)).fetchone()
        if row is None:
            raise ForgeError("Register shift not found.")
        return Shift._from_row(row)

    def list_shifts(self, limit: int = 50) -> list[Shift]:
        limit = max(1, min(int(limit), 500))
        with closing(self._db.connect()) as conn:
            rows = conn.execute(
                _SHIFT_SELECT + " ORDER BY CASE s.status WHEN 'open' THEN 0 ELSE 1 END, s.id DESC LIMIT ?",
                (limit,),
            )
            return [Shift._from_row(row) for row in rows]

    def expected_cash(self, shift_id: int) -> int:
        """Opening cash plus every recorded cash movement for the shift."""
        with closing(self._db.connect()) as conn:
            row = conn.execute("SELECT opening_cash_paisa FROM shifts WHERE id = ?", (shift_id,)).fetchone()
            if row is None:
                raise ForgeError("Register shift not found.")
            movements = conn.execute(
                "SELECT COALESCE(SUM(amount_paisa), 0) AS total FROM cash_movements WHERE shift_id = ?",
                (shift_id,),
            ).fetchone()["total"]
        return int(row["opening_cash_paisa"]) + int(movements)

    def cash_sales_total(self, shift_id: int) -> int:
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(amount_paisa), 0) AS total FROM cash_movements
                WHERE shift_id = ? AND movement_type = 'sale'
                """,
                (shift_id,),
            ).fetchone()
        return int(row["total"])

    def list_cash_movements(self, shift_id: int) -> list[CashMovement]:
        with closing(self._db.connect()) as conn:
            rows = conn.execute(
                """
                SELECT m.*, u.full_name AS created_by_name
                FROM cash_movements m
                LEFT JOIN users u ON u.id = m.created_by
                WHERE m.shift_id = ?
                ORDER BY m.id
                """,
                (shift_id,),
            )
            return [CashMovement._from_row(row) for row in rows]

    # ------------------------------------------------------------------ writes
    def open_shift(self, actor: object, opening_cash_paisa: object) -> Shift:
        require_permission(actor, "shifts.manage")
        opening = _clean_cash(opening_cash_paisa, "Opening cash")
        actor_id, actor_name = _actor_fields(actor)
        if actor_id is None:
            raise ForgeError("Sign in before opening the register.")

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT id FROM shifts WHERE status = 'open' LIMIT 1"
                ).fetchone()
                if existing is not None:
                    raise ForgeError("A register shift is already open. Close it before opening another.")
                try:
                    cursor = conn.execute(
                        """
                        INSERT INTO shifts (opened_by, opening_cash_paisa, status)
                        VALUES (?, ?, 'open')
                        """,
                        (actor_id, opening),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ForgeError(
                        "A register shift is already open. Close it before opening another."
                    ) from exc
                shift_id = int(cursor.lastrowid)
                self._audit.log(
                    "shift.opened",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="shift",
                    entity_id=shift_id,
                    detail=f"opening_cash={format_amount(opening)}",
                    conn=conn,
                )
        return self.get_shift(shift_id)

    def close_shift(self, actor: object, counted_cash_paisa: object, note: str = "") -> Shift:
        require_permission(actor, "shifts.manage")
        counted = _clean_cash(counted_cash_paisa, "Counted cash")
        note = (note or "").strip()
        actor_id, actor_name = _actor_fields(actor)

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                shift = conn.execute(
                    "SELECT * FROM shifts WHERE status = 'open' ORDER BY id DESC LIMIT 1"
                ).fetchone()
                if shift is None:
                    raise ForgeError("No register shift is open. Open a shift first.")
                shift_id = int(shift["id"])
                movements = conn.execute(
                    "SELECT COALESCE(SUM(amount_paisa), 0) AS total FROM cash_movements WHERE shift_id = ?",
                    (shift_id,),
                ).fetchone()["total"]
                expected = int(shift["opening_cash_paisa"]) + int(movements)
                difference = counted - expected
                if difference != 0 and not note:
                    raise ForgeError(
                        "Counted cash differs from the expected cash. Enter a note explaining the difference."
                    )
                conn.execute(
                    """
                    UPDATE shifts
                    SET closed_by = ?, closed_at = datetime('now', 'localtime'),
                        expected_cash_paisa = ?, counted_cash_paisa = ?,
                        difference_paisa = ?, closing_note = ?,
                        close_reason = 'manual', status = 'closed'
                    WHERE id = ? AND status = 'open'
                    """,
                    (actor_id, expected, counted, difference, note, shift_id),
                )
                self._audit.log(
                    "shift.closed",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="shift",
                    entity_id=shift_id,
                    detail=(
                        f"expected={format_amount(expected)}, counted={format_amount(counted)}, "
                        f"difference={format_amount(difference)}"
                    ),
                    conn=conn,
                )
        return self.get_shift(shift_id)

    def check_auto_close(self, now: datetime | None = None) -> Shift | None:
        """Auto-close the open shift when the configured closing rule has passed.

        Returns the auto-closed shift, or ``None`` when nothing was closed.
        """
        now = now or datetime.now()
        settings = self._settings.get_all()
        if settings.get("auto_close_enabled") != "1":
            return None

        try:
            hour_text, minute_text = settings.get("closing_time", "23:59").split(":")
            hour, minute = int(hour_text), int(minute_text)
            grace = int(settings.get("auto_close_grace_minutes", "0") or "0")
        except (ValueError, TypeError):
            return None

        cutoff = now.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(minutes=grace)
        cutoff_text = cutoff.strftime("%Y-%m-%d %H:%M:%S")
        now_text = now.strftime("%Y-%m-%d %H:%M:%S")
        if now < cutoff:
            return None

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                shift = conn.execute(
                    "SELECT * FROM shifts WHERE status = 'open' ORDER BY id DESC LIMIT 1"
                ).fetchone()
                if shift is None:
                    return None
                # A shift opened after the scheduled cutoff keeps running until the next cutoff.
                if str(shift["opened_at"]) >= cutoff_text:
                    return None
                shift_id = int(shift["id"])
                movements = conn.execute(
                    "SELECT COALESCE(SUM(amount_paisa), 0) AS total FROM cash_movements WHERE shift_id = ?",
                    (shift_id,),
                ).fetchone()["total"]
                expected = int(shift["opening_cash_paisa"]) + int(movements)
                conn.execute(
                    """
                    UPDATE shifts
                    SET closed_at = ?, expected_cash_paisa = ?,
                        counted_cash_paisa = NULL, difference_paisa = NULL,
                        close_reason = 'auto', status = 'auto_closed',
                        closing_note = ?
                    WHERE id = ? AND status = 'open'
                    """,
                    (
                        now_text,
                        expected,
                        "Automatically closed at the scheduled closing time. Counted cash was not entered.",
                        shift_id,
                    ),
                )
                self._audit.log(
                    "shift.auto_closed",
                    user_id=None,
                    username="system",
                    entity_type="shift",
                    entity_id=shift_id,
                    detail=f"expected={format_amount(expected)}, counted cash not entered, cutoff={cutoff_text}",
                    conn=conn,
                )
        return self.get_shift(shift_id)
