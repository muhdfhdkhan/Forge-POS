"""Filesystem locations used by ForgePOS.

Runtime data (SQLite database, logs, backups) lives outside the repository in
the Windows application-data directory. Set ``FORGEPOS_DATA_DIR`` to override
it (used by tests and portable installs).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "ForgePOS"


def project_root() -> Path:
    """Return the application root, where ``main.py`` and resource folders live."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parents[3]


def data_dir() -> Path:
    """Return the writable per-user data directory and make sure it exists."""
    override = os.environ.get("FORGEPOS_DATA_DIR")
    if override:
        base = Path(override).expanduser()
    elif sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = (
            Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        ) / APP_DIR_NAME
    else:
        base = Path.home() / ".forgepos"
    base.mkdir(parents=True, exist_ok=True)
    return base


def database_path() -> Path:
    """Return the SQLite database file path."""
    return data_dir() / "forgepos.db"


def migrations_dir() -> Path:
    """Return the folder containing versioned SQL migration scripts."""
    return project_root() / "database" / "migrations"


def assets_dir() -> Path:
    """Return the folder containing icons, images and logos."""
    return project_root() / "assets"


# ---------------------------------------------------------------------------
# Installation directory, activation records and backup folder
# ---------------------------------------------------------------------------
def install_dir() -> Path:
    """Folder that holds the installed program (carried when the app is copied).

    For a frozen PyInstaller build this is the folder containing the ``.exe``.
    In development it is the repository root, and ``FORGEPOS_INSTALL_DIR`` can
    point it at a scratch folder so tests and demos do not touch the repo.
    """
    override = os.environ.get("FORGEPOS_INSTALL_DIR")
    if override:
        base = Path(override).expanduser()
    elif getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = project_root()
    base.mkdir(parents=True, exist_ok=True)
    return base


def install_marker_path() -> Path:
    """Hidden marker written into the install folder on first launch."""
    return install_dir() / ".forgepos-install"


def activation_config_path() -> Path:
    """Signed owner e-mail / Gmail delivery config carried with the install."""
    return install_dir() / "activation_config.json"


def activation_record_path() -> Path:
    """Hidden record in the per-user data folder binding this PC to the install."""
    return data_dir() / ".forgepos.lic"


def otp_record_path() -> Path:
    """Pending one-time-code record for an activation in progress."""
    return data_dir() / ".forgepos-otp.json"


def backups_dir() -> Path:
    """Default local backup folder used when no backup location is configured."""
    folder = data_dir() / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


# ---------------------------------------------------------------------------
# Hidden activation files (Windows refuses to overwrite or delete hidden files
# until their hidden attribute is cleared, so every replace/delete goes through
# these helpers).
# ---------------------------------------------------------------------------
def unhide_file(path: Path) -> None:
    """Clear the Windows hidden attribute on ``path`` when it is set."""
    try:
        if os.name == "nt" and path.exists():
            import ctypes

            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
            if attrs != -1 and attrs & 0x02:
                ctypes.windll.kernel32.SetFileAttributesW(str(path), attrs & ~0x02)
    except Exception:
        pass


def remove_file(path: Path) -> None:
    """Delete ``path`` even when Windows has marked it hidden."""
    unhide_file(path)
    path.unlink(missing_ok=True)
