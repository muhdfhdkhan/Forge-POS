"""Password hashing and password-policy helpers.

Passwords are never stored or logged in plain text. Each password is hashed
with PBKDF2-HMAC-SHA256 and a unique random salt (Python standard library).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

HASH_ALGORITHM = "sha256"
PBKDF2_ITERATIONS = 600_000
SALT_BYTES = 16
MIN_PASSWORD_LENGTH = 8


def generate_salt() -> str:
    """Return a new random salt as a hex string."""
    return secrets.token_hex(SALT_BYTES)


def hash_password(password: str, salt: str) -> str:
    """Derive a hex-encoded PBKDF2-HMAC-SHA256 hash for ``password`` and ``salt``."""
    derived = hashlib.pbkdf2_hmac(
        HASH_ALGORITHM,
        password.encode("utf-8"),
        bytes.fromhex(salt),
        PBKDF2_ITERATIONS,
    )
    return derived.hex()


def verify_password(password: str, salt: str, expected_hash: str) -> bool:
    """Return True when ``password`` matches the stored hash (constant-time)."""
    candidate = hash_password(password, salt)
    return hmac.compare_digest(candidate, expected_hash)


def validate_password(password: str) -> list[str]:
    """Return policy violations; an empty list means the password is acceptable."""
    problems: list[str] = []
    if len(password) < MIN_PASSWORD_LENGTH:
        problems.append(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")
    if not any(ch.isalpha() for ch in password):
        problems.append("Password must contain at least one letter.")
    if not any(ch.isdigit() for ch in password):
        problems.append("Password must contain at least one digit.")
    return problems
