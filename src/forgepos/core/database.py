"""SQLite connection handling and versioned migration runner."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from forgepos.config import paths


class Database:
    """Owns the SQLite file location and applies pending SQL migrations."""

    def __init__(
        self,
        db_path: Path | None = None,
        migrations_dir: Path | None = None,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else paths.database_path()
        self.migrations_dir = (
            Path(migrations_dir) if migrations_dir is not None else paths.migrations_dir()
        )
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        """Open a connection with row access by name and foreign keys enforced."""
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    def initialize(self) -> None:
        """Enable WAL journaling and apply any migrations not yet applied."""
        with closing(self.connect()) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            self._apply_migrations(conn)

    def _apply_migrations(self, conn: sqlite3.Connection) -> list[str]:
        """Apply each ``*.sql`` migration exactly once, in filename order."""
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version    TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
            )
            """
        )
        conn.commit()

        applied = {
            row["version"] for row in conn.execute("SELECT version FROM schema_migrations")
        }
        newly_applied: list[str] = []

        for script in sorted(self.migrations_dir.glob("*.sql")):
            if script.name in applied:
                continue

            sql = script.read_text(encoding="utf-8")
            safe_name = script.name.replace("'", "''")
            # Run the migration and its version record in one transaction so a
            # failing script can never be recorded as applied.
            versioned_sql = (
                "BEGIN IMMEDIATE;\n"
                f"{sql}\n"
                f"INSERT INTO schema_migrations (version) VALUES ('{safe_name}');\n"
                "COMMIT;"
            )
            try:
                conn.executescript(versioned_sql)
            except sqlite3.Error:
                if conn.in_transaction:
                    conn.rollback()
                raise
            newly_applied.append(script.name)

        return newly_applied
