"""Simple session-token auth backed by CONTROL_PANEL_PASSWORD.

Sessions persist to disk so panel container recreates do not blank the UI
or force a silent logout mid-poll.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, Request, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials

COOKIE_NAME = "tb_session"
SESSION_TTL_SEC = 60 * 60 * 12  # 12 hours

_sessions: dict[str, float] = {}  # token -> expires_at
_lock = threading.Lock()
_basic = HTTPBasic(auto_error=False)
_loaded = False


def panel_password() -> str:
    return os.getenv("CONTROL_PANEL_PASSWORD", "change-me")


def _sessions_path() -> Path:
    raw = (
        os.getenv("SESSIONS_PATH")
        or os.getenv("STATUS_PATH")
        or "/opt/binance-spot-grid/data/status.json"
    )
    status_path = Path(raw)
    return status_path.with_name("sessions.json")


def _load_sessions() -> None:
    global _loaded, _sessions
    if _loaded:
        return
    path = _sessions_path()
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _sessions = {
                    str(k): float(v)
                    for k, v in data.items()
                    if isinstance(v, (int, float))
                }
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        _sessions = {}
    _loaded = True
    _purge_expired(persist=False)


def _persist_sessions() -> None:
    path = _sessions_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(_sessions), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _purge_expired(*, persist: bool = True) -> None:
    now = time.time()
    dead = [t for t, exp in _sessions.items() if exp <= now]
    if not dead:
        return
    for t in dead:
        _sessions.pop(t, None)
    if persist:
        _persist_sessions()


def create_session() -> str:
    with _lock:
        _load_sessions()
        _purge_expired(persist=False)
        token = secrets.token_urlsafe(32)
        _sessions[token] = time.time() + SESSION_TTL_SEC
        _persist_sessions()
        return token


def revoke_session(token: str | None) -> None:
    if not token:
        return
    with _lock:
        _load_sessions()
        if token in _sessions:
            _sessions.pop(token, None)
            _persist_sessions()


def session_valid(token: str | None) -> bool:
    if not token:
        return False
    with _lock:
        _load_sessions()
        _purge_expired(persist=False)
        exp = _sessions.get(token)
        if exp is None:
            return False
        if exp <= time.time():
            _sessions.pop(token, None)
            _persist_sessions()
            return False
        # sliding expiry
        _sessions[token] = time.time() + SESSION_TTL_SEC
        _persist_sessions()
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
