"""Authentication service: first-run administrator setup and sign-in.

All business rules live here so the GUI stays thin and every rule can be
tested without a display.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.security import (
    generate_salt,
    hash_password,
    validate_password,
    verify_password,
)
from forgepos.modules.auth.models import User
from forgepos.modules.auth.repository import RoleRepository, UserRepository

INVALID_CREDENTIALS_MESSAGE = "Incorrect username or password. Please try again."
DISABLED_ACCOUNT_MESSAGE = "This account is disabled. Please contact the administrator."
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 5
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{3,20}$")

# A fixed dummy salt/hash so unknown usernames take as long to reject as wrong
# passwords, without revealing whether an account exists.
_DUMMY_SALT = "00" * 16
_DUMMY_HASH = "0" * 64


class AuthError(Exception):
    """A user-facing authentication or setup error with a safe message."""


@dataclass(frozen=True)
class InitialAdminData:
    """Form values collected by the first-run administrator setup screen."""

    full_name: str
    username: str
    password: str
    confirm_password: str


class AuthService:
    def __init__(self, db: Database, audit: AuditRepository | None = None) -> None:
        self._repo = UserRepository(db)
        self._roles = RoleRepository(db)
        self._audit = audit or AuditRepository(db)

    # ------------------------------------------------------------------ setup
    def needs_setup(self) -> bool:
        """Return True when no user account exists yet (first run)."""
        return self._repo.count_users() == 0

    def create_initial_admin(self, data: InitialAdminData) -> User:
        """Create the first administrator account. Only allowed while no users exist."""
        full_name = data.full_name.strip()
        username = data.username.strip()

        errors: list[str] = []
        if not full_name:
            errors.append("Full name is required.")
        if not username:
            errors.append("Username is required.")
        elif not USERNAME_PATTERN.fullmatch(username):
            errors.append(
                "Username must be 3-20 characters using letters, numbers, "
                "dots, dashes or underscores."
            )
        errors.extend(validate_password(data.password))
        if data.password != data.confirm_password:
            errors.append("Passwords do not match.")

        if not self.needs_setup():
            raise AuthError("Initial setup has already been completed. Please sign in.")
        if errors:
            raise AuthError("\n".join(errors))
        if self._repo.username_exists(username):
            raise AuthError("That username is already taken.")

        salt = generate_salt()
        password_hash = hash_password(data.password, salt)
        try:
            user_id = self._repo.create_user(
                username=username,
                full_name=full_name,
                role="admin",
                password_salt=salt,
                password_hash=password_hash,
            )
        except sqlite3.IntegrityError as exc:
            raise AuthError("That username is already taken.") from exc

        self._audit.log(
            "admin.created",
            user_id=user_id,
            username=username,
            entity_type="user",
            entity_id=user_id,
            detail="Initial administrator account created.",
        )
        return self.get_user(user_id)

    # ------------------------------------------------------------------- auth
    def authenticate(self, username: str, password: str) -> User:
        """Verify credentials and return the signed-in user, or raise AuthError."""
        username = username.strip()
        if not username or not password:
            raise AuthError("Please enter both username and password.")

        row = self._repo.get_by_username(username)
        if row is None:
            verify_password(password, _DUMMY_SALT, _DUMMY_HASH)
            self._audit.log(
                "auth.login_failed",
                username=username,
                detail="Unknown username.",
            )
            raise AuthError(INVALID_CREDENTIALS_MESSAGE)

        locked_until = self._parse_timestamp(row["locked_until"])
        if locked_until is not None and locked_until > datetime.now():
            self._audit.log(
                "auth.login_blocked",
                user_id=row["id"],
                username=row["username"],
                detail="Account is temporarily locked.",
            )
            raise AuthError(self._lock_message(locked_until))

        if not verify_password(password, row["password_salt"], row["password_hash"]):
            self._repo.register_failed_attempt(
                row["id"],
                max_attempts=MAX_FAILED_ATTEMPTS,
                lock_minutes=LOCKOUT_MINUTES,
            )
            self._audit.log(
                "auth.login_failed",
                user_id=row["id"],
                username=row["username"],
                detail="Wrong password.",
            )
            updated = self._repo.get_by_id(row["id"])
            new_lock = self._parse_timestamp(updated["locked_until"]) if updated else None
            if new_lock is not None and new_lock > datetime.now():
                raise AuthError(
                    f"Too many failed sign-in attempts. Account locked for "
                    f"{LOCKOUT_MINUTES} minutes."
                )
            raise AuthError(INVALID_CREDENTIALS_MESSAGE)

        if not row["is_active"]:
            self._audit.log(
                "auth.login_failed",
                user_id=row["id"],
                username=row["username"],
                detail="Account is disabled.",
            )
            raise AuthError(DISABLED_ACCOUNT_MESSAGE)

        self._repo.register_login_success(row["id"])
        self._audit.log(
            "auth.login_success",
            user_id=row["id"],
            username=row["username"],
            detail="Signed in.",
        )
        return self.get_user(row["id"])

    def logout(self, user: User) -> None:
        """Record that ``user`` signed out (the register is not closed by logout)."""
        self._audit.log(
            "auth.logout",
            user_id=user.id,
            username=user.username,
            detail="Signed out.",
        )

    # ---------------------------------------------------------------- helpers
    def get_user(self, user_id: int) -> User:
        row = self._repo.get_by_id(user_id)
        if row is None:
            raise AuthError("Account not found.")
        return User.from_row(row, self._roles.permissions_for(str(row["role"])))

    @staticmethod
    def _parse_timestamp(value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None

    @staticmethod
    def _lock_message(locked_until: datetime) -> str:
        remaining_seconds = (locked_until - datetime.now()).total_seconds()
        minutes = max(1, int(remaining_seconds // 60) + 1)
        return (
            "Too many failed sign-in attempts. "
            f"Please try again in {minutes} minute(s)."
        )
