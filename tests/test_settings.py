"""Tests for restaurant settings validation and persistence."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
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
        ({"print_transport": "usb"}, "Printing method"),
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


def test_printing_backup_and_activation_defaults(settings: SettingsService) -> None:
    values = settings.get_all()
    assert values["print_mode"] == "both"
    assert values["print_transport"] == "auto"
    assert values["receipt_printer"] == ""
    assert values["kitchen_printer"] == ""
    assert values["kitchen_show_prices"] == "0"
    assert values["backup_enabled"] == "0"
    assert values["backup_times"] == ""
    assert values["backup_retention"] == "30"
    assert values["license_email"] == ""
    assert values["smtp_host"] == "smtp.gmail.com"
    assert values["smtp_port"] == "587"
    assert values["smtp_password"] == ""


def test_printing_settings_validate_and_normalise(settings: SettingsService, admin) -> None:
    updated = settings.update(
        admin,
        {
            "print_mode": "BOTH",
            "print_transport": "GDI",
            "receipt_printer": " EPSON TM-T20 ",
            "kitchen_printer": "Kitchen Thermal",
            "kitchen_show_prices": "yes",
        },
    )
    assert updated["print_mode"] == "both"
    assert updated["print_transport"] == "gdi"
    assert updated["receipt_printer"] == "EPSON TM-T20"
    assert updated["kitchen_printer"] == "Kitchen Thermal"
    assert updated["kitchen_show_prices"] == "1"
    assert settings.update(admin, {"kitchen_show_prices": "off"})["kitchen_show_prices"] == "0"
    for transport in ("auto", "RAW", "Gdi"):
        saved = settings.update(admin, {"print_transport": transport})
        assert saved["print_transport"] == transport.lower()
    with pytest.raises(ForgeError, match="customer, kitchen or both"):
        settings.update(admin, {"print_mode": "email"})


def test_backup_schedule_settings_validate(settings: SettingsService, admin) -> None:
    with pytest.raises(ForgeError, match="Add at least one backup time"):
        settings.update(admin, {"backup_enabled": "1"})
    with pytest.raises(ForgeError, match="HH:MM"):
        settings.update(admin, {"backup_times": "25:00"})
    with pytest.raises(ForgeError, match="HH:MM"):
        settings.update(admin, {"backup_times": "9am"})

    updated = settings.update(
        admin,
        {"backup_enabled": "on", "backup_times": "22:30, 14:00 22:30", "backup_retention": "14"},
    )
    assert updated["backup_enabled"] == "1"
    assert updated["backup_times"] == "14:00, 22:30"
    assert updated["backup_retention"] == "14"

    for bad in ("0", "366", "ten"):
        with pytest.raises(ForgeError, match="between 1 and 365"):
            settings.update(admin, {"backup_retention": bad})


def test_activation_email_settings_store_password_obfuscated(
    settings: SettingsService, admin, db: Database
) -> None:
    with pytest.raises(ForgeError, match="valid email"):
        settings.update(admin, {"license_email": "not-an-email"})
    with pytest.raises(ForgeError, match="SMTP port"):
        settings.update(admin, {"smtp_port": "70000"})
    with pytest.raises(ForgeError, match="SMTP server"):
        settings.update(admin, {"smtp_host": "  "})
    with pytest.raises(ForgeError, match="Gmail address"):
        settings.update(admin, {"smtp_username": "owner"})

    updated = settings.update(
        admin,
        {
            "license_email": "owner@gmail.com",
            "smtp_username": "owner@gmail.com",
            "smtp_password": "abcd efgh ijkl mnop",
            "smtp_port": "587",
        },
    )
    assert updated["license_email"] == "owner@gmail.com"
    assert updated["smtp_password"] == ""  # never echoed back by get_all

    with closing(db.connect()) as conn:
        stored = conn.execute("SELECT value FROM settings WHERE key = 'smtp_password'").fetchone()[0]
    assert stored.startswith("enc:v1:")
    assert "abcd efgh" not in stored

    config = settings.smtp_config()
    assert config["password"] == "abcd efgh ijkl mnop"
    assert config["owner_email"] == "owner@gmail.com"
    assert config["port"] == 587

    # A blank password field keeps the existing secret.
    settings.update(admin, {"restaurant_name": "Still Here", "smtp_password": ""})
    assert settings.get("smtp_password") == "abcd efgh ijkl mnop"
    assert settings.get("restaurant_name") == "Still Here"


def test_logo_upload_copies_valid_image_into_data_folder(
    settings: SettingsService, admin, tmp_path: Path, monkeypatch
) -> None:
    from PIL import Image

    monkeypatch.setenv("FORGEPOS_DATA_DIR", str(tmp_path / "data"))
    source = tmp_path / "my logo.jpg"
    Image.new("RGB", (60, 30), (200, 30, 30)).save(source)

    updated = settings.update(admin, {"restaurant_logo": str(source)})
    stored = Path(updated["restaurant_logo"])
    assert stored.is_file()
    assert stored.parent == tmp_path / "data" / "branding"
    assert stored != source
    assert settings.get("restaurant_logo") == str(stored)

    # Saving the stored path again keeps the same copy.
    again = settings.update(admin, {"restaurant_logo": str(stored)})
    assert Path(again["restaurant_logo"]) == stored

    # Clearing the logo removes the copied file.
    cleared = settings.update(admin, {"restaurant_logo": ""})
    assert cleared["restaurant_logo"] == ""
    assert not stored.exists()


def test_logo_upload_rejects_missing_and_invalid_images(
    settings: SettingsService, admin, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("FORGEPOS_DATA_DIR", str(tmp_path / "data"))
    with pytest.raises(ForgeError, match="was not found"):
        settings.update(admin, {"restaurant_logo": str(tmp_path / "missing.png")})

    bad = tmp_path / "not-an-image.png"
    bad.write_text("this is not a picture", encoding="utf-8")
    with pytest.raises(ForgeError, match="not a valid image"):
        settings.update(admin, {"restaurant_logo": str(bad)})

    wrong_extension = tmp_path / "logo.txt"
    wrong_extension.write_text("text", encoding="utf-8")
    with pytest.raises(ForgeError, match="PNG, JPG"):
        settings.update(admin, {"restaurant_logo": str(wrong_extension)})
    assert settings.get("restaurant_logo") == ""
