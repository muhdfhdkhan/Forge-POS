"""Restaurant settings stored as validated key/value pairs."""

from __future__ import annotations

import re
from contextlib import closing
from decimal import Decimal, InvalidOperation

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.core.security import deobfuscate_secret, obfuscate_secret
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
    # ---- printing ---------------------------------------------------------
    "print_mode": "both",
    "print_transport": "auto",
    "receipt_printer": "",
    "kitchen_printer": "",
    "kitchen_show_prices": "0",
    # ---- scheduled backups -------------------------------------------------
    "backup_enabled": "0",
    "backup_times": "",
    "backup_retention": "30",
    # ---- activation e-mail delivery ---------------------------------------
    "license_email": "",
    "smtp_host": "smtp.gmail.com",
    "smtp_port": "587",
    "smtp_username": "",
    "smtp_password": "",
}

PRINT_MODES: dict[str, str] = {
    "customer": "Customer receipt only",
    "kitchen": "Kitchen slip only",
    "both": "Both receipt and kitchen slip",
}

PRINT_TRANSPORTS: dict[str, str] = {
    "auto": "Auto (thermal ESC/POS or Windows driver)",
    "raw": "Thermal printer (raw ESC/POS)",
    "gdi": "Windows printer driver (graphics)",
}

_TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_BOOL_KEYS = ("tax_enabled", "auto_close_enabled", "kitchen_show_prices", "backup_enabled")
_SECRET_KEYS = ("smtp_password",)


def _normalise_bool(key: str, value: object) -> str:
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return "1"
    if text in ("0", "false", "no", "off", ""):
        return "0"
    label = key.replace("_", " ")
    raise ForgeError(f"{label[:1].upper()}{label[1:]} must be on or off.")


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


def _normalise_times(value: object) -> str:
    """Normalise a comma/space separated list of 24-hour backup times."""
    parts = [part for part in re.split(r"[,;\s]+", str(value or "").strip()) if part]
    cleaned: list[str] = []
    for part in parts:
        if not _TIME_PATTERN.fullmatch(part):
            raise ForgeError(
                "Backup times must use the 24-hour HH:MM format, separated by commas "
                "(for example 14:00, 22:30)."
            )
        if part not in cleaned:
            cleaned.append(part)
    if len(cleaned) > 12:
        raise ForgeError("Enter at most 12 backup times per day.")
    return ", ".join(sorted(cleaned))


class SettingsService:
    def __init__(self, db: Database, audit: AuditRepository | None = None) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)

    def _raw(self, key: str) -> str | None:
        with closing(self._db.connect()) as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def get_all(self) -> dict[str, str]:
        """Return every setting, falling back to defaults for missing keys.

        Secrets (the SMTP app password) are never included: the key is present as
        an empty string so the settings form can leave it blank to keep the
        current value.
        """
        values = dict(DEFAULTS)
        with closing(self._db.connect()) as conn:
            for row in conn.execute("SELECT key, value FROM settings"):
                if row["key"] in values:
                    values[row["key"]] = "" if row["key"] in _SECRET_KEYS else row["value"]
        return values

    def get(self, key: str) -> str:
        if key not in DEFAULTS:
            raise KeyError(key)
        raw = self._raw(key)
        if raw is None:
            return DEFAULTS[key]
        if key in _SECRET_KEYS:
            return deobfuscate_secret(raw)
        return raw

    def smtp_config(self) -> dict[str, object]:
        """Return the decoded mail-delivery configuration for activation e-mails."""
        values = self.get_all()
        try:
            port = int(values.get("smtp_port", "587") or "587")
        except ValueError:
            port = 587
        return {
            "host": values.get("smtp_host", "smtp.gmail.com"),
            "port": port,
            "username": values.get("smtp_username", ""),
            "password": self.get("smtp_password"),
            "owner_email": values.get("license_email", ""),
        }

    # ------------------------------------------------------------------ writes
    def update(self, actor: object, values: dict[str, object]) -> dict[str, str]:
        """Validate and persist settings. Requires ``settings.manage``."""
        require_permission(actor, "settings.manage")

        unknown = set(values) - set(DEFAULTS)
        if unknown:
            raise ForgeError(f"Unknown setting(s): {', '.join(sorted(unknown))}")

        cleaned: dict[str, str] = {
            key: str(value if value is not None else "").strip() for key, value in values.items()
        }

        # A blank secret field means "keep the current secret".
        for secret in _SECRET_KEYS:
            if secret in cleaned and not cleaned[secret]:
                del cleaned[secret]

        if "restaurant_name" in cleaned and not cleaned["restaurant_name"]:
            raise ForgeError("Restaurant name is required.")
        if "currency_symbol" in cleaned and not cleaned["currency_symbol"]:
            raise ForgeError("Currency symbol is required.")

        # ---- restaurant logo ----------------------------------------------
        if "restaurant_logo" in cleaned:
            from forgepos.core.branding import clear_stored_logos, store_logo

            if cleaned["restaurant_logo"]:
                cleaned["restaurant_logo"] = store_logo(cleaned["restaurant_logo"])
            else:
                clear_stored_logos()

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
                raise ForgeError(
                    "Closing time must use the 24-hour HH:MM format (for example 23:30)."
                )
        if "auto_close_grace_minutes" in cleaned:
            try:
                grace = int(cleaned["auto_close_grace_minutes"])
            except ValueError as exc:
                raise ForgeError("Grace minutes must be a whole number between 0 and 240.") from exc
            if grace < 0 or grace > 240:
                raise ForgeError("Grace minutes must be a whole number between 0 and 240.")
            cleaned["auto_close_grace_minutes"] = str(grace)

        # ---- printing ------------------------------------------------------
        if "print_mode" in cleaned:
            mode = cleaned["print_mode"].lower()
            if mode not in PRINT_MODES:
                raise ForgeError("Print mode must be customer, kitchen or both.")
            cleaned["print_mode"] = mode
        if "print_transport" in cleaned:
            transport = cleaned["print_transport"].lower()
            if transport not in PRINT_TRANSPORTS:
                raise ForgeError(
                    "Printing method must be auto, thermal ESC/POS or Windows printer driver."
                )
            cleaned["print_transport"] = transport
        if "receipt_printer" in cleaned and len(cleaned["receipt_printer"]) > 120:
            raise ForgeError("Receipt printer name is too long.")
        if "kitchen_printer" in cleaned and len(cleaned["kitchen_printer"]) > 120:
            raise ForgeError("Kitchen printer name is too long.")

        # ---- backup schedule ----------------------------------------------
        if "backup_times" in cleaned:
            cleaned["backup_times"] = _normalise_times(cleaned["backup_times"])
        if "backup_retention" in cleaned:
            try:
                retention = int(cleaned["backup_retention"])
            except ValueError as exc:
                raise ForgeError(
                    "Backups to keep must be a whole number between 1 and 365."
                ) from exc
            if retention < 1 or retention > 365:
                raise ForgeError("Backups to keep must be a whole number between 1 and 365.")
            cleaned["backup_retention"] = str(retention)

        # ---- activation e-mail --------------------------------------------
        if "license_email" in cleaned and cleaned["license_email"]:
            if not _EMAIL_PATTERN.fullmatch(cleaned["license_email"]):
                raise ForgeError(
                    "Owner email must be a valid email address (for example owner@gmail.com)."
                )
        if "smtp_host" in cleaned and not cleaned["smtp_host"]:
            raise ForgeError("SMTP server is required (for example smtp.gmail.com).")
        if "smtp_port" in cleaned:
            try:
                port = int(cleaned["smtp_port"])
            except ValueError as exc:
                raise ForgeError("SMTP port must be a whole number between 1 and 65535.") from exc
            if port < 1 or port > 65535:
                raise ForgeError("SMTP port must be a whole number between 1 and 65535.")
            cleaned["smtp_port"] = str(port)
        if "smtp_username" in cleaned and cleaned["smtp_username"]:
            if not _EMAIL_PATTERN.fullmatch(cleaned["smtp_username"]):
                raise ForgeError(
                    "SMTP username must be the full Gmail address (for example yourname@gmail.com)."
                )
        for secret in _SECRET_KEYS:
            if secret in cleaned:
                cleaned[secret] = obfuscate_secret(cleaned[secret])

        # Validate the combined result (for example tax enabled needs a rate).
        merged = self.get_all()
        merged.update({key: value for key, value in cleaned.items() if key not in _SECRET_KEYS})
        if merged["tax_enabled"] == "1" and Decimal(merged["tax_percent"]) <= 0:
            raise ForgeError("Enter a tax percentage greater than 0, or turn tax off.")
        if merged["backup_enabled"] == "1" and not merged["backup_times"]:
            raise ForgeError(
                "Add at least one backup time in HH:MM format, or turn automatic backups off."
            )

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
