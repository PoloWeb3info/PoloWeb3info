"""Dashboard password auth — same env keys as prior bot panels."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from dataclasses import dataclass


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


@dataclass
class SessionStore:
    """In-memory session tokens (single-process dashboard)."""

    ttl_sec: int = 60 * 60 * 12
    _sessions: dict[str, float] | None = None

    def __post_init__(self) -> None:
        if self._sessions is None:
            self._sessions = {}

    def create(self) -> str:
        token = secrets.token_urlsafe(32)
        assert self._sessions is not None
        self._sessions[token] = time.time() + self.ttl_sec
        return token

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        assert self._sessions is not None
        exp = self._sessions.get(token)
        if exp is None:
            return False
        if time.time() > exp:
            self._sessions.pop(token, None)
            return False
        return True

    def revoke(self, token: str | None) -> None:
        if token and self._sessions is not None:
            self._sessions.pop(token, None)


def session_cookie_name() -> str:
    return os.getenv("DASHBOARD_SESSION_COOKIE") or "fab_session"
