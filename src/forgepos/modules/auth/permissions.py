"""Role permission codes and enforcement helpers."""

from __future__ import annotations

from typing import Iterable

from forgepos.core.errors import PermissionDenied

# Every permission understood by the application.
ALL_PERMISSIONS: tuple[str, ...] = (
    "dashboard.view",
    "pos.use",
    "orders.manage",
    "sales.view",
    "sales.void",
    "products.manage",
    "customers.manage",
    "shifts.manage",
    "users.manage",
    "settings.manage",
    "reports.view",
    "purchases.manage",
    "udhaar.manage",
)

PERMISSION_LABELS: dict[str, str] = {
    "dashboard.view": "View dashboard",
    "pos.use": "Use POS and take payments",
    "orders.manage": "Create, edit and cancel orders",
    "sales.view": "View sales records",
    "sales.void": "Void or reopen completed sales",
    "products.manage": "Manage products and categories",
    "customers.manage": "Manage customers",
    "shifts.manage": "Open and close the register shift",
    "users.manage": "Manage staff accounts",
    "settings.manage": "Change restaurant settings, backups and activation",
    "reports.view": "View reports and sales history",
    "purchases.manage": "Manage suppliers, purchases, expenses and stock",
    "udhaar.manage": "Manage customer udhaar and employee advances",
}


def has_permission(user: object, permission: str) -> bool:
    """Return True when ``user`` (a ``User`` instance) holds ``permission``."""
    if getattr(user, "role", "") == "admin":
        return True
    permissions: Iterable[str] = getattr(user, "permissions", ())
    return permission in permissions


def require_permission(user: object, permission: str) -> None:
    """Raise ``PermissionDenied`` when the user may not perform the action."""
    if not has_permission(user, permission):
        raise PermissionDenied(
            "You do not have permission to perform this action. "
            "Ask an administrator if you need access."
        )


def require_any_permission(user: object, *permissions: str) -> None:
    """Raise ``PermissionDenied`` unless the user holds at least one permission."""
    if not any(has_permission(user, permission) for permission in permissions):
        raise PermissionDenied(
            "You do not have permission to perform this action. "
            "Ask an administrator if you need access."
        )


def parse_permissions(raw: str | None) -> frozenset[str]:
    """Parse the JSON permission list stored on a role row."""
    import json

    if not raw:
        return frozenset()
    try:
        values = json.loads(raw)
    except ValueError:
        return frozenset()
    if not isinstance(values, list):
        return frozenset()
    return frozenset(item for item in values if isinstance(item, str))
