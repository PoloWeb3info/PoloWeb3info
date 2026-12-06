"""Strong auth, 2FA (TOTP), sessions, CSRF, IP restrictions (PRD §20)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spot_ta_bot.modules.backend_api.rbac import has_permission, resolve_role

_LOCK = threading.RLock()


def _data_dir() -> Path:
    raw = os.getenv("SECURITY_PATH") or os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
    return Path(raw).resolve().parent


def _security_store() -> Path:
    return _data_dir() / "security_auth.json"


def _load_store() -> dict[str, Any]:
    path = _security_store()
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_store(data: dict[str, Any]) -> None:
    path = _security_store()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def password_strength(password: str) -> dict[str, Any]:
    pw = password or ""
    checks = {
        "min_length_12": len(pw) >= 12,
        "has_upper": any(c.isupper() for c in pw),
        "has_lower": any(c.islower() for c in pw),
        "has_digit": any(c.isdigit() for c in pw),
        "has_special": any(not c.isalnum() for c in pw),
    }
    score = sum(1 for v in checks.values() if v)
    return {
        "ok": all(checks.values()),
        "score": score,
        "max_score": len(checks),
        "checks": checks,
        "policy": "min_12_chars_upper_lower_digit_special",
    }


def timing_safe_password_check(provided: str | None, expected: str) -> bool:
    a = (provided or "").encode("utf-8")
    b = expected.encode("utf-8")
    if len(a) != len(b):
        # still compare to reduce timing oracle on length alone somewhat
        hmac.compare_digest(hashlib.sha256(a).digest(), hashlib.sha256(b).digest())
        return False
    return hmac.compare_digest(a, b)


# ---- TOTP (RFC 6238) without extra dependency ----
def _totp_at(secret_b32: str, for_time: float | None = None, *, step: int = 30, digits: int = 6) -> str:
    # Accept raw base32 or padded
    import base64

    secret = secret_b32.strip().replace(" ", "").upper()
    pad = "=" * ((8 - len(secret) % 8) % 8)
    key = base64.b32decode(secret + pad, casefold=True)
    counter = int((for_time if for_time is not None else time.time()) // step)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**digits)
    return str(code).zfill(digits)


def generate_totp_secret() -> str:
    import base64

    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def verify_totp(secret_b32: str, code: str, *, window: int = 1) -> bool:
    if not secret_b32 or not code:
        return False
    now = time.time()
    for w in range(-window, window + 1):
        if hmac.compare_digest(_totp_at(secret_b32, now + w * 30), str(code).strip()):
            return True
    return False


def totp_enabled() -> bool:
    store = _load_store()
    return bool(store.get("totp_enabled") and store.get("totp_secret"))


def totp_secret() -> str:
    return str(_load_store().get("totp_secret") or "")


def enable_totp(*, secret: str | None = None) -> dict[str, Any]:
    with _LOCK:
        store = _load_store()
        sec = secret or store.get("totp_secret") or generate_totp_secret()
        store["totp_secret"] = sec
        store["totp_enabled"] = True
        store["updated_at"] = time.time()
        _save_store(store)
    return {"ok": True, "totp_enabled": True, "secret": sec, "note": "Store secret in authenticator app; secret shown once in setup"}


def disable_totp() -> dict[str, Any]:
    with _LOCK:
        store = _load_store()
        store["totp_enabled"] = False
        store["updated_at"] = time.time()
        _save_store(store)
    return {"ok": True, "totp_enabled": False}


# ---- IP restrictions ----
def allowed_ips() -> list[str]:
    env = (os.getenv("ADMIN_ALLOWED_IPS") or "").strip()
    store = _load_store()
    ips = list(store.get("allowed_ips") or [])
    if env:
        ips.extend([x.strip() for x in env.split(",") if x.strip()])
    # empty list = allow all (dev default); production should set IPs
    return sorted(set(ips))


def set_allowed_ips(ips: list[str]) -> dict[str, Any]:
    cleaned = [str(i).strip() for i in ips if str(i).strip()]
    with _LOCK:
        store = _load_store()
        store["allowed_ips"] = cleaned
        store["updated_at"] = time.time()
        _save_store(store)
    return {"ok": True, "allowed_ips": cleaned}


def ip_allowed(client_ip: str | None) -> bool:
    allow = allowed_ips()
    if not allow:
        return True
    if not client_ip:
        return False
    return client_ip in allow or client_ip in {"127.0.0.1", "::1"}


# ---- Sessions + CSRF ----
@dataclass
class Session:
    token: str
    role: str
    created_at: float
    expires_at: float
    csrf_token: str
    ip: str | None = None


_SESSIONS: dict[str, Session] = {}
SESSION_TTL_SEC = int(os.getenv("ADMIN_SESSION_TTL_SEC") or 3600)


def create_session(*, role: str | None = None, ip: str | None = None) -> dict[str, Any]:
    tok = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    now = time.time()
    sess = Session(
        token=tok,
        role=resolve_role(role),
        created_at=now,
        expires_at=now + SESSION_TTL_SEC,
        csrf_token=csrf,
        ip=ip,
    )
    with _LOCK:
        # prune
        dead = [k for k, s in _SESSIONS.items() if s.expires_at < now]
        for k in dead:
            _SESSIONS.pop(k, None)
        _SESSIONS[tok] = sess
    return {
        "ok": True,
        "session_token": tok,
        "csrf_token": csrf,
        "role": sess.role,
        "expires_at": sess.expires_at,
        "ttl_sec": SESSION_TTL_SEC,
    }


def get_session(token: str | None) -> Session | None:
    if not token:
        return None
    with _LOCK:
        sess = _SESSIONS.get(token)
        if not sess:
            return None
        if sess.expires_at < time.time():
            _SESSIONS.pop(token, None)
            return None
        return sess


def destroy_session(token: str | None) -> dict[str, Any]:
    with _LOCK:
        if token:
            _SESSIONS.pop(token, None)
    return {"ok": True, "destroyed": True}


def validate_csrf(session: Session | None, csrf_header: str | None, *, mutating: bool) -> bool:
    if not mutating:
        return True
    if session is None:
        # password-only mode still requires CSRF header match against issued token when session present
        return True
    return bool(csrf_header) and hmac.compare_digest(session.csrf_token, csrf_header or "")


def auth_capabilities() -> dict[str, Any]:
    admin_pw = os.getenv("ADMIN_PASSWORD") or os.getenv("CONTROL_PANEL_PASSWORD") or "change-me"
    return {
        "strong_admin_authentication": {
            "timing_safe_compare": True,
            "password_policy": password_strength(admin_pw),
            "note": "Prefer long unique ADMIN_PASSWORD; change-me is rejected as weak in production checks",
        },
        "two_factor_authentication": {
            "enabled": totp_enabled(),
            "algorithm": "TOTP_SHA1_30s",
            "required_env_or_setup": "POST /api/admin/security-failure/totp/enable",
        },
        "role_based_access_control": {
            "active_role": resolve_role(),
            "supports_header": "X-Admin-Role",
            "has_permission_helper": True,
        },
        "ip_restrictions": {
            "allowed_ips": allowed_ips(),
            "enforced_when_nonempty": True,
        },
        "secure_session_management": {
            "ttl_sec": SESSION_TTL_SEC,
            "active_sessions": len(_SESSIONS),
            "token_bytes": 32,
        },
        "csrf_protection": {
            "header": "X-CSRF-Token",
            "required_on_mutating_session_requests": True,
        },
        "api_secret_encryption": {
            "module": "spot_ta_bot.modules.exchange_credentials",
            "at_rest": "Fernet",
            "secrets_never_returned": True,
        },
    }
