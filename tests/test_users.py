"""Tests for staff account management, role permissions and admin protections."""

from __future__ import annotations

from contextlib import closing
from types import SimpleNamespace

import pytest

from forgepos.core.audit import AuditRepository
from forgepos.core.database import Database
from forgepos.core.errors import ForgeError, PermissionDenied
from forgepos.modules.auth import AuthError, AuthService
from forgepos.modules.users import UserService

PASSWORD = "Staff@1234"


@pytest.fixture()
def users(db: Database, audit: AuditRepository, auth: AuthService, admin) -> UserService:
    return UserService(db, auth, audit)


def restricted_actor() -> SimpleNamespace:
    return SimpleNamespace(id=901, username="cashier1", role="cashier", permissions=frozenset())


def user_row(db: Database, user_id: int) -> dict:
    with closing(db.connect()) as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    assert row is not None
    return dict(row)


def test_list_roles_returns_seeded_roles_with_permissions(users: UserService) -> None:
    roles = {role.code: role for role in users.list_roles()}
    assert set(roles) == {"admin", "manager", "cashier", "kitchen", "accountant"}
    assert "pos.use" in roles["cashier"].permissions
    assert "shifts.manage" in roles["cashier"].permissions
    assert "users.manage" in roles["admin"].permissions
    assert roles["kitchen"].permissions == frozenset({"dashboard.view"})


def test_create_user_requires_users_manage(users: UserService) -> None:
    with pytest.raises(PermissionDenied):
        users.create_user(
            restricted_actor(),
            full_name="Bad Actor",
            username="badactor",
            password=PASSWORD,
            role_code="cashier",
        )
    assert [user.username for user in users.list_users()] == ["admin"]


def test_create_user_hashes_password_assigns_role_and_audits(
    users: UserService, auth: AuthService, db: Database, audit_actions
) -> None:
    actor = auth.get_user(1)
    user = users.create_user(
        actor,
        full_name="Sara Cashier",
        username="sara",
        password=PASSWORD,
        role_code="cashier",
    )
    assert user.username == "sara"
    assert user.full_name == "Sara Cashier"
    assert user.role == "cashier"
    assert user.is_active is True
    assert "pos.use" in user.permissions
    assert "shifts.manage" in user.permissions
    assert "users.manage" not in user.permissions
    assert not hasattr(user, "password_hash")

    row = user_row(db, user.id)
    assert row["password_hash"] != PASSWORD
    assert PASSWORD not in row["password_hash"]

    signed_in = auth.authenticate("sara", PASSWORD)
    assert signed_in.id == user.id
    assert audit_actions() == ["admin.created", "user.created", "auth.login_success"]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"full_name": "  "}, "Full name is required"),
        ({"username": ""}, "Username is required"),
        ({"username": "ab"}, "Username must be 3-20 characters"),
        ({"username": "has space"}, "Username must be 3-20 characters"),
        ({"password": "short1"}, "at least 8 characters"),
        ({"password": "onlyletters"}, "at least one digit"),
        ({"password": "12345678"}, "at least one letter"),
        ({"role_code": "owner"}, "Select a valid role"),
    ],
)
def test_create_user_validation(users: UserService, auth: AuthService, kwargs, message) -> None:
    values = {
        "full_name": "Valid Person",
        "username": "validuser",
        "password": PASSWORD,
        "role_code": "cashier",
    }
    values.update(kwargs)
    with pytest.raises(ForgeError, match=message):
        users.create_user(auth.get_user(1), **values)
    assert [user.username for user in users.list_users()] == ["admin"]


def test_create_user_rejects_duplicate_username(users: UserService, auth: AuthService) -> None:
    actor = auth.get_user(1)
    users.create_user(actor, full_name="One", username="staff1", password=PASSWORD, role_code="cashier")
    with pytest.raises(ForgeError, match="already taken"):
        users.create_user(actor, full_name="Two", username="staff1", password=PASSWORD, role_code="kitchen")


def test_update_user_changes_role_fields_and_password(
    users: UserService, auth: AuthService, db: Database, audit_actions
) -> None:
    actor = auth.get_user(1)
    created = users.create_user(
        actor, full_name="Kitchen Person", username="chef", password=PASSWORD, role_code="kitchen"
    )

    updated = users.update_user(
        actor,
        created.id,
        full_name="Head Chef",
        role_code="manager",
        is_active=False,
        new_password="NewPass@456",
    )
    assert updated.full_name == "Head Chef"
    assert updated.role == "manager"
    assert updated.is_active is False
    assert "reports.view" in updated.permissions

    row = user_row(db, created.id)
    assert row["password_hash"] != PASSWORD
    assert audit_actions()[-2:] == ["user.password_reset", "user.updated"]

    # An old lockout is cleared when the password is reset.
    with closing(db.connect()) as conn:
        with conn:
            conn.execute(
                "UPDATE users SET failed_attempts = 5, locked_until = datetime('now', 'localtime', '+5 minutes') WHERE id = ?",
                (created.id,),
            )
    users.update_user(
        actor, created.id, full_name="Head Chef", role_code="manager", is_active=True, new_password="Another@789"
    )
    row = user_row(db, created.id)
    assert row["failed_attempts"] == 0
    assert row["locked_until"] is None

    # Old password no longer works; the new one does.
    with pytest.raises(AuthError):
        auth.authenticate("chef", PASSWORD)
    assert auth.authenticate("chef", "Another@789").id == created.id


def test_password_reset_does_not_log_plaintext(users: UserService, auth: AuthService, audit_rows) -> None:
    actor = auth.get_user(1)
    created = users.create_user(
        actor, full_name="Kitchen Person", username="chef", password=PASSWORD, role_code="kitchen"
    )
    users.update_user(
        actor, created.id, full_name="Kitchen Person", role_code="kitchen", is_active=True, new_password="NewPass@456"
    )
    for row in audit_rows():
        serialised = " ".join(str(value) for value in row.values())
        assert PASSWORD not in serialised
        assert "NewPass@456" not in serialised


def test_update_user_rejects_weak_new_password(users: UserService, auth: AuthService) -> None:
    actor = auth.get_user(1)
    created = users.create_user(
        actor, full_name="Kitchen Person", username="chef", password=PASSWORD, role_code="kitchen"
    )
    with pytest.raises(ForgeError, match="at least 8 characters"):
        users.update_user(
            actor, created.id, full_name="Kitchen Person", role_code="kitchen", is_active=True, new_password="short"
        )
    assert auth.authenticate("chef", PASSWORD).id == created.id


def test_admin_cannot_demote_or_deactivate_self(users: UserService, auth: AuthService) -> None:
    actor = auth.get_user(1)
    with pytest.raises(ForgeError, match="remove your own administrator role"):
        users.update_user(actor, actor.id, full_name="Administrator", role_code="manager", is_active=True)
    with pytest.raises(ForgeError, match="deactivate your own account"):
        users.update_user(actor, actor.id, full_name="Administrator", role_code="admin", is_active=False)


def test_at_least_one_active_administrator_is_required(users: UserService, auth: AuthService) -> None:
    admin = auth.get_user(1)
    second = users.create_user(
        admin, full_name="Second Admin", username="admin2", password=PASSWORD, role_code="admin"
    )
    # The second admin deactivates the first one.
    first = users.update_user(
        second, admin.id, full_name="Administrator", role_code="admin", is_active=False
    )
    assert first.is_active is False

    # Now the second admin is the only active admin: cannot be demoted or deactivated.
    with pytest.raises(ForgeError, match="remove your own administrator role"):
        users.update_user(second, second.id, full_name="Second Admin", role_code="manager", is_active=True)
    with pytest.raises(ForgeError, match="deactivate your own account"):
        users.update_user(second, second.id, full_name="Second Admin", role_code="admin", is_active=False)


def test_demoting_another_admin_is_allowed_while_one_remains(users: UserService, auth: AuthService) -> None:
    admin = auth.get_user(1)
    second = users.create_user(
        admin, full_name="Second Admin", username="admin2", password=PASSWORD, role_code="admin"
    )
    demoted = users.update_user(admin, second.id, full_name="Second Admin", role_code="cashier", is_active=True)
    assert demoted.role == "cashier"
    assert "users.manage" not in demoted.permissions


def test_update_missing_user_raises(users: UserService, auth: AuthService) -> None:
    with pytest.raises(ForgeError, match="User not found"):
        users.update_user(auth.get_user(1), 999, full_name="Nobody", role_code="cashier", is_active=True)


def test_update_user_requires_users_manage(users: UserService) -> None:
    with pytest.raises(PermissionDenied):
        users.update_user(restricted_actor(), 1, full_name="X", role_code="admin", is_active=True)


def test_list_users_contains_permissions_for_each_role(users: UserService, auth: AuthService) -> None:
    actor = auth.get_user(1)
    users.create_user(actor, full_name="Accountant", username="accounts", password=PASSWORD, role_code="accountant")
    by_name = {user.username: user for user in users.list_users()}
    assert set(by_name) == {"admin", "accounts"}
    assert by_name["admin"].has("settings.manage") is True
    assert by_name["accounts"].has("sales.view") is True
    assert by_name["accounts"].has("pos.use") is False
