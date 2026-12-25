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
