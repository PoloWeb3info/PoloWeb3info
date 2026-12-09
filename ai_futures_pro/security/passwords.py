"""Argon2id password hashing — Step 8.1.

Prefer storing the encoded hash in deployment secret management
(`BOT_ADMIN_PASSWORD_HASH` and/or `admin_auth.json`), not plaintext.
"""

from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError


# OWASP-aligned Argon2id parameters (moderate for 2GB droplet)
_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,  # 64 MiB
    parallelism=2,
    hash_len=32,
    salt_len=16,
)


def hash_password(password: str) -> str:
    """Return Argon2id encoded hash string."""
    if not password:
        raise ValueError("empty_password")
    return _HASHER.hash(password)


def verify_password(password: str, encoded_hash: str) -> bool:
    """Constant-time verify via argon2 library."""
    if not password or not encoded_hash:
        return False
    try:
        return bool(_HASHER.verify(encoded_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(encoded_hash: str) -> bool:
    try:
        return bool(_HASHER.check_needs_rehash(encoded_hash))
    except (InvalidHashError, TypeError, ValueError):
        return True


def is_argon2_hash(value: str | None) -> bool:
    v = (value or "").strip()
    return v.startswith("$argon2id$") or v.startswith("$argon2i$") or v.startswith("$argon2d$")
