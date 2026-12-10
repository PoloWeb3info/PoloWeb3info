"""Encrypt secrets at rest (Fernet) — Step 8.2.

Key material is derived from BOT_SECRETS_KEY or BOT_SESSION_SECRET.
Ciphertext only is persisted; plaintext never written to disk by this box.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC


_SALT = b"ai-futures-pro-secrets-v1"


def derive_fernet_key(master_secret: str) -> bytes:
    if not master_secret:
        raise ValueError("empty_master_secret")
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_SALT,
        iterations=390_000,
    )
    raw = kdf.derive(master_secret.encode("utf-8"))
    return base64.urlsafe_b64encode(raw)


class SecretBox:
    """Small Fernet wrapper for API key / secret encryption at rest."""

    def __init__(self, master_secret: str):
        self._fernet = Fernet(derive_fernet_key(master_secret))

    def encrypt(self, plaintext: str) -> str:
        if plaintext is None:
            plaintext = ""
        token = self._fernet.encrypt(str(plaintext).encode("utf-8"))
        return token.decode("ascii")

    def decrypt(self, token: str) -> str:
        if not token:
            return ""
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError, TypeError) as exc:
            raise ValueError("decrypt_failed") from exc

    def fingerprint(self, plaintext: str) -> str:
        """Non-reversible short fingerprint for admin UI (never the secret)."""
        if not plaintext:
            return ""
        digest = hashlib.sha256(plaintext.encode("utf-8")).hexdigest()
        return f"{digest[:6]}…{digest[-4:]}"


def mask_secret(value: str | None, *, show: int = 4) -> str:
    if not value:
        return ""
    v = str(value)
    if len(v) <= show * 2:
        return "•" * len(v)
    return f"{v[:show]}…{v[-show:]}"


def looks_like_ciphertext(value: str | None) -> bool:
    v = (value or "").strip()
    return v.startswith("gAAAA")  # Fernet token prefix
