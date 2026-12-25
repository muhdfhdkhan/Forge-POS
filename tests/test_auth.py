"""Tests for the authentication service (setup, sign-in, lockout, audit)."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta

import pytest

from forgepos.core import security
from forgepos.core.database import Database
from forgepos.core.security import verify_password
from forgepos.modules.auth import AuthError, AuthService, InitialAdminData

PASSWORD = "Admin@123"


@pytest.fixture(autouse=True)
def fast_password_hashing(monkeypatch):
    """Keep service tests quick; real iteration strength is tested in test_security."""
    monkeypatch.setattr(security, "PBKDF2_ITERATIONS", 1_000)


def make_admin(**overrides) -> InitialAdminData:
    values = {
        "full_name": "Administrator",
        "username": "admin",
        "password": PASSWORD,
        "confirm_password": PASSWORD,
    }
    values.update(overrides)
    return InitialAdminData(**values)


def fetch_user_row(db: Database, username: str = "admin") -> dict:
    with closing(db.connect()) as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    assert row is not None
    return dict(row)


# ------------------------------------------------------------------ first run
def test_needs_setup_is_true_for_an_empty_database(auth: AuthService) -> None:
    assert auth.needs_setup() is True


def test_create_initial_admin_creates_an_active_admin(auth: AuthService) -> None:
    user = auth.create_initial_admin(make_admin())

    assert user.username == "admin"
    assert user.full_name == "Administrator"
    assert user.role == "admin"
    assert user.role_label == "Administrator"
    assert user.is_active is True
    assert user.last_login_at is None
    assert user.created_at
    assert auth.needs_setup() is False


def test_initial_admin_password_is_stored_as_salted_hash(
    auth: AuthService, db: Database, audit_actions
) -> None:
    auth.create_initial_admin(make_admin())
    row = fetch_user_row(db)

    assert row["password_hash"] != PASSWORD
    assert PASSWORD not in row["password_hash"]
    assert row["password_salt"]
    assert verify_password(PASSWORD, row["password_salt"], row["password_hash"]) is True
    assert audit_actions() == ["admin.created"]


def test_user_model_never_exposes_password_fields(auth: AuthService) -> None:
    user = auth.create_initial_admin(make_admin())
    assert not hasattr(user, "password")
    assert not hasattr(user, "password_hash")
    assert not hasattr(user, "password_salt")


def test_setup_cannot_run_twice(auth: AuthService) -> None:
    auth.create_initial_admin(make_admin())
    with pytest.raises(AuthError, match="already been completed"):
        auth.create_initial_admin(make_admin(username="second", full_name="Second Owner"))


@pytest.mark.parametrize(
    ("overrides", "expected_message"),
    [
        ({"full_name": "   "}, "Full name is required"),
        ({"username": ""}, "Username is required"),
        ({"username": "ab"}, "Username must be 3-20 characters"),
        ({"username": "bad name"}, "Username must be 3-20 characters"),
        ({"username": "admin!"}, "Username must be 3-20 characters"),
        ({"password": "short1", "confirm_password": "short1"}, "at least 8 characters"),
        ({"password": "onlyletters", "confirm_password": "onlyletters"}, "at least one digit"),
        ({"password": "12345678", "confirm_password": "12345678"}, "at least one letter"),
        ({"confirm_password": "Different1"}, "Passwords do not match"),
    ],
)
def test_setup_validation_rejects_bad_input(
    auth: AuthService, overrides: dict, expected_message: str
) -> None:
    with pytest.raises(AuthError, match=expected_message):
        auth.create_initial_admin(make_admin(**overrides))
    assert auth.needs_setup() is True


# ------------------------------------------------------------------- sign-in
def test_authenticate_returns_user_and_updates_last_login(auth: AuthService, db: Database) -> None:
    auth.create_initial_admin(make_admin())

    user = auth.authenticate("admin", PASSWORD)

    assert user.username == "admin"
    assert user.last_login_at is not None
    row = fetch_user_row(db)
    assert row["failed_attempts"] == 0
    assert row["locked_until"] is None


def test_authenticate_accepts_username_case_insensitively(auth: AuthService) -> None:
    auth.create_initial_admin(make_admin())
    assert auth.authenticate("ADMIN", PASSWORD).username == "admin"


def test_authenticate_trims_username_whitespace(auth: AuthService) -> None:
    auth.create_initial_admin(make_admin())
    assert auth.authenticate("  admin  ", PASSWORD).username == "admin"


def test_empty_credentials_are_rejected(auth: AuthService) -> None:
    auth.create_initial_admin(make_admin())
    with pytest.raises(AuthError, match="enter both username and password"):
        auth.authenticate("", PASSWORD)
    with pytest.raises(AuthError, match="enter both username and password"):
        auth.authenticate("admin", "")


def test_unknown_user_and_wrong_password_give_the_same_message(auth: AuthService) -> None:
    auth.create_initial_admin(make_admin())

    with pytest.raises(AuthError) as wrong_password:
        auth.authenticate("admin", "WrongPass1")
    with pytest.raises(AuthError) as unknown_user:
        auth.authenticate("no-such-user", "WrongPass1")

    assert str(wrong_password.value) == str(unknown_user.value)
    assert "Incorrect username or password" in str(wrong_password.value)


def test_failed_attempts_are_counted_and_audited(auth: AuthService, db: Database, audit_actions) -> None:
    auth.create_initial_admin(make_admin())

    with pytest.raises(AuthError):
        auth.authenticate("admin", "WrongPass1")
    with pytest.raises(AuthError):
        auth.authenticate("admin", "WrongPass2")

    row = fetch_user_row(db)
    assert row["failed_attempts"] == 2
    assert row["locked_until"] is None
    assert audit_actions() == ["admin.created", "auth.login_failed", "auth.login_failed"]


def test_account_locks_after_five_failures_and_rejects_correct_password(
    auth: AuthService, db: Database, audit_actions
) -> None:
    auth.create_initial_admin(make_admin())

    for attempt in range(1, 5):
        with pytest.raises(AuthError) as error:
            auth.authenticate("admin", f"WrongPass{attempt}")
        assert str(error.value) == "Incorrect username or password. Please try again."

    with pytest.raises(AuthError, match="Account locked for 5 minutes"):
        auth.authenticate("admin", "WrongPass5")

    row = fetch_user_row(db)
    assert row["failed_attempts"] == 5
    assert row["locked_until"] is not None

    with pytest.raises(AuthError, match="Too many failed sign-in attempts"):
        auth.authenticate("admin", PASSWORD)

    assert fetch_user_row(db)["failed_attempts"] == 5
    assert audit_actions()[-1] == "auth.login_blocked"


def test_correct_login_after_four_failures_resets_the_counter(auth: AuthService, db: Database) -> None:
    auth.create_initial_admin(make_admin())
    for attempt in range(4):
        with pytest.raises(AuthError):
            auth.authenticate("admin", f"WrongPass{attempt}")

    user = auth.authenticate("admin", PASSWORD)
    assert user.username == "admin"
    row = fetch_user_row(db)
    assert row["failed_attempts"] == 0
    assert row["locked_until"] is None


def test_successful_login_after_lock_expiry_resets_the_account(auth: AuthService, db: Database) -> None:
    auth.create_initial_admin(make_admin())
    for attempt in range(5):
        with pytest.raises(AuthError):
            auth.authenticate("admin", f"WrongPass{attempt}")

    expired = (datetime.now() - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
    with closing(db.connect()) as conn:
        with conn:
            conn.execute("UPDATE users SET locked_until = ? WHERE username = 'admin'", (expired,))

    user = auth.authenticate("admin", PASSWORD)
    assert user.username == "admin"
    row = fetch_user_row(db)
    assert row["failed_attempts"] == 0
    assert row["locked_until"] is None


def test_failed_attempt_after_lock_expiry_restarts_counter(auth: AuthService, db: Database) -> None:
    auth.create_initial_admin(make_admin())
    for attempt in range(5):
        with pytest.raises(AuthError):
            auth.authenticate("admin", f"WrongPass{attempt}")

    expired = (datetime.now() - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S")
    with closing(db.connect()) as conn:
        with conn:
            conn.execute("UPDATE users SET locked_until = ? WHERE username = 'admin'", (expired,))

    with pytest.raises(AuthError) as error:
        auth.authenticate("admin", "WrongAgain1")
    assert str(error.value) == "Incorrect username or password. Please try again."

    row = fetch_user_row(db)
    assert row["failed_attempts"] == 1
    assert row["locked_until"] is None


def test_inactive_account_cannot_sign_in(auth: AuthService, db: Database, audit_actions) -> None:
    auth.create_initial_admin(make_admin())
    with closing(db.connect()) as conn:
        with conn:
            conn.execute("UPDATE users SET is_active = 0 WHERE username = 'admin'")

    with pytest.raises(AuthError, match="account is disabled"):
        auth.authenticate("admin", PASSWORD)
    assert audit_actions()[-1] == "auth.login_failed"


def test_logout_records_an_audit_event(auth: AuthService, audit_actions) -> None:
    auth.create_initial_admin(make_admin())
    user = auth.authenticate("admin", PASSWORD)
    auth.logout(user)
    assert audit_actions() == ["admin.created", "auth.login_success", "auth.logout"]


def test_passwords_never_appear_in_audit_log(auth: AuthService, audit_rows) -> None:
    auth.create_initial_admin(make_admin())
    try:
        auth.authenticate("admin", "WrongSecret99")
    except AuthError:
        pass
    auth.authenticate("admin", PASSWORD)
    auth.logout(auth.authenticate("admin", PASSWORD))

    rows = audit_rows()
    assert rows
    for row in rows:
        serialised = " ".join(str(value) for value in row.values())
        assert PASSWORD not in serialised
        assert "WrongSecret99" not in serialised
