"""Shared pytest fixtures."""

from __future__ import annotations

import sys
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from forgepos.config import paths  # noqa: E402
from forgepos.core import security  # noqa: E402
from forgepos.core.audit import AuditRepository  # noqa: E402
from forgepos.core.database import Database  # noqa: E402
from forgepos.modules.auth import AuthService, InitialAdminData  # noqa: E402

TEST_PASSWORD = "Admin@123"


@pytest.fixture(autouse=True)
def fast_password_hashing(monkeypatch):
    """Use cheap PBKDF2 rounds in service tests so the suite stays fast."""
    monkeypatch.setattr(security, "PBKDF2_ITERATIONS", 1_000)


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    database = Database(
        db_path=tmp_path / "forgepos_test.db",
        migrations_dir=paths.migrations_dir(),
    )
    database.initialize()
    return database


@pytest.fixture()
def audit(db: Database) -> AuditRepository:
    return AuditRepository(db)


@pytest.fixture()
def auth(db: Database, audit: AuditRepository) -> AuthService:
    return AuthService(db, audit)


@pytest.fixture()
def admin(auth: AuthService):
    """Create and return the first administrator account."""
    return auth.create_initial_admin(
        InitialAdminData(
            full_name="Administrator",
            username="admin",
            password=TEST_PASSWORD,
            confirm_password=TEST_PASSWORD,
        )
    )


@pytest.fixture()
def audit_actions(db: Database):
    """Return a function that lists recorded audit actions in order."""

    def read() -> list[str]:
        with closing(db.connect()) as conn:
            return [row["action"] for row in conn.execute("SELECT action FROM audit_logs ORDER BY id")]

    return read


@pytest.fixture()
def audit_rows(db: Database):
    """Return a function that lists full audit rows as dicts."""

    def read() -> list[dict]:
        with closing(db.connect()) as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM audit_logs ORDER BY id")]

    return read
