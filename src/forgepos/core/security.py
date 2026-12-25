"""Password hashing and password-policy helpers.

Passwords are never stored or logged in plain text. Each password is hashed
with PBKDF2-HMAC-SHA256 and a unique random salt (Python standard library).
"""

from __future__ import annotations

import base64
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


# ---------------------------------------------------------------------------
# Secret obfuscation (for the SMTP app password kept in the database / install
# folder). This keeps the secret out of plain sight in casual inspection; it is
# not a substitute for a proper OS key store, so the docs recommend a dedicated
# Gmail App Password that can be revoked at any time.
# ---------------------------------------------------------------------------
_SECRET_PREFIX = "enc:v1:"
_SECRET_KEY = hashlib.sha256(b"ForgePOS local secret protection v1").digest()
_NONCE_BYTES = 12


def _keystream(nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        out.extend(hashlib.sha256(_SECRET_KEY + nonce + counter.to_bytes(4, "big")).digest())
        counter += 1
    return bytes(out[:length])


def obfuscate_secret(plaintext: str) -> str:
    """Hide ``plaintext`` as an ``enc:v1:...`` token (safe to store in SQLite)."""
    if not plaintext:
        return ""
    data = plaintext.encode("utf-8")
    nonce = secrets.token_bytes(_NONCE_BYTES)
    stream = _keystream(nonce, len(data))
    cipher = bytes(a ^ b for a, b in zip(data, stream))
    token = base64.urlsafe_b64encode(nonce + cipher).decode("ascii")
    return _SECRET_PREFIX + token


def deobfuscate_secret(stored: str | None) -> str:
    """Reverse :func:`obfuscate_secret`. Plain (unprefixed) values pass through."""
    text = "" if stored is None else str(stored)
    if not text:
        return ""
    if not text.startswith(_SECRET_PREFIX):
        return text
    try:
        raw = base64.urlsafe_b64decode(text[len(_SECRET_PREFIX):].encode("ascii"))
    except Exception:
        return ""
    if len(raw) < _NONCE_BYTES:
        return ""
    nonce, cipher = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
    stream = _keystream(nonce, len(cipher))
    return bytes(a ^ b for a, b in zip(cipher, stream)).decode("utf-8", "replace")


# ---------------------------------------------------------------------------
# One-time codes and symmetric signatures (licensing records)
# ---------------------------------------------------------------------------
def generate_otp(digits: int = 6) -> str:
    """Return a random numeric one-time code (cryptographically secure RNG)."""
    return "".join(str(secrets.randbelow(10)) for _ in range(digits))


def sign_text(text: str, key: bytes) -> str:
    """Return an HMAC-SHA256 hex signature for ``text`` using ``key``."""
    return hmac.new(key, text.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_signature(text: str, signature: str, key: bytes) -> bool:
    """Constant-time check that ``signature`` matches ``text`` for ``key``."""
    if not signature:
        return False
    return hmac.compare_digest(sign_text(text, key), signature)
