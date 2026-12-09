"""Simple session auth — password from env (hash upgrade in Phase 7)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time


class AuthSessions:
    def __init__(self, username: str, password: str, secret: str, ttl_sec: int = 86400):
        self.username = username
        self._password = password
        self.secret = secret.encode()
        self.ttl = ttl_sec
        self._sessions: dict[str, float] = {}

    def verify_login(self, username: str, password: str) -> bool:
        return secrets.compare_digest(username, self.username) and secrets.compare_digest(
            password, self._password
        )

    def issue(self) -> str:
        token = secrets.token_urlsafe(24)
        sig = hmac.new(self.secret, token.encode(), hashlib.sha256).hexdigest()[:16]
        full = f"{token}.{sig}"
        self._sessions[full] = time.time() + self.ttl
        return full

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        exp = self._sessions.get(token)
        if not exp:
            return False
        if time.time() > exp:
            self._sessions.pop(token, None)
            return False
        return True
