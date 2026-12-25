"""Parameterised SQL access for users and roles."""

from __future__ import annotations

import sqlite3
from contextlib import closing

from forgepos.core.database import Database
from forgepos.modules.auth.permissions import parse_permissions


class RoleRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def list_roles(self) -> list[sqlite3.Row]:
        with closing(self._db.connect()) as conn:
            return list(conn.execute("SELECT * FROM roles ORDER BY id"))

    def get_by_code(self, code: str) -> sqlite3.Row | None:
        with closing(self._db.connect()) as conn:
            return conn.execute("SELECT * FROM roles WHERE code = ?", (code,)).fetchone()

    def permissions_for(self, code: str) -> frozenset[str]:
        row = self.get_by_code(code)
        if row is None:
            return frozenset()
        return parse_permissions(row["permissions"])


class UserRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def count_users(self) -> int:
        with closing(self._db.connect()) as conn:
            row = conn.execute("SELECT COUNT(*) AS total FROM users").fetchone()
            return int(row["total"])

    def count_active_admins(self, exclude_user_id: int | None = None) -> int:
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS total FROM users
                WHERE role = 'admin' AND is_active = 1 AND id != COALESCE(?, -1)
                """,
                (exclude_user_id,),
            ).fetchone()
            return int(row["total"])

    def username_exists(self, username: str, exclude_user_id: int | None = None) -> bool:
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM users WHERE username = ? AND id != COALESCE(?, -1) LIMIT 1",
                (username, exclude_user_id),
            ).fetchone()
            return row is not None

    def get_by_username(self, username: str) -> sqlite3.Row | None:
        with closing(self._db.connect()) as conn:
            return conn.execute(
                "SELECT * FROM users WHERE username = ? LIMIT 1", (username,)
            ).fetchone()

    def get_by_id(self, user_id: int) -> sqlite3.Row | None:
        with closing(self._db.connect()) as conn:
            return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    def list_users(self) -> list[sqlite3.Row]:
        with closing(self._db.connect()) as conn:
            return list(conn.execute("SELECT * FROM users ORDER BY id"))

    def create_user(
        self,
        *,
        username: str,
        full_name: str,
        role: str,
        password_salt: str,
        password_hash: str,
    ) -> int:
        with closing(self._db.connect()) as conn:
            with conn:
                cursor = conn.execute(
                    """
                    INSERT INTO users
                        (username, full_name, role, password_salt, password_hash)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (username, full_name, role, password_salt, password_hash),
                )
                return int(cursor.lastrowid)

    def update_user(self, user_id: int, *, full_name: str, role: str, is_active: bool) -> None:
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute(
                    """
                    UPDATE users
                    SET full_name = ?, role = ?, is_active = ?,
                        updated_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (full_name, role, 1 if is_active else 0, user_id),
                )

    def update_password(self, user_id: int, *, password_salt: str, password_hash: str) -> None:
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute(
                    """
                    UPDATE users
                    SET password_salt = ?, password_hash = ?,
                        failed_attempts = 0, locked_until = NULL,
                        updated_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (password_salt, password_hash, user_id),
                )

    def register_failed_attempt(
        self, user_id: int, *, max_attempts: int, lock_minutes: int
    ) -> None:
        """Count a failed sign-in and lock the account once the limit is reached.

        If an earlier lock has already expired, counting restarts from one.
        """
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute(
                    """
                    UPDATE users
                    SET failed_attempts = CASE
                            WHEN locked_until IS NOT NULL
                                 AND locked_until <= datetime('now', 'localtime')
                            THEN 1
                            ELSE failed_attempts + 1
                        END,
                        locked_until = CASE
                            WHEN locked_until IS NOT NULL
                                 AND locked_until <= datetime('now', 'localtime')
                            THEN NULL
                            WHEN failed_attempts + 1 >= ?
                            THEN datetime('now', 'localtime', ?)
                            ELSE NULL
                        END,
                        updated_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (max_attempts, f"+{int(lock_minutes)} minutes", user_id),
                )

    def register_login_success(self, user_id: int) -> None:
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute(
                    """
                    UPDATE users
                    SET failed_attempts = 0,
                        locked_until = NULL,
                        last_login_at = datetime('now', 'localtime'),
                        updated_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (user_id,),
                )
