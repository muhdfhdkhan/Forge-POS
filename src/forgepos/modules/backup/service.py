"""Backups, restore and software reset.

Rules:
- Backups use the SQLite online backup API, so they are consistent even while
  the database is in WAL mode and in use.
- Every backup is integrity-checked before it replaces the final file name.
- Scheduled backups run at one or more configured ``HH:MM`` times per day. If
  ForgePOS was closed at a scheduled time, the missed slot runs once on the
  next check (launch or watchdog tick).
- The newest ``backup_retention`` backup files created by ForgePOS are kept.
- Restore is admin-only: a pre-restore safety backup is written first, the
  backup is validated, then copied over the live database using the SQLite
  backup API and migrations are re-applied.
- Software reset is admin-only, requires the administrator's password and the
  typed confirmation ``RESET``. It saves a pre-reset backup, wipes the database
  and this PC's activation state, and re-creates a fresh database.
"""

from __future__ import annotations

import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from forgepos.config import paths
from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError
from forgepos.core.security import verify_password
from forgepos.modules.auth.permissions import require_permission
from forgepos.modules.settings.service import SettingsService

BACKUP_PREFIX = "forgepos"
_FILE_PATTERN = re.compile(
    r"^forgepos-\d{8}-\d{6}(?:-pre-restore|-pre-reset|-uploaded)?(?:-\d+)?\.db$"
)
_TRIGGERS = ("manual", "scheduled", "pre_restore", "pre_reset")
_SUFFIXES = {
    "manual": "",
    "scheduled": "",
    "pre_restore": "-pre-restore",
    "pre_reset": "-pre-reset",
}


@dataclass(frozen=True)
class BackupRecord:
    id: int | None
    file_name: str
    file_path: str
    size_bytes: int
    trigger: str
    status: str
    message: str
    created_at: str

    @property
    def exists(self) -> bool:
        return bool(self.file_path) and Path(self.file_path).is_file()


@dataclass(frozen=True)
class BackupFile:
    name: str
    path: str
    size_bytes: int
    modified_at: str
    is_pre_safety: bool


def _actor_fields(actor: object) -> tuple[int | None, str | None]:
    return getattr(actor, "id", None), getattr(actor, "username", None)


def _stamp(now: datetime) -> str:
    return now.strftime("%Y%m%d-%H%M%S")


def format_size(size_bytes: int) -> str:
    """Human-readable file size for the backups list."""
    size = float(size_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _sqlite_integrity_ok(path: Path) -> bool:
    try:
        with closing(sqlite3.connect(str(path))) as conn:
            row = conn.execute("PRAGMA integrity_check").fetchone()
    except sqlite3.Error:
        return False
    return row is not None and str(row[0]).strip().lower() == "ok"


def _validate_forgepos_backup(path: Path) -> None:
    """Raise ForgeError unless ``path`` is an intact ForgePOS SQLite backup."""
    if not path.is_file():
        raise ForgeError("Backup file not found.")
    try:
        with closing(sqlite3.connect(str(path))) as conn:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()
            tables = {
                str(row[0])
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
    except sqlite3.Error as exc:
        raise ForgeError("That file is not a valid ForgePOS backup.") from exc
    if integrity is None or str(integrity[0]).strip().lower() != "ok":
        raise ForgeError("That backup file failed its integrity check.")
    if not {"users", "schema_migrations", "settings"} <= tables:
        raise ForgeError("That file is not a ForgePOS backup.")


class BackupService:
    def __init__(
        self,
        db: Database,
        audit: AuditRepository | None = None,
        settings: SettingsService | None = None,
    ) -> None:
        self._db = db
        self._audit = audit or AuditRepository(db)
        self._settings = settings or SettingsService(db, self._audit)

    # ------------------------------------------------------------------ paths
    def target_dir(self) -> Path:
        """Folder where backups are written (configured folder or data/backups)."""
        configured = (self._settings.get_all().get("backup_location") or "").strip()
        if configured:
            return Path(configured).expanduser()
        return paths.backups_dir()

    def list_backup_files(self) -> list[BackupFile]:
        """List ForgePOS backup files currently present in the target folder."""
        folder = self.target_dir()
        if not folder.is_dir():
            return []
        files: list[BackupFile] = []
        try:
            entries = list(folder.iterdir())
        except OSError:
            return []
        for entry in entries:
            if not entry.is_file() or not _FILE_PATTERN.fullmatch(entry.name):
                continue
            try:
                stat = entry.stat()
            except OSError:
                continue
            files.append(
                BackupFile(
                    name=entry.name,
                    path=str(entry),
                    size_bytes=int(stat.st_size),
                    modified_at=datetime.fromtimestamp(stat.st_mtime).strftime(
                        "%Y-%m-%d %H:%M:%S"
                    ),
                    is_pre_safety=("-pre-restore" in entry.name or "-pre-reset" in entry.name),
                )
            )
        files.sort(key=lambda item: item.name, reverse=True)
        return files

    def list_history(self, limit: int = 100) -> list[BackupRecord]:
        limit = max(1, min(int(limit), 500))
        with closing(self._db.connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM backup_runs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            BackupRecord(
                id=int(row["id"]),
                file_name=str(row["file_name"]),
                file_path=str(row["file_path"]),
                size_bytes=int(row["size_bytes"]),
                trigger=str(row["trigger"]),
                status=str(row["status"]),
                message=str(row["message"]),
                created_at=str(row["created_at"]),
            )
            for row in rows
        ]

    # ---------------------------------------------------------------- logging
    def _log_run(
        self,
        *,
        file_name: str,
        file_path: str,
        size_bytes: int,
        trigger: str,
        status: str,
        message: str,
        actor: object | None,
        created_at: str,
    ) -> BackupRecord:
        actor_id, actor_name = _actor_fields(actor) if actor is not None else (None, "system")
        with closing(self._db.connect()) as conn:
            with conn:
                cursor = conn.execute(
                    """
                    INSERT INTO backup_runs
                        (file_name, file_path, size_bytes, trigger, status, message,
                         created_by, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        file_name,
                        file_path,
                        size_bytes,
                        trigger,
                        status,
                        message,
                        actor_id,
                        created_at,
                    ),
                )
                run_id = int(cursor.lastrowid)
                self._audit.log(
                    "backup.created" if status == "ok" else "backup.failed",
                    user_id=actor_id,
                    username=actor_name,
                    entity_type="backup",
                    entity_id=run_id,
                    detail=f"file={file_name}, trigger={trigger}"
                    + ("" if status == "ok" else f", error={message}"),
                    conn=conn,
                )
        return BackupRecord(
            id=run_id,
            file_name=file_name,
            file_path=file_path,
            size_bytes=size_bytes,
            trigger=trigger,
            status=status,
            message=message,
            created_at=created_at,
        )

    # ---------------------------------------------------------------- backups
    def create_backup(
        self,
        trigger: str = "manual",
        *,
        actor: object | None = None,
        now: datetime | None = None,
    ) -> BackupRecord:
        """Write, verify and record a backup. Raises ForgeError on failure."""
        if trigger not in _TRIGGERS:
            raise ForgeError("Unknown backup type.")
        now = now or datetime.now()
        created_at = now.strftime("%Y-%m-%d %H:%M:%S")
        folder = self.target_dir()
        name = self._next_file_name(folder, now, _SUFFIXES[trigger])
        final_path = folder / name
        temp_path = folder / f"{name}.part"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(str(self._db.db_path), timeout=10.0)) as source:
                with closing(sqlite3.connect(str(temp_path))) as destination:
                    source.backup(destination)
            if not _sqlite_integrity_ok(temp_path):
                raise ForgeError("The backup copy failed its integrity check.")
            os.replace(temp_path, final_path)
            size_bytes = final_path.stat().st_size
        except (OSError, sqlite3.Error, ForgeError) as exc:
            for leftover in (temp_path,):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass
            message = str(exc) or "The backup could not be written."
            self._log_run(
                file_name=name,
                file_path=str(final_path),
                size_bytes=0,
                trigger=trigger,
                status="failed",
                message=message,
                actor=actor,
                created_at=created_at,
            )
            raise ForgeError(f"Backup failed: {message}") from exc

        record = self._log_run(
            file_name=name,
            file_path=str(final_path),
            size_bytes=size_bytes,
            trigger=trigger,
            status="ok",
            message="",
            actor=actor,
            created_at=created_at,
        )
        self._prune(folder, keep_name=name)
        return record

    def backup_now(self, actor: object) -> BackupRecord:
        """Manual 'Backup Now'. Requires ``settings.manage``."""
        require_permission(actor, "settings.manage")
        return self.create_backup("manual", actor=actor)

    @staticmethod
    def _next_file_name(folder: Path, now: datetime, suffix: str) -> str:
        base = f"{BACKUP_PREFIX}-{_stamp(now)}{suffix}"
        candidate = f"{base}.db"
        counter = 2
        while (folder / candidate).exists():
            candidate = f"{base}-{counter}.db"
            counter += 1
        return candidate

    def _prune(self, folder: Path, *, keep_name: str) -> list[str]:
        """Delete older ForgePOS backup files beyond the configured retention."""
        try:
            retention = int(self._settings.get_all().get("backup_retention", "30"))
        except ValueError:
            retention = 30
        retention = max(1, min(retention, 365))
        try:
            names = sorted(
                (
                    entry.name
                    for entry in folder.iterdir()
                    if entry.is_file() and _FILE_PATTERN.fullmatch(entry.name)
                ),
                reverse=True,
            )
        except OSError:
            return []
        kept: list[str] = []
        if keep_name in names:
            kept.append(keep_name)
        for name in names:
            if name == keep_name:
                continue
            if len(kept) < retention:
                kept.append(name)
        removed: list[str] = []
        for name in names:
            if name in kept:
                continue
            try:
                (folder / name).unlink()
                removed.append(name)
            except OSError:
                continue
        return removed

    # -------------------------------------------------------------- scheduling
    def check_due(self, now: datetime | None = None) -> list[BackupRecord]:
        """Run one scheduled backup if a configured time passed without one.

        Called by the watchdog and on launch, so a slot missed while ForgePOS
        was closed runs as soon as the application is next open. Returns the
        backups created (normally zero or one).
        """
        now = now or datetime.now()
        settings = self._settings.get_all()
        if settings.get("backup_enabled") != "1":
            return []
        times: list[str] = []
        for part in (settings.get("backup_times") or "").split(","):
            text = part.strip()
            try:
                hour_text, minute_text = text.split(":")
                hour, minute = int(hour_text), int(minute_text)
            except ValueError:
                continue
            if 0 <= hour <= 23 and 0 <= minute <= 59 and text not in times:
                times.append(text)
        if not times:
            return []

        missing_slots: list[str] = []
        for text in sorted(times):
            hour_text, minute_text = text.split(":")
            slot = now.replace(hour=int(hour_text), minute=int(minute_text), second=0, microsecond=0)
            if now < slot:
                continue
            slot_text = slot.strftime("%Y-%m-%d %H:%M:%S")
            with closing(self._db.connect()) as conn:
                exists = conn.execute(
                    """
                    SELECT 1 FROM backup_runs
                    WHERE trigger = 'scheduled' AND status = 'ok' AND created_at >= ?
                    LIMIT 1
                    """,
                    (slot_text,),
                ).fetchone()
            if exists is None:
                missing_slots.append(text)
        if not missing_slots:
            return []
        try:
            return [self.create_backup("scheduled", now=now)]
        except ForgeError:
            return []  # the failed attempt is recorded in backup_runs

    # ----------------------------------------------------------- upload/restore
    def validate_backup_file(
        self, actor: object, backup_path: str | os.PathLike[str]
    ) -> Path:
        """Check that a chosen file is an intact ForgePOS backup before restoring."""
        require_permission(actor, "settings.manage")
        source_path = Path(backup_path).expanduser()
        _validate_forgepos_backup(source_path)
        return source_path

    def upload_backup(
        self,
        actor: object,
        backup_path: str | os.PathLike[str],
        *,
        now: datetime | None = None,
    ) -> Path:
        """Copy an external ForgePOS backup into the managed backup folder.

        The file is validated first, copied through the SQLite backup API while
        keeping the original untouched, integrity-checked and named with the
        ``-uploaded`` suffix so it appears in the Backups list.
        """
        require_permission(actor, "settings.manage")
        source_path = self.validate_backup_file(actor, backup_path)
        folder = self.target_dir()
        resolved_folder = folder.resolve() if folder.exists() else folder
        if source_path.parent.resolve() == resolved_folder and _FILE_PATTERN.fullmatch(
            source_path.name
        ):
            return source_path

        now = now or datetime.now()
        folder.mkdir(parents=True, exist_ok=True)
        final_path = folder / self._next_file_name(folder, now, "-uploaded")
        temp_path = folder / f"{final_path.name}.part"
        try:
            with closing(sqlite3.connect(str(source_path), timeout=10.0)) as source:
                with closing(sqlite3.connect(str(temp_path))) as destination:
                    source.backup(destination)
            if not _sqlite_integrity_ok(temp_path):
                raise ForgeError("The uploaded backup copy failed its integrity check.")
            os.replace(temp_path, final_path)
        except (OSError, sqlite3.Error, ForgeError) as exc:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            message = str(exc) or "The backup file could not be copied."
            raise ForgeError(f"Backup upload failed: {message}") from exc

        actor_id, actor_name = _actor_fields(actor)
        self._audit.log(
            "backup.uploaded",
            user_id=actor_id,
            username=actor_name,
            entity_type="backup",
            detail=f"file={source_path.name}, stored_as={final_path.name}",
        )
        return final_path

    def restore_uploaded_backup(
        self,
        actor: object,
        backup_path: str | os.PathLike[str],
        *,
        now: datetime | None = None,
    ) -> dict[str, str]:
        """Upload an external backup file into the backup folder and restore it."""
        require_permission(actor, "settings.manage")
        source_path = self.validate_backup_file(actor, backup_path)
        uploaded_path = self.upload_backup(actor, source_path, now=now)
        result = self.restore_backup(actor, uploaded_path, now=now)
        result["original_file"] = str(source_path)
        result["uploaded_copy"] = str(uploaded_path)
        return result

    # ----------------------------------------------------------------- restore
    def restore_backup(
        self, actor: object, backup_path: str | os.PathLike[str], *, now: datetime | None = None
    ) -> dict[str, str]:
        """Restore ``backup_path`` over the live database. Admin only.

        A pre-restore backup is written first. The caller must rebuild its
        services and require the user to sign in again afterwards.
        """
        require_permission(actor, "settings.manage")
        source_path = Path(backup_path).expanduser()
        _validate_forgepos_backup(source_path)

        safety = self.create_backup("pre_restore", actor=actor, now=now)
        try:
            with closing(sqlite3.connect(str(source_path), timeout=10.0)) as source:
                with closing(sqlite3.connect(str(self._db.db_path), timeout=10.0)) as live:
                    source.backup(live)
        except sqlite3.Error as exc:
            raise ForgeError(f"Restore failed: {exc}") from exc

        self._db.initialize()  # bring a restored older backup up to date
        # The restored database may not contain this actor's id, so log without a user id.
        self._audit.log(
            "backup.restored",
            user_id=None,
            username=getattr(actor, "username", None),
            entity_type="backup",
            detail=f"file={source_path.name}, pre_restore={safety.file_name}",
        )
        return {"restored_from": str(source_path), "pre_restore_backup": safety.file_path}

    # ------------------------------------------------------------------- reset
    def verify_actor_password(self, actor: object, password: str) -> None:
        """Raise ForgeError when ``password`` is not the signed-in user's password."""
        actor_id = getattr(actor, "id", None)
        if actor_id is None or not password:
            raise ForgeError("The administrator password is incorrect.")
        with closing(self._db.connect()) as conn:
            row = conn.execute(
                "SELECT password_salt, password_hash FROM users WHERE id = ?", (actor_id,)
            ).fetchone()
        if row is None or not verify_password(password, row["password_salt"], row["password_hash"]):
            raise ForgeError("The administrator password is incorrect.")

    def reset_software(
        self,
        actor: object,
        *,
        password: str,
        confirmation: str,
        now: datetime | None = None,
    ) -> dict[str, str]:
        """Erase all data, settings and activation on this PC after a safety backup."""
        require_permission(actor, "settings.manage")
        if (confirmation or "").strip().upper() != "RESET":
            raise ForgeError("Type RESET to confirm the software reset.")
        self.verify_actor_password(actor, password)

        safety = self.create_backup("pre_reset", actor=actor, now=now)
        username = getattr(actor, "username", None)

        db_path = Path(self._db.db_path)
        for candidate in (
            db_path,
            Path(f"{db_path}-wal"),
            Path(f"{db_path}-shm"),
            Path(f"{db_path}-journal"),
        ):
            try:
                candidate.unlink(missing_ok=True)
            except OSError as exc:
                raise ForgeError(f"Could not clear the database file: {exc}") from exc

        for cleanup in (
            paths.activation_record_path,
            paths.otp_record_path,
            paths.install_marker_path,
            paths.activation_config_path,
        ):
            try:
                paths.remove_file(cleanup())
            except OSError:
                continue

        self._db.initialize()
        self._audit.log(
            "software.reset",
            user_id=None,
            username=username,
            entity_type="settings",
            detail=f"pre-reset backup={safety.file_name}",
        )
        return {"pre_reset_backup": safety.file_path}
