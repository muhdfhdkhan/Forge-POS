"""Tests for restaurant settings validation and persistence."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.modules.settings import DEFAULTS, SettingsService


@pytest.fixture()
def settings(db: Database, audit: AuditRepository) -> SettingsService:
    return SettingsService(db, audit)


def restricted_actor() -> SimpleNamespace:
    return SimpleNamespace(id=900, username="restricted", role="cashier", permissions=frozenset())


def test_defaults_include_restaurant_tax_and_register_rules(settings: SettingsService) -> None:
    values = settings.get_all()
    assert set(values) == set(DEFAULTS)
    assert values["currency_code"] == "PKR"
    assert values["currency_symbol"] == "Rs."
    assert values["tax_enabled"] == "0"
    assert values["receipt_width"] == "80"
    assert values["auto_close_enabled"] == "0"
    assert settings.get("closing_time") == "23:59"


def test_update_requires_settings_permission(settings: SettingsService) -> None:
    with pytest.raises(PermissionDenied):
        settings.update(restricted_actor(), {"restaurant_name": "Hacked"})
    assert settings.get("restaurant_name") == "ForgePOS Restaurant"


def test_update_persists_values_and_writes_audit_row(
    settings: SettingsService, admin, audit_actions
) -> None:
    updated = settings.update(
        admin,
        {
            "restaurant_name": "  Karachi Bites  ",
            "restaurant_address": "Main Boulevard",
            "restaurant_phone": "0300-1234567",
            "tax_enabled": "on",
            "tax_percent": "5.00",
            "receipt_width": "58mm",
            "closing_time": "23:30",
            "auto_close_grace_minutes": "20",
        },
    )
    assert updated["restaurant_name"] == "Karachi Bites"
    assert updated["tax_enabled"] == "1"
    assert updated["tax_percent"] == "5"
    assert updated["receipt_width"] == "58"
    assert updated["auto_close_grace_minutes"] == "20"
    assert audit_actions() == ["admin.created", "settings.updated"]

    persisted = settings.get_all()
    assert persisted == updated


def test_update_normalises_boolean_flags(settings: SettingsService, admin) -> None:
    # Turning tax on without a rate must be rejected.
    with pytest.raises(ForgeError, match="greater than 0"):
        settings.update(admin, {"tax_enabled": "yes"})
    assert settings.update(admin, {"tax_enabled": "on", "tax_percent": 8})["tax_enabled"] == "1"
    assert settings.update(admin, {"tax_enabled": "off"})["tax_enabled"] == "0"
    assert settings.update(admin, {"auto_close_enabled": "TRUE"})["auto_close_enabled"] == "1"


def test_update_rejects_unknown_keys(settings: SettingsService, admin) -> None:
    with pytest.raises(ForgeError, match="Unknown setting"):
        settings.update(admin, {"printer_name": "Kitchen"})


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"restaurant_name": "   "}, "Restaurant name is required"),
        ({"currency_symbol": ""}, "Currency symbol is required"),
        ({"tax_percent": "abc"}, "Tax percent must be a number"),
        ({"tax_percent": "101"}, "Tax percent must be a number"),
        ({"tax_percent": "-1", "tax_enabled": "0"}, "Tax percent must be a number"),
        ({"tax_enabled": "1", "tax_percent": "0"}, "greater than 0"),
        ({"receipt_width": "70"}, "58 mm or 80 mm"),
        ({"closing_time": "24:00"}, "24-hour HH:MM"),
        ({"closing_time": "9pm"}, "24-hour HH:MM"),
        ({"auto_close_grace_minutes": "-1"}, "whole number"),
        ({"auto_close_grace_minutes": "241"}, "whole number"),
        ({"auto_close_grace_minutes": "ten"}, "whole number"),
        ({"tax_enabled": "maybe"}, "on or off"),
    ],
)
def test_update_validation(settings: SettingsService, admin, values, message) -> None:
    before = settings.get_all()
    with pytest.raises(ForgeError, match=message):
        settings.update(admin, values)
    assert settings.get_all() == before


def test_failed_update_does_not_write_audit_event(
    settings: SettingsService, admin, audit_actions
) -> None:
    with pytest.raises(ForgeError):
        settings.update(admin, {"restaurant_name": "Valid Name", "receipt_width": "99"})
    assert settings.get("restaurant_name") == "ForgePOS Restaurant"
    assert audit_actions() == ["admin.created"]
