"""Tests for backups, scheduled backups, restore and software reset."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from forgepos.config import paths
from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.modules.auth import AuthService
from forgepos.modules.backup import BackupService
from forgepos.modules.settings import SettingsService

RESTRICTED = SimpleNamespace(id=950, username="cashier", role="cashier", permissions=frozenset())


@pytest.fixture()
def settings(db: Database, audit: AuditRepository) -> SettingsService:
    return SettingsService(db, audit)


@pytest.fixture()
def backup(db: Database, audit: AuditRepository, settings: SettingsService) -> BackupService:
    return BackupService(db, audit, settings)


@pytest.fixture()
def backup_folder(tmp_path: Path, settings: SettingsService, admin) -> Path:
    folder = tmp_path / "backups"
    settings.update(admin, {"backup_location": str(folder)})
    return folder


def set_setting(db: Database, key: str, value: str) -> None:
    with closing(db.connect()) as conn:
        with conn:
            conn.execute("UPDATE settings SET value = ? WHERE key = ?", (value, key))


# ------------------------------------------------------------------ manual backup
def test_backup_now_writes_verified_copy_and_records_history(
    backup: BackupService, backup_folder: Path, admin, db: Database, audit_actions
) -> None:
    record = backup.backup_now(admin)

    assert record.status == "ok"
    assert record.trigger == "manual"
    path = Path(record.file_path)
    assert path.is_file()
    assert path.parent == backup_folder
    assert path.name.startswith("forgepos-") and path.name.endswith(".db")
    assert record.size_bytes > 0
    assert audit_actions()[-1] == "backup.created"

    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT COUNT(*) FROM users WHERE username = 'admin'").fetchone()[0] == 1
        assert conn.execute("SELECT value FROM settings WHERE key = 'backup_location'").fetchone()[0] == str(backup_folder)

    history = backup.list_history()
    assert history[0].file_name == path.name
    assert history[0].status == "ok"
    files = backup.list_backup_files()
    assert [item.name for item in files] == [path.name]
    assert files[0].size_bytes == record.size_bytes


def test_manual_backup_requires_settings_permission(backup: BackupService) -> None:
    with pytest.raises(PermissionDenied):
        backup.backup_now(RESTRICTED)
    assert backup.list_history() == []


def test_default_backup_folder_is_under_data_dir(
    backup: BackupService, db: Database, monkeypatch, tmp_path: Path, admin
) -> None:
    monkeypatch.setenv("FORGEPOS_DATA_DIR", str(tmp_path / "data"))
    record = backup.backup_now(admin)
    assert Path(record.file_path).parent == tmp_path / "data" / "backups"
    assert Path(record.file_path).is_file()


def test_retention_keeps_newest_configured_number_of_backups(
    backup: BackupService, backup_folder: Path, settings: SettingsService, admin
) -> None:
    settings.update(admin, {"backup_retention": "2"})
    stamps = [datetime(2026, 12, 20, 10, 0, 0), datetime(2026, 12, 20, 10, 1, 0), datetime(2026, 12, 20, 10, 2, 0)]
    records = [backup.create_backup("manual", actor=admin, now=stamp) for stamp in stamps]

    remaining = sorted(item.name for item in backup.list_backup_files())
    assert remaining == sorted([records[1].file_name, records[2].file_name])
    assert not Path(records[0].file_path).exists()


def test_backup_failure_is_recorded_and_keeps_previous_backups(
    backup: BackupService, backup_folder: Path, settings: SettingsService, admin, audit_actions
) -> None:
    good = backup.backup_now(admin)
    # Point the backup folder at a regular file so creating the directory fails.
    blocker = backup_folder.parent / "not-a-folder"
    blocker.write_text("x", encoding="utf-8")
    settings.update(admin, {"backup_location": str(blocker)})

    with pytest.raises(ForgeError, match="Backup failed"):
        backup.backup_now(admin)

    assert Path(good.file_path).is_file()  # previous backup is untouched
    history = backup.list_history()
    assert history[0].status == "failed"
    assert history[0].message
    assert audit_actions()[-1] == "backup.failed"


# ---------------------------------------------------------------- scheduled backups
def test_scheduled_backup_runs_when_due_and_only_once_per_slot(
    backup: BackupService, backup_folder: Path, db: Database, settings: SettingsService, admin
) -> None:
    settings.update(admin, {"backup_enabled": "1", "backup_times": "14:00, 22:30"})

    assert backup.check_due(datetime(2026, 12, 21, 9, 0, 0)) == []
    first = backup.check_due(datetime(2026, 12, 21, 14, 0, 5))
    assert len(first) == 1
    assert first[0].trigger == "scheduled"
    assert Path(first[0].file_path).is_file()
    assert first[0].created_at == "2026-12-21 14:00:05"

    # Same slot again: nothing new.
    assert backup.check_due(datetime(2026, 12, 21, 15, 0, 0)) == []
    # Next configured time runs.
    second = backup.check_due(datetime(2026, 12, 21, 22, 30, 0))
    assert len(second) == 1
    assert second[0].file_name != first[0].file_name
    # Next day before the first time: not due yet.
    assert backup.check_due(datetime(2026, 12, 22, 13, 59, 59)) == []
    third = backup.check_due(datetime(2026, 12, 22, 16, 0, 0))
    assert len(third) == 1


def test_missed_scheduled_backups_after_app_was_closed_run_once_on_next_check(
    backup: BackupService, backup_folder: Path, settings: SettingsService, admin
) -> None:
    settings.update(admin, {"backup_enabled": "1", "backup_times": "09:00, 14:00, 21:00"})
    created = backup.check_due(datetime(2026, 12, 21, 23, 30, 0))
    assert len(created) == 1
    assert created[0].trigger == "scheduled"
    assert len([f for f in backup.list_backup_files() if not f.is_pre_safety]) == 1


def test_scheduled_backup_does_nothing_when_disabled(
    backup: BackupService, backup_folder: Path, admin
) -> None:
    assert backup.check_due(datetime(2026, 12, 21, 23, 59, 0)) == []
    assert backup.list_backup_files() == []


def test_scheduled_backup_failure_is_recorded_without_raising(
    backup: BackupService, backup_folder: Path, settings: SettingsService, admin
) -> None:
    blocker = backup_folder.parent / "blocker-file"
    blocker.write_text("x", encoding="utf-8")
    settings.update(
        admin,
        {"backup_enabled": "1", "backup_times": "09:00", "backup_location": str(blocker)},
    )
    assert backup.check_due(datetime(2026, 12, 21, 9, 5, 0)) == []
    history = backup.list_history()
    assert history[0].status == "failed"
    assert history[0].trigger == "scheduled"


# ------------------------------------------------------------------------ restore
def test_restore_replaces_live_data_after_pre_restore_backup(
    backup: BackupService, backup_folder: Path, settings: SettingsService, admin, db: Database, audit_actions
) -> None:
    settings.update(admin, {"restaurant_name": "Before Backup"})
    snapshot = backup.backup_now(admin)
    settings.update(admin, {"restaurant_name": "After Backup"})

    result = backup.restore_backup(admin, snapshot.file_path)

    assert settings.get("restaurant_name") == "Before Backup"
    pre = Path(result["pre_restore_backup"])
    assert pre.is_file()
    assert pre.name.endswith("-pre-restore.db")
    with closing(sqlite3.connect(pre)) as conn:
        assert conn.execute("SELECT value FROM settings WHERE key = 'restaurant_name'").fetchone()[0] == "After Backup"
    assert audit_actions()[-1] == "backup.restored"
    files = [f.name for f in backup.list_backup_files()]
    assert any("-pre-restore" in name for name in files)


def test_restore_rejects_bad_files_and_requires_permission(
    backup: BackupService, backup_folder: Path, tmp_path: Path, admin
) -> None:
    not_sqlite = tmp_path / "notes.db"
    not_sqlite.write_text("this is not a database", encoding="utf-8")
    foreign = tmp_path / "foreign.db"
    with closing(sqlite3.connect(foreign)) as conn:
        conn.execute("CREATE TABLE something (id INTEGER PRIMARY KEY)")
    missing = tmp_path / "missing.db"

    for bad in (missing, not_sqlite, foreign):
        with pytest.raises(ForgeError):
            backup.restore_backup(admin, bad)
    assert backup.list_history() == []  # nothing was written for rejected files

    snapshot = backup.backup_now(admin)
    with pytest.raises(PermissionDenied):
        backup.restore_backup(RESTRICTED, snapshot.file_path)


# --------------------------------------------------------- upload & restore
def test_upload_external_backup_saves_managed_copy(backup: BackupService, backup_folder: Path, settings: SettingsService, admin, tmp_path: Path, audit_actions) -> None:
    settings.update(admin, {"restaurant_name": "Before Upload"})
    snapshot = backup.backup_now(admin)
    external_dir = tmp_path / "usb-drive"
    external_dir.mkdir()
    external = external_dir / "from-usb.db"
    external.write_bytes(Path(snapshot.file_path).read_bytes())
    original_bytes = external.read_bytes()
    settings.update(admin, {"restaurant_name": "After Snapshot"})

    stored = backup.upload_backup(
        admin, external, now=datetime(2026, 12, 21, 12, 0, 0)
    )

    assert stored.parent == backup_folder
    assert stored.name == "forgepos-20261221-120000-uploaded.db"
    assert stored.is_file()
    assert external.is_file() and external.read_bytes() == original_bytes
    # Uploading only stores a managed copy; the live settings stay untouched.
    assert settings.get("restaurant_name") == "After Snapshot"
    files = [f.name for f in backup.list_backup_files()]
    assert stored.name in files
    assert audit_actions()[-1] == "backup.uploaded"
    with closing(sqlite3.connect(stored)) as conn:
        assert conn.execute("SELECT value FROM settings WHERE key = 'restaurant_name'").fetchone()[0] == "Before Upload"

    # Collision with the same timestamp gets a numeric suffix that is still listed.
    second = backup.upload_backup(admin, external, now=datetime(2026, 12, 21, 12, 0, 0))
    assert second.name == "forgepos-20261221-120000-uploaded-2.db"
    assert second.name in [f.name for f in backup.list_backup_files()]

    # Choosing a file already managed by ForgePOS does not duplicate it.
    same = backup.upload_backup(admin, stored, now=datetime(2026, 12, 21, 12, 30, 0))
    assert same == stored
    assert audit_actions().count("backup.uploaded") == 2


def test_restore_uploaded_backup_validates_copies_and_restores(backup: BackupService, backup_folder: Path, settings: SettingsService, admin, tmp_path: Path, audit_actions) -> None:
    settings.update(admin, {"restaurant_name": "Before Restore"})
    snapshot = backup.backup_now(admin)
    external = tmp_path / "restore-me.db"
    external.write_bytes(Path(snapshot.file_path).read_bytes())
    settings.update(admin, {"restaurant_name": "After Restore Point"})

    result = backup.restore_uploaded_backup(
        admin, external, now=datetime(2026, 12, 21, 13, 0, 0)
    )

    assert settings.get("restaurant_name") == "Before Restore"
    uploaded = Path(result["uploaded_copy"])
    assert uploaded.parent == backup_folder
    assert uploaded.name == "forgepos-20261221-130000-uploaded.db"
    assert uploaded.is_file()
    assert result["restored_from"] == str(uploaded)
    assert result["original_file"] == str(external)
    assert external.is_file()
    pre = Path(result["pre_restore_backup"])
    assert pre.is_file() and pre.name.endswith("-pre-restore.db")
    with closing(sqlite3.connect(pre)) as conn:
        assert conn.execute("SELECT value FROM settings WHERE key = 'restaurant_name'").fetchone()[0] == "After Restore Point"
        upload_events = conn.execute("SELECT COUNT(*) FROM audit_logs WHERE action = 'backup.uploaded'").fetchone()[0]
        assert upload_events == 1
    assert any(f.name == uploaded.name for f in backup.list_backup_files())
    assert audit_actions()[-1] == "backup.restored"


def test_upload_and_restore_reject_bad_files_and_require_permission(backup: BackupService, backup_folder: Path, admin, tmp_path: Path) -> None:
    not_sqlite = tmp_path / "notes.db"
    not_sqlite.write_text("not a database", encoding="utf-8")
    foreign = tmp_path / "foreign.db"
    with closing(sqlite3.connect(foreign)) as conn:
        conn.execute("CREATE TABLE something (id INTEGER PRIMARY KEY)")
    missing = tmp_path / "missing.db"

    for bad in (missing, not_sqlite, foreign):
        with pytest.raises(ForgeError):
            backup.validate_backup_file(admin, bad)
        with pytest.raises(ForgeError):
            backup.upload_backup(admin, bad)
        with pytest.raises(ForgeError):
            backup.restore_uploaded_backup(admin, bad)
    assert list(backup_folder.glob("*.db")) == [] if backup_folder.exists() else True

    snapshot = backup.backup_now(admin)
    with pytest.raises(PermissionDenied):
        backup.validate_backup_file(RESTRICTED, snapshot.file_path)
    with pytest.raises(PermissionDenied):
        backup.upload_backup(RESTRICTED, snapshot.file_path)
    with pytest.raises(PermissionDenied):
        backup.restore_uploaded_backup(RESTRICTED, snapshot.file_path)


# -------------------------------------------------------------------------- reset
def test_reset_requires_permission_password_and_confirmation(
    backup: BackupService, backup_folder: Path, admin, auth: AuthService
) -> None:
    snapshot = backup.backup_now(admin)
    with pytest.raises(PermissionDenied):
        backup.reset_software(RESTRICTED, password="Admin@123", confirmation="RESET")
    with pytest.raises(ForgeError, match="Type RESET"):
        backup.reset_software(admin, password="Admin@123", confirmation="reset now")
    with pytest.raises(ForgeError, match="password is incorrect"):
        backup.reset_software(admin, password="Wrong@123", confirmation="RESET")
    assert auth.needs_setup() is False
    assert Path(snapshot.file_path).is_file()


def test_reset_wipes_database_activation_and_recreates_fresh_install(
    backup: BackupService, backup_folder: Path, settings: SettingsService, admin, auth: AuthService,
    db: Database, monkeypatch, tmp_path: Path, audit_actions
) -> None:
    data_dir = tmp_path / "fresh_data"
    install_dir = tmp_path / "fresh_install"
    data_dir.mkdir()
    install_dir.mkdir()
    monkeypatch.setenv("FORGEPOS_DATA_DIR", str(data_dir))
    monkeypatch.setenv("FORGEPOS_INSTALL_DIR", str(install_dir))
    for path in (
        paths.activation_record_path(),
        paths.otp_record_path(),
        paths.install_marker_path(),
        paths.activation_config_path(),
    ):
        path.write_text("{}", encoding="utf-8")
    settings.update(admin, {"restaurant_name": "To Be Reset"})

    result = backup.reset_software(
        admin, password="Admin@123", confirmation="RESET", now=datetime(2026, 12, 21, 12, 0, 0)
    )

    safety = Path(result["pre_reset_backup"])
    assert safety.is_file() and safety.name.endswith("-pre-reset.db")
    with closing(sqlite3.connect(safety)) as conn:
        assert conn.execute("SELECT value FROM settings WHERE key = 'restaurant_name'").fetchone()[0] == "To Be Reset"
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1

    assert auth.needs_setup() is True
    assert settings.get("restaurant_name") == "ForgePOS Restaurant"
    assert settings.get("backup_location") == ""
    for path in (
        paths.activation_record_path(),
        paths.otp_record_path(),
        paths.install_marker_path(),
        paths.activation_config_path(),
    ):
        assert not path.exists()
    assert audit_actions() == ["software.reset"]
