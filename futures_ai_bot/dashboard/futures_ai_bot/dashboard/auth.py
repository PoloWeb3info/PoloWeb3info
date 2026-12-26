"""Dashboard password auth — same env keys as prior bot panels."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from dataclasses import dataclass, field

# Used only when no dashboard password and no DASHBOARD_SESSION_SECRET are set.
# Process-local so sessions die with the process; login still fails closed.
_RUNTIME_SESSION_SECRET = secrets.token_hex(32)


def load_dashboard_password() -> str | None:
    """Prefer ADMIN_PASSWORD (spot-ta), then CONTROL_PANEL_PASSWORD, then DASHBOARD_PASSWORD.

    Returns None when no password is configured. Callers must fail closed.
    """
    for key in ("ADMIN_PASSWORD", "CONTROL_PANEL_PASSWORD", "DASHBOARD_PASSWORD"):
        raw = os.getenv(key)
        if raw is not None and str(raw).strip():
            return str(raw).strip()
    return None


def password_configured() -> bool:
    return bool(load_dashboard_password())


def password_matches(provided: str, expected: str | None = None) -> bool:
    exp = expected if expected is not None else load_dashboard_password()
    if not exp:
        return False
    provided_s = str(provided or "")
    exp_s = str(exp)
    if len(provided_s) != len(exp_s):
        hmac.compare_digest(exp_s, exp_s)
        return False
    return hmac.compare_digest(provided_s, exp_s)


def _session_secret() -> bytes:
    """Stable across process restarts so signed cookies survive dashboard restarts."""
    raw = (os.getenv("DASHBOARD_SESSION_SECRET") or "").strip()
    if not raw:
        raw = load_dashboard_password() or _RUNTIME_SESSION_SECRET
    return hashlib.sha256(f"fab-session-v1:{raw}".encode("utf-8")).digest()


@dataclass
class SessionStore:
    """HMAC-signed session tokens (survive dashboard restarts).

    Logout uses a short-lived in-memory denylist (best-effort until TTL).
    """

    ttl_sec: int = 60 * 60 * 12
    _revoked: dict[str, float] = field(default_factory=dict)

    def create(self) -> str:
        exp = int(time.time()) + int(self.ttl_sec)
        nonce = secrets.token_urlsafe(18)
        body = f"{exp}.{nonce}"
        sig = hmac.new(_session_secret(), body.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{body}.{sig}"

    def _purge_revoked(self) -> None:
        now = time.time()
        dead = [k for k, until in self._revoked.items() if until <= now]
        for k in dead:
            self._revoked.pop(k, None)

    def valid(self, token: str | None) -> bool:
        if not token or token.count(".") != 2:
            return False
        self._purge_revoked()
        if token in self._revoked:
            return False
        exp_s, nonce, sig = token.split(".", 2)
        if not exp_s.isdigit() or not nonce or not sig:
            return False
        body = f"{exp_s}.{nonce}"
        expect = hmac.new(_session_secret(), body.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expect):
            return False
        if time.time() > int(exp_s):
            return False
        return True

    def revoke(self, token: str | None) -> None:
        if not token:
            return
        # Keep until natural expiry (or ttl cap)
        until = time.time() + float(self.ttl_sec)
        if token.count(".") == 2:
            exp_s = token.split(".", 1)[0]
            if exp_s.isdigit():
                until = min(until, float(exp_s) + 1.0)
        self._revoked[token] = until


def session_cookie_name() -> str:
    return os.getenv("DASHBOARD_SESSION_COOKIE") or "fab_session"
