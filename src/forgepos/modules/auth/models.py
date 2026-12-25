"""Data models for the authentication module."""

from __future__ import annotations

from dataclasses import dataclass, field
from sqlite3 import Row

ROLE_LABELS: dict[str, str] = {
    "admin": "Administrator",
    "manager": "Manager",
    "cashier": "Cashier",
    "kitchen": "Kitchen Staff",
    "accountant": "Accountant",
}


@dataclass(frozen=True)
class User:
    """A safe view of a user account (never carries password fields)."""

    id: int
    username: str
    full_name: str
    role: str
    is_active: bool
    last_login_at: str | None
    created_at: str
    permissions: frozenset[str] = field(default_factory=frozenset)

    @property
    def role_label(self) -> str:
        return ROLE_LABELS.get(self.role, self.role.replace("_", " ").title())

    def has(self, permission: str) -> bool:
        """Return True when this user's role grants ``permission``."""
        if self.role == "admin":
            return True
        return permission in self.permissions

    @classmethod
    def from_row(cls, row: Row, permissions: frozenset[str] | None = None) -> "User":
        return cls(
            id=int(row["id"]),
            username=str(row["username"]),
            full_name=str(row["full_name"]),
            role=str(row["role"]),
            is_active=bool(row["is_active"]),
            last_login_at=row["last_login_at"],
            created_at=str(row["created_at"]),
            permissions=frozenset(permissions or ()),
        )
