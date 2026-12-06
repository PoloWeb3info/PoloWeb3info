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
# Default 24h — short TTL + in-memory-only sessions caused "auto logout" on every deploy.
SESSION_TTL_SEC = int(os.getenv("ADMIN_SESSION_TTL_SEC") or 86400)
SESSION_SLIDING = (os.getenv("ADMIN_SESSION_SLIDING") or "1").strip().lower() in {"1", "true", "yes", "on"}
_SESSION_FILE = "admin_sessions.json"
_REDIS_PREFIX = "admin:session:"


def _session_ttl() -> int:
    try:
        return max(300, int(os.getenv("ADMIN_SESSION_TTL_SEC") or SESSION_TTL_SEC or 86400))
    except ValueError:
        return 86400


def _sessions_path() -> Path:
    return _data_dir() / _SESSION_FILE


def _session_to_dict(sess: Session) -> dict[str, Any]:
    return {
        "token": sess.token,
        "role": sess.role,
        "created_at": sess.created_at,
        "expires_at": sess.expires_at,
        "csrf_token": sess.csrf_token,
        "ip": sess.ip,
    }


def _session_from_dict(raw: dict[str, Any]) -> Session | None:
    try:
        return Session(
            token=str(raw["token"]),
            role=str(raw.get("role") or "admin"),
            created_at=float(raw.get("created_at") or 0),
            expires_at=float(raw.get("expires_at") or 0),
            csrf_token=str(raw.get("csrf_token") or ""),
            ip=(str(raw["ip"]) if raw.get("ip") is not None else None),
        )
    except Exception:  # noqa: BLE001
        return None


def _redis_client():
    url = (os.getenv("REDIS_URL") or "").strip()
    if not url:
        return None
    try:
        import redis

        client = redis.Redis.from_url(url, decode_responses=True)
        client.ping()
        return client
    except Exception:  # noqa: BLE001
        return None


def _persist_session(sess: Session) -> None:
    ttl = max(1, int(sess.expires_at - time.time()))
    payload = json.dumps(_session_to_dict(sess))
    client = _redis_client()
    if client is not None:
        try:
            client.setex(f"{_REDIS_PREFIX}{sess.token}", ttl, payload)
        except Exception:  # noqa: BLE001
            pass
    # File fallback (survives container recreate when data volume is mounted).
    with _LOCK:
        try:
            path = _sessions_path()
            data: dict[str, Any] = {}
            if path.is_file():
                try:
                    loaded = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        data = loaded
                except Exception:  # noqa: BLE001
                    data = {}
            now = time.time()
            # prune expired
            data = {
                k: v
                for k, v in data.items()
                if isinstance(v, dict) and float(v.get("expires_at") or 0) > now
            }
            data[sess.token] = _session_to_dict(sess)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data), encoding="utf-8")
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except Exception:  # noqa: BLE001
            pass


def _load_persisted_session(token: str) -> Session | None:
    client = _redis_client()
    if client is not None:
        try:
            raw = client.get(f"{_REDIS_PREFIX}{token}")
            if raw:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return _session_from_dict(parsed)
        except Exception:  # noqa: BLE001
            pass
    try:
        path = _sessions_path()
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return None
        raw = data.get(token)
        if isinstance(raw, dict):
            return _session_from_dict(raw)
    except Exception:  # noqa: BLE001
        return None
    return None


def _delete_persisted_session(token: str) -> None:
    client = _redis_client()
    if client is not None:
        try:
            client.delete(f"{_REDIS_PREFIX}{token}")
        except Exception:  # noqa: BLE001
            pass
    with _LOCK:
        try:
            path = _sessions_path()
            if not path.is_file():
                return
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and token in data:
                data.pop(token, None)
                path.write_text(json.dumps(data), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass


def create_session(*, role: str | None = None, ip: str | None = None) -> dict[str, Any]:
    tok = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    now = time.time()
    ttl = _session_ttl()
    sess = Session(
        token=tok,
        role=resolve_role(role),
        created_at=now,
        expires_at=now + ttl,
        csrf_token=csrf,
        ip=ip,
    )
    with _LOCK:
        dead = [k for k, s in _SESSIONS.items() if s.expires_at < now]
        for k in dead:
            _SESSIONS.pop(k, None)
        _SESSIONS[tok] = sess
    _persist_session(sess)
    return {
        "ok": True,
        "session_token": tok,
        "csrf_token": csrf,
        "role": sess.role,
        "expires_at": sess.expires_at,
        "ttl_sec": ttl,
        "persistent": True,
        "sliding": SESSION_SLIDING,
    }


def get_session(token: str | None) -> Session | None:
    if not token:
        return None
    now = time.time()
    with _LOCK:
        sess = _SESSIONS.get(token)
    if sess is None:
        sess = _load_persisted_session(token)
        if sess is not None:
            with _LOCK:
                _SESSIONS[token] = sess
    if sess is None:
        return None
    if sess.expires_at < now:
        with _LOCK:
            _SESSIONS.pop(token, None)
        _delete_persisted_session(token)
        return None
    # Sliding expiry — activity keeps the admin panel logged in.
    if SESSION_SLIDING:
        ttl = _session_ttl()
        # Renew when less than half TTL remains (avoid write storm).
        if sess.expires_at - now < (ttl * 0.5):
            sess.expires_at = now + ttl
            with _LOCK:
                _SESSIONS[token] = sess
            _persist_session(sess)
    return sess


def refresh_session(token: str | None) -> dict[str, Any]:
    sess = get_session(token)
    if sess is None:
        return {"ok": False, "authenticated": False}
    ttl = _session_ttl()
    sess.expires_at = time.time() + ttl
    with _LOCK:
        _SESSIONS[sess.token] = sess
    _persist_session(sess)
    return {
        "ok": True,
        "authenticated": True,
        "role": sess.role,
        "csrf_token": sess.csrf_token,
        "expires_at": sess.expires_at,
        "ttl_sec": ttl,
    }


def destroy_session(token: str | None) -> dict[str, Any]:
    with _LOCK:
        if token:
            _SESSIONS.pop(token, None)
    if token:
        _delete_persisted_session(token)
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
            "ttl_sec": _session_ttl(),
            "active_sessions": len(_SESSIONS),
            "token_bytes": 32,
            "persistent_redis_or_file": True,
            "sliding": SESSION_SLIDING,
            "survives_container_recreate": True,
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
