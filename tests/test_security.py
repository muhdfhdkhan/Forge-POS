"""Tests for password hashing and the password policy."""

from __future__ import annotations

import pytest

from forgepos.core import security


def test_generate_salt_returns_unique_hex_values() -> None:
    first = security.generate_salt()
    second = security.generate_salt()
    assert first != second
    assert len(first) == security.SALT_BYTES * 2
    bytes.fromhex(first)  # must be valid hex


def test_hash_is_not_plaintext_and_is_deterministic_for_same_salt() -> None:
    salt = security.generate_salt()
    hashed = security.hash_password("Secret123", salt)
    assert "Secret123" not in hashed
    assert len(hashed) == 64  # SHA-256 hex digest
    assert hashed == security.hash_password("Secret123", salt)


def test_unique_salts_produce_different_hashes_for_same_password() -> None:
    first = security.hash_password("Secret123", security.generate_salt())
    second = security.hash_password("Secret123", security.generate_salt())
    assert first != second


def test_verify_password_accepts_correct_and_rejects_wrong() -> None:
    salt = security.generate_salt()
    hashed = security.hash_password("CorrectHorse1", salt)
    assert security.verify_password("CorrectHorse1", salt, hashed) is True
    assert security.verify_password("CorrectHorse2", salt, hashed) is False
    assert security.verify_password("", salt, hashed) is False


def test_validate_password_accepts_policy_compliant_password() -> None:
    assert security.validate_password("Admin@123") == []
    assert security.validate_password("abcdefg1") == []


@pytest.mark.parametrize(
    ("password", "expected_fragment"),
    [
        ("", "at least 8 characters"),
        ("Ab1", "at least 8 characters"),
        ("abcdefgh", "at least one digit"),
        ("12345678", "at least one letter"),
        ("!@#$%^&*", "at least one letter"),
    ],
)
def test_validate_password_reports_policy_violations(password: str, expected_fragment: str) -> None:
    problems = security.validate_password(password)
    assert problems
    assert any(expected_fragment in problem for problem in problems)
