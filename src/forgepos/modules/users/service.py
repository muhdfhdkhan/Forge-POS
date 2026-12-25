"""Staff account management with role-based permissions."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.core.security import (
    generate_salt,
    hash_password,
    validate_password,
)
from forgepos.modules.auth.models import User
from forgepos.modules.auth.permissions import parse_permissions, require_permission
from forgepos.modules.auth.repository import RoleRepository, UserRepository
from forgepos.modules.auth.service import USERNAME_PATTERN, AuthService


@dataclass(frozen=True)
class RoleInfo:
    code: str
    name: str
    description: str
    permissions: frozenset[str]


def _actor_fields(actor: object) -> tuple[int | None, str | None]:
    return getattr(actor, "id", None), getattr(actor, "username", None)


class UserService:
    """Admin-only management of staff accounts and their roles."""

    def __init__(self, db: Database, auth: AuthService, audit: AuditRepository | None = None) -> None:
        self._db = db
        self._auth = auth
        self._audit = audit or AuditRepository(db)
        self._users = UserRepository(db)
        self._roles = RoleRepository(db)

    # ------------------------------------------------------------------ reads
    def list_roles(self) -> list[RoleInfo]:
        return [
            RoleInfo(
                code=str(row["code"]),
                name=str(row["name"]),
                description=str(row["description"]),
                permissions=parse_permissions(row["permissions"]),
            )
            for row in self._roles.list_roles()
        ]

    def list_users(self) -> list[User]:
        return [
            User.from_row(row, self._roles.permissions_for(str(row["role"])))
            for row in self._users.list_users()
        ]

    # ----------------------------------------------------------------- writes
    def create_user(
        self,
        actor: object,
        *,
        full_name: str,
        username: str,
        password: str,
        role_code: str,
    ) -> User:
        require_permission(actor, "users.manage")
        full_name = full_name.strip()
        username = username.strip()

        errors: list[str] = []
        if not full_name:
            errors.append("Full name is required.")
        if not username:
            errors.append("Username is required.")
        elif not USERNAME_PATTERN.fullmatch(username):
            errors.append(
                "Username must be 3-20 characters using letters, numbers, dots, dashes or underscores."
            )
        errors.extend(validate_password(password))
        if errors:
            raise ForgeError("\n".join(errors))
        if self._roles.get_by_code(role_code) is None:
            raise ForgeError("Select a valid role.")

        salt = generate_salt()
        password_hash = hash_password(password, salt)
        actor_id, actor_name = _actor_fields(actor)

        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                taken = conn.execute(
                    "SELECT 1 FROM users WHERE username = ? LIMIT 1", (username,)
                ).fetchone()
                if taken is not None:
                    raise ForgeError("That username is already taken.")
                try:
                    cursor = conn.execute(
                        """
                        INSERT INTO users
                            (username, full_name, role, password_salt, password_hash)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (username, full_name, role_code, salt, password_hash),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ForgeError("That username is already taken.") from exc
                user_id = int(cursor.lastrowid)
                self._audit.log(
                    "user.created",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="user",
                    entity_id=user_id,
                    detail=f"username={username}, role={role_code}",
                    conn=conn,
                )
        return self._auth.get_user(user_id)

    def update_user(
        self,
        actor: object,
        user_id: int,
        *,
        full_name: str,
        role_code: str,
        is_active: bool,
        new_password: str | None = None,
    ) -> User:
        require_permission(actor, "users.manage")
        full_name = full_name.strip()
        if not full_name:
            raise ForgeError("Full name is required.")
        if self._roles.get_by_code(role_code) is None:
            raise ForgeError("Select a valid role.")

        reset_password = bool(new_password)
        new_salt = new_hash = None
        if reset_password:
            problems = validate_password(new_password or "")
            if problems:
                raise ForgeError("\n".join(problems))
            new_salt = generate_salt()
            new_hash = hash_password(new_password or "", new_salt)

        actor_id, actor_name = _actor_fields(actor)
        with closing(self._db.connect()) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT * FROM users WHERE id = ?", (user_id,)
                ).fetchone()
                if existing is None:
                    raise ForgeError("User not found.")

                if user_id == actor_id and not is_active:
                    raise ForgeError("You cannot deactivate your own account.")
                if user_id == actor_id and existing["role"] == "admin" and role_code != "admin":
                    raise ForgeError("You cannot remove your own administrator role.")
                if existing["role"] == "admin" and (not is_active or role_code != "admin"):
                    remaining = conn.execute(
                        """
                        SELECT COUNT(*) AS total FROM users
                        WHERE role = 'admin' AND is_active = 1 AND id != ?
                        """,
                        (user_id,),
                    ).fetchone()["total"]
                    if int(remaining) == 0:
                        raise ForgeError("At least one active administrator is required.")

                conn.execute(
                    """
                    UPDATE users
                    SET full_name = ?, role = ?, is_active = ?,
                        updated_at = datetime('now', 'localtime')
                    WHERE id = ?
                    """,
                    (full_name, role_code, 1 if is_active else 0, user_id),
                )
                if reset_password and new_salt and new_hash:
                    conn.execute(
                        """
                        UPDATE users
                        SET password_salt = ?, password_hash = ?,
                            failed_attempts = 0, locked_until = NULL,
                            updated_at = datetime('now', 'localtime')
                        WHERE id = ?
                        """,
                        (new_salt, new_hash, user_id),
                    )
                    self._audit.log(
                        "user.password_reset",
                        user_id=actor_id,
                        username=actor_name,
                        entity_type="user",
                        entity_id=user_id,
                        detail=f"username={existing['username']}",
                        conn=conn,
                    )
                self._audit.log(
                    "user.updated",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="user",
                    entity_id=user_id,
                    detail=f"role={role_code}, active={int(is_active)}",
                    conn=conn,
                )
        return self._auth.get_user(user_id)
