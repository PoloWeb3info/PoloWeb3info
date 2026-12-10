"""Step 8.1 — Admin Authentication.

- Environment-based initial admin password (bootstrap)
- Argon2id password hashing (hash in env and/or admin_auth.json)
- Secure HMAC sessions with expiration
- TOTP 2FA
- Login rate limit + brute-force protection
- Login history
- Admin action audit hooks

Password changes update the persisted Argon2id hash and sync
BOT_ADMIN_PASSWORD_HASH in .env (clearing plaintext BOT_ADMIN_PASSWORD)
so env secret and hash stay consistent. Prefer deployment secret
management for the hash — do not rely on plaintext env long-term.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from ai_futures_pro.security.login_history import LoginHistoryStore
from ai_futures_pro.security.passwords import (
    hash_password,
    is_argon2_hash,
    needs_rehash,
    verify_password,
)
from ai_futures_pro.security.rate_limit import LoginBruteForceGuard
from ai_futures_pro.security.totp_2fa import (
    generate_totp_secret,
    provisioning_uri,
    seal_secret,
    snapshot_2fa,
    unseal_secret,
    verify_totp,
)


AUTH_FEATURES = (
    "environment_based_initial_admin_password",
    "argon2id_password_hashing",
    "secure_session",
    "two_factor_auth",
    "login_rate_limit",
    "brute_force_protection",
    "session_expiration",
    "login_history",
    "admin_action_audit",
)


def _rewrite_env_keys(env_path: Path, updates: dict[str, str | None]) -> bool:
    """Update or append keys in .env; None value removes the key line."""
    if not env_path.exists():
        return False
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    seen: set[str] = set()
    out: list[str] = []
    for line in lines:
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=", line)
        if not m:
            out.append(line)
            continue
        key = m.group(1)
        if key not in updates:
            out.append(line)
            continue
        seen.add(key)
        val = updates[key]
        if val is None:
            continue  # drop key
        out.append(f"{key}={val}")
    for key, val in updates.items():
        if key in seen or val is None:
            continue
        out.append(f"{key}={val}")
    text = "\n".join(out) + "\n"
    tmp = env_path.with_suffix(".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(env_path)
        env_path.chmod(0o600)
        return True
    except OSError:
        return False


class AdminAuth:
    """Production-minded admin authentication for Step 8.1."""

    name = "admin_auth_v1"

    def __init__(
        self,
        username: str,
        password: str,
        secret: str,
        *,
        data_dir: Path | None = None,
        password_hash: str | None = None,
        ttl_sec: int = 259200,  # 3 days default
        max_attempts: int = 5,
        window_sec: int = 900,
        lockout_sec: int = 900,
        env_path: Path | None = None,
        audit_fn: Callable[[str, dict[str, Any]], None] | None = None,
    ):
        self.username = (username or "admin").strip()
        self.secret = (secret or "dev-session-secret").strip()
        self.ttl = max(300, int(ttl_sec))
        self.data_dir = Path(data_dir) if data_dir else Path(".")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.auth_path = self.data_dir / "admin_auth.json"
        self.sessions_path = self.data_dir / "admin_sessions.json"
        self.env_path = Path(env_path) if env_path else None
        self.audit_fn = audit_fn

        self.guard = LoginBruteForceGuard(
            max_attempts=max_attempts, window_sec=window_sec, lockout_sec=lockout_sec
        )
        self.history = LoginHistoryStore(data_dir=self.data_dir)
        self._lock = threading.RLock()
        self._sessions: dict[str, dict[str, Any]] = {}
        self._pending_2fa: dict[str, dict[str, Any]] = {}  # ticket -> meta

        self._password_hash: str = ""
        self._totp_enabled: bool = False
        self._totp_sealed: str | None = None
        self._bootstrap_source: str = "none"
        self._load_or_bootstrap(password=password, password_hash=password_hash)
        self._load_sessions()

    # ---- persistence ----------------------------------------------------

    def _audit(self, kind: str, payload: dict[str, Any]) -> None:
        if self.audit_fn:
            try:
                self.audit_fn(kind, payload)
            except Exception:  # noqa: BLE001
                pass

    def _load_or_bootstrap(self, *, password: str, password_hash: str | None) -> None:
        with self._lock:
            loaded = False
            if self.auth_path.exists():
                try:
                    raw = json.loads(self.auth_path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict) and is_argon2_hash(raw.get("password_hash")):
                        self._password_hash = str(raw["password_hash"])
                        self._totp_enabled = bool(raw.get("totp_enabled"))
                        self._totp_sealed = raw.get("totp_secret_sealed")
                        self._bootstrap_source = "admin_auth_json"
                        loaded = True
                except (OSError, json.JSONDecodeError, TypeError):
                    pass

            env_hash = (password_hash or os.getenv("BOT_ADMIN_PASSWORD_HASH") or "").strip()
            if not loaded and is_argon2_hash(env_hash):
                self._password_hash = env_hash
                self._bootstrap_source = "env_password_hash"
                self._persist_auth()
                loaded = True

            if not loaded:
                # Bootstrap from environment plaintext initial password
                bootstrap = (password or "").strip()
                if not bootstrap or bootstrap in {"changeme", "change-me-on-deploy"}:
                    # Still hash whatever we have so the system can boot; flag weak
                    bootstrap = bootstrap or "changeme"
                self._password_hash = hash_password(bootstrap)
                self._bootstrap_source = "env_initial_password"
                self._persist_auth()
                # Sync hash into .env; keep plaintext only until first change
                self._sync_env_hash(self._password_hash, clear_plaintext=False)

            # Rehash if parameters drifted
            if needs_rehash(self._password_hash) and password and verify_password(
                password, self._password_hash
            ):
                self._password_hash = hash_password(password)
                self._persist_auth()
                self._sync_env_hash(self._password_hash, clear_plaintext=False)

    def _persist_auth(self) -> None:
        payload = {
            "engine": self.name,
            "step": "8.1",
            "updated_at": time.time(),
            "username": self.username,
            "password_hash": self._password_hash,
            "hash_alg": "argon2id",
            "totp_enabled": self._totp_enabled,
            "totp_secret_sealed": self._totp_sealed,
            "bootstrap_source": self._bootstrap_source,
            "note": (
                "Prefer BOT_ADMIN_PASSWORD_HASH / deployment secrets; "
                "plaintext BOT_ADMIN_PASSWORD is bootstrap-only"
            ),
        }
        tmp = self.auth_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self.auth_path)
        try:
            self.auth_path.chmod(0o600)
        except OSError:
            pass

    def _sync_env_hash(self, encoded_hash: str, *, clear_plaintext: bool) -> dict[str, Any]:
        """Keep env secret and password hash consistent when .env is writable."""
        path = self.env_path
        if path is None:
            root = os.getenv("AI_FUTURES_PRO_ROOT")
            if root:
                path = Path(root) / ".env"
            else:
                path = Path.cwd() / ".env"
        if not path.exists():
            return {"synced": False, "reason": "env_file_missing", "path": str(path)}
        updates: dict[str, str | None] = {
            "BOT_ADMIN_PASSWORD_HASH": encoded_hash,
        }
        if clear_plaintext:
            # Empty plaintext so hash is source of truth
            updates["BOT_ADMIN_PASSWORD"] = ""
        ok = _rewrite_env_keys(path, updates)
        return {
            "synced": ok,
            "path": str(path),
            "cleared_plaintext": clear_plaintext,
            "hash_key": "BOT_ADMIN_PASSWORD_HASH",
        }

    # ---- password -------------------------------------------------------

    def verify_password_only(self, username: str, password: str) -> bool:
        if not secrets.compare_digest(username.strip(), self.username):
            # still run a dummy verify for timing
            verify_password(password or "x", self._password_hash)
            return False
        return verify_password(password, self._password_hash)

    def change_password(
        self,
        *,
        current_password: str,
        new_password: str,
        actor: str | None = None,
    ) -> dict[str, Any]:
        if len(new_password or "") < 12:
            return {"ok": False, "error": "password_too_short", "min_length": 12}
        if not self.verify_password_only(self.username, current_password):
            self._audit(
                "admin_password_change_failed",
                {"reason": "bad_current", "actor": actor or self.username},
            )
            return {"ok": False, "error": "bad_current_password"}
        with self._lock:
            self._password_hash = hash_password(new_password)
            self._bootstrap_source = "password_change_api"
            self._persist_auth()
            sync = self._sync_env_hash(self._password_hash, clear_plaintext=True)
            # Invalidate all sessions on password change
            self._sessions.clear()
            self._pending_2fa.clear()
        self._persist_sessions()
        self._audit(
            "admin_password_changed",
            {
                "actor": actor or self.username,
                "env_synced": sync.get("synced"),
                "cleared_plaintext": sync.get("cleared_plaintext"),
                "hash_alg": "argon2id",
            },
        )
        return {
            "ok": True,
            "step": "8.1",
            "hash_alg": "argon2id",
            "sessions_revoked": True,
            "env_sync": sync,
            "note": (
                "Password hash updated in admin_auth.json and BOT_ADMIN_PASSWORD_HASH; "
                "plaintext BOT_ADMIN_PASSWORD cleared when env writable"
            ),
        }

    # ---- sessions -------------------------------------------------------

    def _load_sessions(self) -> None:
        """Restore sessions from disk so restarts do not force instant logout."""
        if not self.sessions_path.exists():
            return
        try:
            raw = json.loads(self.sessions_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        now = time.time()
        kept: dict[str, dict[str, Any]] = {}
        for tok, meta in raw.items():
            if not isinstance(tok, str) or not isinstance(meta, dict):
                continue
            try:
                exp = float(meta.get("exp") or 0)
            except (TypeError, ValueError):
                continue
            if exp <= now:
                continue
            kept[tok] = meta
        with self._lock:
            self._sessions = kept
        if len(kept) != len(raw):
            self._persist_sessions()

    def _persist_sessions(self) -> None:
        with self._lock:
            payload = dict(self._sessions)
        tmp = self.sessions_path.with_suffix(".tmp")
        try:
            tmp.write_text(
                json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n",
                encoding="utf-8",
            )
            tmp.replace(self.sessions_path)
            try:
                os.chmod(self.sessions_path, 0o600)
            except OSError:
                pass
        except OSError:
            pass

    def issue(
        self,
        *,
        username: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> str:
        token = secrets.token_urlsafe(32)
        sig = hmac.new(
            self.secret.encode("utf-8"), token.encode("utf-8"), hashlib.sha256
        ).hexdigest()[:24]
        full = f"{token}.{sig}"
        now = time.time()
        with self._lock:
            self._sessions[full] = {
                "exp": now + self.ttl,
                "issued_at": now,
                "username": username or self.username,
                "role": "admin",
                "ip": ip,
                "user_agent": (user_agent or "")[:240],
            }
        self._persist_sessions()
        return full

    def valid(self, token: str | None) -> bool:
        if not token or "." not in token:
            return False
        raw, sig = token.rsplit(".", 1)
        expect = hmac.new(
            self.secret.encode("utf-8"), raw.encode("utf-8"), hashlib.sha256
        ).hexdigest()[:24]
        if not hmac.compare_digest(sig, expect):
            return False
        with self._lock:
            meta = self._sessions.get(token)
            if not meta:
                return False
            if time.time() > float(meta["exp"]):
                self._sessions.pop(token, None)
                dirty = True
                ok = False
            else:
                # sliding expiration — activity extends the 3-day window
                meta["exp"] = time.time() + self.ttl
                dirty = True
                ok = True
        if dirty:
            self._persist_sessions()
        return ok

    def revoke(self, token: str | None) -> bool:
        if not token:
            return False
        with self._lock:
            removed = self._sessions.pop(token, None) is not None
        if removed:
            self._persist_sessions()
        return removed

    def session_info(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        with self._lock:
            meta = self._sessions.get(token)
            return deepcopy(meta) if meta else None

    def role_of(self, token: str | None) -> str | None:
        info = self.session_info(token)
        if not info:
            return None
        return str(info.get("role") or "admin")

    def authorize(self, token: str | None, *, roles: tuple[str, ...] = ("admin",)) -> bool:
        """Authentication + role authorization for Admin API (Step 8.2)."""
        if not self.valid(token):
            return False
        role = (self.role_of(token) or "").lower()
        return role in {r.lower() for r in roles}

    # ---- 2FA ------------------------------------------------------------

    def totp_status(self) -> dict[str, Any]:
        with self._lock:
            return snapshot_2fa(
                enabled=self._totp_enabled, configured=bool(self._totp_sealed)
            )

    def setup_2fa(self) -> dict[str, Any]:
        secret = generate_totp_secret()
        sealed = seal_secret(secret, self.secret)
        with self._lock:
            self._totp_sealed = sealed
            self._totp_enabled = False  # enable after confirm
            self._persist_auth()
        uri = provisioning_uri(secret=secret, username=self.username)
        self._audit("admin_2fa_setup_started", {"username": self.username})
        return {
            "ok": True,
            "step": "8.1",
            "secret": secret,
            "otpauth_url": uri,
            "enabled": False,
            "note": "Confirm with a TOTP code via /api/auth/2fa/enable to activate",
        }

    def enable_2fa(self, code: str) -> dict[str, Any]:
        with self._lock:
            if not self._totp_sealed:
                return {"ok": False, "error": "2fa_not_configured"}
            secret = unseal_secret(self._totp_sealed, self.secret)
            if not secret or not verify_totp(secret, code):
                self._audit("admin_2fa_enable_failed", {"reason": "bad_code"})
                return {"ok": False, "error": "bad_totp"}
            self._totp_enabled = True
            self._persist_auth()
        self._audit("admin_2fa_enabled", {"username": self.username})
        return {"ok": True, "step": "8.1", "enabled": True}

    def disable_2fa(self, *, password: str, code: str) -> dict[str, Any]:
        if not self.verify_password_only(self.username, password):
            return {"ok": False, "error": "bad_password"}
        with self._lock:
            secret = unseal_secret(self._totp_sealed or "", self.secret) if self._totp_sealed else None
            if self._totp_enabled and secret and not verify_totp(secret, code):
                return {"ok": False, "error": "bad_totp"}
            self._totp_enabled = False
            self._totp_sealed = None
            self._persist_auth()
        self._audit("admin_2fa_disabled", {"username": self.username})
        return {"ok": True, "step": "8.1", "enabled": False}

    def _issue_pending_2fa(
        self, *, ip: str | None, user_agent: str | None
    ) -> str:
        ticket = secrets.token_urlsafe(24)
        with self._lock:
            self._pending_2fa[ticket] = {
                "exp": time.time() + 300,
                "ip": ip,
                "user_agent": user_agent,
                "username": self.username,
            }
        return ticket

    # ---- login ----------------------------------------------------------

    def login(
        self,
        username: str,
        password: str,
        *,
        totp_code: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        ip = ip or "unknown"
        gate = self.guard.check(ip=ip, username=username)
        if not gate.get("ok"):
            self.history.record(
                username=username,
                success=False,
                ip=ip,
                user_agent=user_agent,
                reason="rate_limited",
            )
            self._audit(
                "admin_login_blocked",
                {"username": username, "ip": ip, "reason": "rate_limited"},
            )
            return {
                "ok": False,
                "error": "login_rate_limited",
                "retry_after_sec": gate.get("retry_after_sec"),
                "brute_force_protection": True,
                "step": "8.1",
            }

        if not self.verify_password_only(username, password):
            self.guard.record_failure(ip=ip, username=username)
            self.history.record(
                username=username,
                success=False,
                ip=ip,
                user_agent=user_agent,
                reason="bad_credentials",
            )
            self._audit(
                "admin_login_failed",
                {"username": username, "ip": ip, "reason": "bad_credentials"},
            )
            return {"ok": False, "error": "bad_credentials", "step": "8.1"}

        with self._lock:
            totp_on = self._totp_enabled and bool(self._totp_sealed)
            sealed = self._totp_sealed

        if totp_on:
            if not totp_code:
                ticket = self._issue_pending_2fa(ip=ip, user_agent=user_agent)
                self.history.record(
                    username=username,
                    success=False,
                    ip=ip,
                    user_agent=user_agent,
                    reason="requires_2fa",
                    requires_2fa=True,
                )
                return {
                    "ok": False,
                    "error": "requires_2fa",
                    "requires_2fa": True,
                    "pending_2fa_token": ticket,
                    "step": "8.1",
                }
            secret = unseal_secret(sealed or "", self.secret)
            if not secret or not verify_totp(secret, totp_code):
                self.guard.record_failure(ip=ip, username=username)
                self.history.record(
                    username=username,
                    success=False,
                    ip=ip,
                    user_agent=user_agent,
                    reason="bad_totp",
                    requires_2fa=True,
                )
                self._audit(
                    "admin_login_failed",
                    {"username": username, "ip": ip, "reason": "bad_totp"},
                )
                return {"ok": False, "error": "bad_totp", "step": "8.1"}

        self.guard.record_success(ip=ip, username=username)
        token = self.issue(username=username, ip=ip, user_agent=user_agent)
        self.history.record(
            username=username,
            success=True,
            ip=ip,
            user_agent=user_agent,
            reason="ok",
            requires_2fa=totp_on,
        )
        self._audit(
            "admin_login_success",
            {
                "username": username,
                "ip": ip,
                "two_factor": totp_on,
                "session_ttl_sec": self.ttl,
            },
        )
        return {
            "ok": True,
            "token": token,
            "expires_in_sec": self.ttl,
            "two_factor": totp_on,
            "step": "8.1",
            "features": list(AUTH_FEATURES),
        }

    def complete_2fa(
        self,
        pending_token: str,
        totp_code: str,
        *,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> dict[str, Any]:
        ip = ip or "unknown"
        with self._lock:
            meta = self._pending_2fa.get(pending_token)
            if not meta or time.time() > float(meta["exp"]):
                self._pending_2fa.pop(pending_token, None)
                return {"ok": False, "error": "pending_2fa_expired", "step": "8.1"}
            sealed = self._totp_sealed
            username = str(meta.get("username") or self.username)
        secret = unseal_secret(sealed or "", self.secret)
        if not secret or not verify_totp(secret, totp_code):
            self.guard.record_failure(ip=ip, username=username)
            self.history.record(
                username=username,
                success=False,
                ip=ip,
                user_agent=user_agent,
                reason="bad_totp",
                requires_2fa=True,
            )
            return {"ok": False, "error": "bad_totp", "step": "8.1"}
        with self._lock:
            self._pending_2fa.pop(pending_token, None)
        self.guard.record_success(ip=ip, username=username)
        token = self.issue(username=username, ip=ip, user_agent=user_agent)
        self.history.record(
            username=username,
            success=True,
            ip=ip,
            user_agent=user_agent,
            reason="ok_2fa",
            requires_2fa=True,
        )
        self._audit(
            "admin_login_success",
            {"username": username, "ip": ip, "two_factor": True, "via": "pending_2fa"},
        )
        return {
            "ok": True,
            "token": token,
            "expires_in_sec": self.ttl,
            "two_factor": True,
            "step": "8.1",
        }

    def logout(self, token: str | None, *, ip: str | None = None) -> dict[str, Any]:
        ok = self.revoke(token)
        self._audit("admin_logout", {"ok": ok, "ip": ip})
        return {"ok": True, "revoked": ok, "step": "8.1"}

    # ---- snapshots ------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            sessions = len(self._sessions)
            pending = len(self._pending_2fa)
        return {
            "ok": True,
            "phase": 8,
            "step": "8.1",
            "engine": self.name,
            "features": list(AUTH_FEATURES),
            "username": self.username,
            "hash_alg": "argon2id",
            "password_bootstrap_source": self._bootstrap_source,
            "password_hash_persisted": self.auth_path.exists(),
            "env_hash_preferred": True,
            "session": {
                "ttl_sec": self.ttl,
                "ttl_days": round(self.ttl / 86400.0, 2),
                "active_sessions": sessions,
                "pending_2fa": pending,
                "secure": True,
                "sliding_expiration": True,
                "persisted": True,
            },
            "two_factor": self.totp_status(),
            "rate_limit": {
                "max_attempts": self.guard.max_attempts,
                "window_sec": self.guard.window_sec,
                "lockout_sec": self.guard.lockout_sec,
                "brute_force_protection": True,
            },
            "login_history_tail": self.history.recent(10),
            "admin_action_audit": True,
            "note": (
                "Initial password from env; Argon2id hash in admin_auth.json + "
                "BOT_ADMIN_PASSWORD_HASH. Prefer deployment secret management."
            ),
            "rule": "password_change_syncs_env_hash_and_clears_plaintext",
        }


# Backward-compatible name used by dashboard.app
class AuthSessions(AdminAuth):
    """Alias — existing imports keep working."""

    def verify_login(self, username: str, password: str) -> bool:
        """Legacy helper — password only (no rate limit / 2FA). Prefer login()."""
        return self.verify_password_only(username, password)
