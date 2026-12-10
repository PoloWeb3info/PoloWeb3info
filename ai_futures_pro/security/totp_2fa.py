"""TOTP 2FA — Step 8.1.

Secret lives in admin_auth.json (mode 600), never returned after setup
except the one-time provisioning URI.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

import pyotp


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(*, secret: str, username: str, issuer: str = "AI Futures Pro") -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=issuer)


def verify_totp(secret: str, code: str, *, window: int = 1) -> bool:
    if not secret or not code:
        return False
    digits = "".join(c for c in str(code).strip() if c.isdigit())
    if len(digits) < 6:
        return False
    totp = pyotp.TOTP(secret)
    try:
        return bool(totp.verify(digits, valid_window=window))
    except Exception:  # noqa: BLE001
        return False


def seal_secret(secret: str, session_secret: str) -> str:
    """Light integrity wrap — not a substitute for disk permissions."""
    mac = hmac.new(
        session_secret.encode("utf-8"),
        secret.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:16]
    return f"{secret}.{mac}"


def unseal_secret(sealed: str, session_secret: str) -> str | None:
    if not sealed or "." not in sealed:
        # accept raw base32 for migration
        if sealed and sealed.isalnum() and len(sealed) >= 16:
            return sealed
        return None
    secret, mac = sealed.rsplit(".", 1)
    expect = hmac.new(
        session_secret.encode("utf-8"),
        secret.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:16]
    if not hmac.compare_digest(mac, expect):
        return None
    return secret


def snapshot_2fa(*, enabled: bool, configured: bool) -> dict[str, Any]:
    return {
        "enabled": bool(enabled),
        "configured": bool(configured),
        "method": "totp",
        "label": "2FA (TOTP)",
    }
