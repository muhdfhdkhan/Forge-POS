"""Append-only audit trail for sensitive and security-relevant actions."""

from __future__ import annotations

from contextlib import closing

from forgepos.core.database import Database


class AuditRepository:
    """Writes audit events. Never pass passwords or secrets in ``detail``."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def log(
        self,
        action: str,
        *,
        user_id: int | None = None,
        username: str | None = None,
        entity_type: str | None = None,
        entity_id: str | int | None = None,
        detail: str | None = None,
    ) -> None:
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO audit_logs
                        (user_id, username, action, entity_type, entity_id, detail)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        username,
                        action,
                        entity_type,
                        None if entity_id is None else str(entity_id),
                        detail,
                    ),
                )
