"""Simple session-token auth backed by CONTROL_PANEL_PASSWORD."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

COOKIE_NAME = "tb_session"
SESSION_TTL_SEC = 60 * 60 * 12  # 12 hours

_sessions: dict[str, float] = {}  # token -> expires_at
_basic = HTTPBasic(auto_error=False)


def panel_password() -> str:
    return os.getenv("CONTROL_PANEL_PASSWORD", "change-me")


def _purge_expired() -> None:
    now = time.time()
    dead = [t for t, exp in _sessions.items() if exp <= now]
    for t in dead:
        _sessions.pop(t, None)


def create_session() -> str:
    _purge_expired()
    token = secrets.token_urlsafe(32)
    _sessions[token] = time.time() + SESSION_TTL_SEC
    return token


def revoke_session(token: str | None) -> None:
    if token:
        _sessions.pop(token, None)


def session_valid(token: str | None) -> bool:
    if not token:
        return False
    _purge_expired()
    exp = _sessions.get(token)
    if exp is None:
        return False
    if exp <= time.time():
        _sessions.pop(token, None)
        return False
    # sliding expiry
    _sessions[token] = time.time() + SESSION_TTL_SEC
    return True


def password_matches(candidate: str) -> bool:
    expected = panel_password()
    return hmac.compare_digest(
        hashlib.sha256(candidate.encode("utf-8")).digest(),
        hashlib.sha256(expected.encode("utf-8")).digest(),
    )


async def require_auth(
    request: Request,
    credentials: Annotated[HTTPBasicCredentials | None, Depends(_basic)] = None,
    tb_session: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None,
) -> None:
    if session_valid(tb_session):
        return
    if credentials is not None and password_matches(credentials.password):
        # Basic auth works as an alternative (API clients / curl).
        return
    # Allow unauthenticated login page + login POST only.
    path = request.url.path
    if path in {"/login", "/api/login"} and request.method in {"GET", "POST"}:
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": 'Basic realm="Trading Bot"'},
    )
