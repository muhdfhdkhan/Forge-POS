"""Append-only audit trail for sensitive and security-relevant actions."""

from __future__ import annotations

import sqlite3
from contextlib import closing

from forgepos.core.database import Database

_INSERT_SQL = """
    INSERT INTO audit_logs
        (user_id, username, action, entity_type, entity_id, detail)
    VALUES (?, ?, ?, ?, ?, ?)
"""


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
        conn: sqlite3.Connection | None = None,
    ) -> None:
        """Record an event.

        Pass ``conn`` when the event must commit or roll back together with an
        open transaction owned by the caller.
        """
        params = (
            user_id,
            username,
            action,
            entity_type,
            None if entity_id is None else str(entity_id),
            detail,
        )
        if conn is not None:
            conn.execute(_INSERT_SQL, params)
            return
        with closing(self._db.connect()) as own:
            with own:
                own.execute(_INSERT_SQL, params)
