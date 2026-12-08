"""Dashboard password auth — same env keys as prior bot panels."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from dataclasses import dataclass, field


def load_dashboard_password() -> str:
    """Prefer ADMIN_PASSWORD (spot-ta), then CONTROL_PANEL_PASSWORD, then DASHBOARD_PASSWORD."""
    for key in ("ADMIN_PASSWORD", "CONTROL_PANEL_PASSWORD", "DASHBOARD_PASSWORD"):
        raw = os.getenv(key)
        if raw is not None and str(raw).strip():
            return str(raw).strip()
    return "changeme"


def password_matches(provided: str, expected: str | None = None) -> bool:
    exp = expected if expected is not None else load_dashboard_password()
    return hmac.compare_digest(str(provided or ""), str(exp))


def _session_secret() -> bytes:
    """Stable across process restarts so WS tokens survive dashboard restarts."""
    raw = (os.getenv("DASHBOARD_SESSION_SECRET") or "").strip()
    if not raw:
        raw = load_dashboard_password()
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
