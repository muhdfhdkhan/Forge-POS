"""Restaurant settings stored as validated key/value pairs."""

from __future__ import annotations

import re
from contextlib import closing
from decimal import Decimal, InvalidOperation

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.modules.auth.permissions import require_permission

DEFAULTS: dict[str, str] = {
    "restaurant_name": "ForgePOS Restaurant",
    "restaurant_address": "",
    "restaurant_phone": "",
    "restaurant_logo": "",
    "currency_code": "PKR",
    "currency_symbol": "Rs.",
    "tax_enabled": "0",
    "tax_percent": "0",
    "receipt_footer": "Thank you for dining with us!",
    "receipt_width": "80",
    "backup_location": "",
    "auto_close_enabled": "0",
    "closing_time": "23:59",
    "auto_close_grace_minutes": "15",
}

_TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_BOOL_KEYS = ("tax_enabled", "auto_close_enabled")


def _normalise_bool(key: str, value: object) -> str:
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return "1"
    if text in ("0", "false", "no", "off", ""):
        return "0"
    raise ForgeError(f"{key.replace('_', ' ').capitalize()} must be on or off.")


def _normalise_tax_percent(value: object) -> str:
    text = str(value).strip().rstrip("%").strip()
    if not text:
        text = "0"
    try:
        percent = Decimal(text)
    except InvalidOperation as exc:
        raise ForgeError("Tax percent must be a number between 0 and 100.") from exc
    if not percent.is_finite() or percent < 0 or percent > 100:
        raise ForgeError("Tax percent must be a number between 0 and 100.")
    normalised = format(percent.normalize(), "f")
    return normalised if normalised else "0"


class SettingsService:
    def __init__(self, db: Database, audit: AuditRepository | None = None) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)

    def get_all(self) -> dict[str, str]:
        """Return every setting, falling back to defaults for missing keys."""
        values = dict(DEFAULTS)
        with closing(self._db.connect()) as conn:
            for row in conn.execute("SELECT key, value FROM settings"):
                if row["key"] in values:
                    values[row["key"]] = row["value"]
        return values

    def get(self, key: str) -> str:
        if key not in DEFAULTS:
            raise KeyError(key)
        with closing(self._db.connect()) as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row is not None else DEFAULTS[key]

    def update(self, actor: object, values: dict[str, object]) -> dict[str, str]:
        """Validate and persist settings. Requires ``settings.manage``."""
        require_permission(actor, "settings.manage")

        unknown = set(values) - set(DEFAULTS)
        if unknown:
            raise ForgeError(f"Unknown setting(s): {', '.join(sorted(unknown))}")

        cleaned: dict[str, str] = {key: str(value if value is not None else "").strip() for key, value in values.items()}

        if "restaurant_name" in cleaned and not cleaned["restaurant_name"]:
            raise ForgeError("Restaurant name is required.")
        if "currency_symbol" in cleaned and not cleaned["currency_symbol"]:
            raise ForgeError("Currency symbol is required.")

        for flag in _BOOL_KEYS:
            if flag in cleaned:
                cleaned[flag] = _normalise_bool(flag, cleaned[flag])
        if "tax_percent" in cleaned:
            cleaned["tax_percent"] = _normalise_tax_percent(cleaned["tax_percent"])
        if "receipt_width" in cleaned:
            width = cleaned["receipt_width"].lower().replace("mm", "").strip()
            if width not in ("58", "80"):
                raise ForgeError("Receipt width must be 58 mm or 80 mm.")
            cleaned["receipt_width"] = width
        if "closing_time" in cleaned:
            if not _TIME_PATTERN.fullmatch(cleaned["closing_time"]):
                raise ForgeError("Closing time must use the 24-hour HH:MM format (for example 23:30).")
        if "auto_close_grace_minutes" in cleaned:
            try:
                grace = int(cleaned["auto_close_grace_minutes"])
            except ValueError as exc:
                raise ForgeError("Grace minutes must be a whole number between 0 and 240.") from exc
            if grace < 0 or grace > 240:
                raise ForgeError("Grace minutes must be a whole number between 0 and 240.")
            cleaned["auto_close_grace_minutes"] = str(grace)

        # Validate the combined result (for example tax enabled needs a rate).
        merged = self.get_all()
        merged.update(cleaned)
        if merged["tax_enabled"] == "1" and Decimal(merged["tax_percent"]) <= 0:
            raise ForgeError("Enter a tax percentage greater than 0, or turn tax off.")

        with closing(self._db.connect()) as conn:
            with conn:
                for key, value in cleaned.items():
                    conn.execute(
                        """
                        INSERT INTO settings (key, value, updated_at)
                        VALUES (?, ?, datetime('now', 'localtime'))
                        ON CONFLICT(key) DO UPDATE SET
                            value = excluded.value,
                            updated_at = excluded.updated_at
                        """,
                        (key, value),
                    )
                self._audit.log(
                    "settings.updated",
                    user_id=getattr(actor, "id", None),
                    username=getattr(actor, "username", None),
                    entity_type="settings",
                    detail=", ".join(sorted(cleaned)) or "no changes",
                    conn=conn,
                )
        return self.get_all()
