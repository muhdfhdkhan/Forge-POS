"""Tests for the SQLite database helper and migration runner."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from forgepos.config import paths
from forgepos.core.database import Database


def test_initialize_creates_expected_schema_and_is_idempotent(tmp_path: Path) -> None:
    database = Database(db_path=tmp_path / "app.db", migrations_dir=paths.migrations_dir())

    database.initialize()
    database.initialize()  # running twice must be a no-op

    with closing(database.connect()) as conn:
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert {
            "users",
            "roles",
            "audit_logs",
            "schema_migrations",
            "settings",
            "categories",
            "products",
            "customers",
            "dining_tables",
            "shifts",
            "cash_movements",
            "orders",
            "order_items",
            "payments",
            "inventory_movements",
            "purchases",
            "purchase_items",
            "expenses",
            "suppliers",
            "customer_ledger",
            "employee_ledger",
            "print_jobs",
            "backup_runs",
        } <= tables
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        versions = [row["version"] for row in conn.execute("SELECT version FROM schema_migrations")]
        assert versions == [
            "001_create_auth_tables.sql",
            "002_operations.sql",
            "003_operations_expansion.sql",
            "004_made_to_order.sql",
            "005_expense_lifecycle.sql",
        ]
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(purchases)")}
        assert {"supplier_id", "paid_from", "posted_at", "void_reason"} <= columns
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
        assert "advance_balance_paisa" in columns
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(products)")}
        assert "made_to_order" in columns
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(expenses)")}
        assert {"status", "void_reason", "voided_at", "voided_by", "updated_at"} <= columns


def test_operations_migration_seeds_roles_settings_customers_and_tables(db: Database) -> None:
    with closing(db.connect()) as conn:
        roles = {row["code"] for row in conn.execute("SELECT code FROM roles")}
        assert roles == {"admin", "manager", "cashier", "kitchen", "accountant"}

        settings_count = conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0]
        assert settings_count >= 26

        walk_in = conn.execute("SELECT * FROM customers WHERE id = 1").fetchone()
        assert walk_in["name"] == "Walk-in Customer"
        assert walk_in["is_default"] == 1

        table_count = conn.execute("SELECT COUNT(*) FROM dining_tables WHERE is_active = 1").fetchone()[0]
        assert table_count == 8

        category_count = conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
        assert category_count >= 5


def test_connect_returns_rows_by_column_name(tmp_path: Path) -> None:
    database = Database(db_path=tmp_path / "app.db", migrations_dir=paths.migrations_dir())
    database.initialize()
    with closing(database.connect()) as conn:
        row = conn.execute("SELECT 42 AS answer").fetchone()
        assert row["answer"] == 42


def test_new_migration_is_applied_once(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "001_first.sql").write_text("CREATE TABLE first_table (id INTEGER PRIMARY KEY);", encoding="utf-8")

    database = Database(db_path=tmp_path / "app.db", migrations_dir=migrations)
    database.initialize()

    (migrations / "002_second.sql").write_text("CREATE TABLE second_table (id INTEGER PRIMARY KEY);", encoding="utf-8")
    database.initialize()
    database.initialize()

    with closing(database.connect()) as conn:
        versions = [row["version"] for row in conn.execute("SELECT version FROM schema_migrations")]
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    assert versions == ["001_first.sql", "002_second.sql"]
    assert {"first_table", "second_table"} <= tables


def test_failed_migration_is_rolled_back_and_not_recorded(tmp_path: Path) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "001_broken.sql").write_text(
        "CREATE TABLE should_not_survive (id INTEGER PRIMARY KEY);\n"
        "INSERT INTO table_that_does_not_exist (id) VALUES (1);\n",
        encoding="utf-8",
    )

    database = Database(db_path=tmp_path / "app.db", migrations_dir=migrations)
    with pytest.raises(sqlite3.Error):
        database.initialize()

    with closing(database.connect()) as conn:
        tables = {
            row["name"]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        applied = list(conn.execute("SELECT version FROM schema_migrations"))
    assert "should_not_survive" not in tables
    assert applied == []
    assert not conn_in_transaction_left_open(database)


def conn_in_transaction_left_open(database: Database) -> bool:
    with closing(database.connect()) as conn:
        return bool(conn.in_transaction)
