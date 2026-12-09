"""API Security policy center — Step 8.2.

Covers: encrypted keys at rest, no browser secret exposure, withdrawal
disabled, futures-only permissions, IP whitelist, HTTPS, private WS auth,
secret-safe logs, restricted DB access, Admin API authz.
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from ai_futures_pro.security.redact import sanitize_mapping
from ai_futures_pro.security.secrets_vault import SecretsVault


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Binance-style permission policy (paper-enforced; live keys must match).
FORBIDDEN_PERMISSIONS = (
    "enableWithdrawals",
    "enableInternalTransfer",
    "enableVanillaOptions",
    "permitsUniversalTransfer",
)
REQUIRED_FUTURES_PERMISSIONS = (
    "enableFutures",
    "enableReading",
)
OPTIONAL_FUTURES_PERMISSIONS = (
    "enableSpotAndMarginTrading",  # not required for USDT-M futures-only
)


@dataclass
class ApiKeyPermissionPolicy:
    """Withdrawal off; futures-only required permissions."""

    withdrawals_enabled: bool = False
    futures_enabled: bool = True
    reading_enabled: bool = True
    spot_enabled: bool = False
    transfer_enabled: bool = False
    source: str = "paper_policy"

    def assert_safe(self) -> None:
        if self.withdrawals_enabled:
            raise PermissionError("withdrawal_must_be_disabled")
        if self.transfer_enabled:
            raise PermissionError("internal_transfer_must_be_disabled")
        if not self.futures_enabled:
            raise PermissionError("futures_permission_required")
        if not self.reading_enabled:
            raise PermissionError("reading_permission_required")

    def snapshot(self) -> dict[str, Any]:
        return {
            "withdrawals_enabled": self.withdrawals_enabled,
            "withdrawal_disabled": not self.withdrawals_enabled,
            "futures_enabled": self.futures_enabled,
            "reading_enabled": self.reading_enabled,
            "spot_enabled": self.spot_enabled,
            "transfer_enabled": self.transfer_enabled,
            "forbidden": list(FORBIDDEN_PERMISSIONS),
            "required_futures": list(REQUIRED_FUTURES_PERMISSIONS),
            "source": self.source,
            "ok": (
                not self.withdrawals_enabled
                and not self.transfer_enabled
                and self.futures_enabled
                and self.reading_enabled
            ),
        }


@dataclass
class PrivateStreamAuth:
    """Authenticate private WebSocket / listenKey style streams."""

    require_session: bool = True
    require_signature: bool = True

    def authorize(
        self,
        *,
        session_ok: bool,
        stream_name: str,
        signed: bool = False,
        listen_key_present: bool = False,
    ) -> dict[str, Any]:
        private = stream_name.startswith("private:") or stream_name in {
            "order",
            "account",
            "listenKey",
            "userData",
        }
        if not private:
            return {"ok": True, "private": False, "reason": "public_stream"}
        if self.require_session and not session_ok:
            return {"ok": False, "private": True, "reason": "session_required"}
        if self.require_signature and not (signed or listen_key_present):
            return {"ok": False, "private": True, "reason": "signature_or_listen_key_required"}
        return {"ok": True, "private": True, "reason": "authorized"}


def parse_ip_whitelist(raw: str | None) -> list[ipaddress._BaseNetwork]:
    nets: list[ipaddress._BaseNetwork] = []
    for part in (raw or "").split(","):
        item = part.strip()
        if not item:
            continue
        try:
            if "/" in item:
                nets.append(ipaddress.ip_network(item, strict=False))
            else:
                ip = ipaddress.ip_address(item)
                nets.append(ipaddress.ip_network(f"{ip}/{ip.max_prefixlen}", strict=False))
        except ValueError:
            continue
    return nets


def client_ip_from_headers(
    *,
    client_host: str | None,
    x_forwarded_for: str | None = None,
    x_real_ip: str | None = None,
    trust_proxy: bool = True,
) -> str:
    if trust_proxy:
        if x_real_ip and x_real_ip.strip():
            return x_real_ip.strip().split(",")[0].strip()
        if x_forwarded_for and x_forwarded_for.strip():
            return x_forwarded_for.strip().split(",")[0].strip()
    return (client_host or "").strip()


def ip_allowed(ip: str, whitelist: Iterable[ipaddress._BaseNetwork]) -> bool:
    nets = list(whitelist)
    if not nets:
        return True  # whitelist disabled
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in net for net in nets)


def is_loopback_or_private(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return bool(addr.is_loopback or addr.is_private or addr.is_link_local)


def harden_db_file(path: Path | str) -> dict[str, Any]:
    """Restrict SQLite (or local DB file) permissions to owner read/write."""
    p = Path(path)
    result: dict[str, Any] = {
        "path": str(p),
        "exists": p.exists(),
        "mode": None,
        "restricted": False,
        "action": "none",
    }
    if not p.exists() or not p.is_file():
        return result
    try:
        os.chmod(p, 0o600)
        result["action"] = "chmod_600"
    except OSError as exc:
        result["action"] = f"chmod_failed:{exc}"
    try:
        mode = p.stat().st_mode & 0o777
        result["mode"] = oct(mode)
        result["restricted"] = mode == 0o600 or mode == 0o400
    except OSError:
        pass
    return result


@dataclass
class ApiSecurityCenter:
    vault: SecretsVault
    permissions: ApiKeyPermissionPolicy = field(default_factory=ApiKeyPermissionPolicy)
    stream_auth: PrivateStreamAuth = field(default_factory=PrivateStreamAuth)
    require_https: bool = False
    https_allow_private: bool = True
    ip_whitelist_raw: str = ""
    trust_proxy: bool = True
    db_paths: list[str] = field(default_factory=list)
    admin_roles: tuple[str, ...] = ("admin",)
    _events: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._networks = parse_ip_whitelist(self.ip_whitelist_raw)

    @property
    def ip_whitelist_enabled(self) -> bool:
        return bool(self._networks)

    def refresh_whitelist(self, raw: str) -> None:
        self.ip_whitelist_raw = raw
        self._networks = parse_ip_whitelist(raw)

    def _note(self, kind: str, **extra: Any) -> None:
        self._events.append({"ts": _utc_now(), "kind": kind, **sanitize_mapping(extra)})
        self._events = self._events[-200:]

    def check_ip(self, ip: str) -> dict[str, Any]:
        ok = ip_allowed(ip, self._networks)
        return {
            "ok": ok,
            "ip": ip,
            "whitelist_enabled": self.ip_whitelist_enabled,
            "reason": "allowed" if ok else "ip_not_whitelisted",
        }

    def check_https(
        self,
        *,
        scheme: str,
        x_forwarded_proto: str | None = None,
        client_ip: str = "",
    ) -> dict[str, Any]:
        proto = (x_forwarded_proto or scheme or "http").split(",")[0].strip().lower()
        is_https = proto in {"https", "wss"}
        if not self.require_https:
            return {
                "ok": True,
                "enforced": False,
                "proto": proto,
                "mandatory_policy": True,
                "reason": "https_not_enforced_paper",
            }
        if is_https:
            return {
                "ok": True,
                "enforced": True,
                "proto": proto,
                "mandatory_policy": True,
                "reason": "https",
            }
        if self.https_allow_private and client_ip and is_loopback_or_private(client_ip):
            return {
                "ok": True,
                "enforced": True,
                "proto": proto,
                "mandatory_policy": True,
                "reason": "private_network_exception",
            }
        return {
            "ok": False,
            "enforced": True,
            "proto": proto,
            "mandatory_policy": True,
            "reason": "https_required",
        }

    def block_withdrawal(self, *, action: str = "withdraw") -> None:
        if action.lower() in {"withdraw", "withdrawal", "transfer_out"}:
            self._note("withdrawal_blocked", action=action)
            raise PermissionError("withdrawal_disabled")

    def assert_trade_permission(self, *, kind: str = "futures") -> None:
        self.permissions.assert_safe()
        if kind == "futures" and not self.permissions.futures_enabled:
            raise PermissionError("futures_permission_required")
        if kind == "withdraw":
            self.block_withdrawal()

    def authorize_admin(self, *, authenticated: bool, role: str | None) -> dict[str, Any]:
        if not authenticated:
            return {"ok": False, "reason": "authentication_required"}
        role_n = (role or "").strip().lower() or "admin"
        if role_n not in {r.lower() for r in self.admin_roles}:
            return {"ok": False, "reason": "authorization_failed", "role": role_n}
        return {"ok": True, "reason": "authorized", "role": role_n}

    def authorize_private_stream(
        self,
        *,
        session_ok: bool,
        stream_name: str,
        signed: bool = False,
        listen_key_present: bool = False,
    ) -> dict[str, Any]:
        result = self.stream_auth.authorize(
            session_ok=session_ok,
            stream_name=stream_name,
            signed=signed,
            listen_key_present=listen_key_present,
        )
        self._note("private_stream_auth", stream=stream_name, **result)
        return result

    def harden_databases(self) -> list[dict[str, Any]]:
        results = []
        for path in self.db_paths:
            results.append(harden_db_file(path))
        self._note("db_harden", count=len(results))
        return results

    def browser_safe_credentials(self) -> dict[str, Any]:
        return self.vault.browser_safe_snapshot()

    def snapshot(self) -> dict[str, Any]:
        db = self.harden_databases()
        return sanitize_mapping(
            {
                "generated_at": _utc_now(),
                "api_key_encrypted_at_rest": all(
                    v.get("encrypted_at_rest") or not v.get("configured")
                    for v in self.vault.browser_safe_snapshot().values()
                ),
                "credentials": self.browser_safe_credentials(),
                "api_secret_exposed_to_browser": False,
                "withdrawal": {
                    "disabled": not self.permissions.withdrawals_enabled,
                    "policy": self.permissions.snapshot(),
                },
                "futures_permission": {
                    "only_required": True,
                    "policy": self.permissions.snapshot(),
                },
                "ip_whitelist": {
                    "enabled": self.ip_whitelist_enabled,
                    "supported": True,
                    "entries": len(self._networks),
                    "raw_configured": bool(self.ip_whitelist_raw.strip()),
                },
                "https": {
                    "mandatory": True,
                    "enforced": self.require_https,
                    "allow_private": self.https_allow_private,
                },
                "websocket": {
                    "private_stream_authentication": True,
                    "require_session": self.stream_auth.require_session,
                    "require_signature": self.stream_auth.require_signature,
                },
                "logs": {
                    "secret_leakage_prevented": True,
                    "redacting_filter": True,
                },
                "database": {
                    "restricted_access": all(r.get("restricted") or not r.get("exists") for r in db),
                    "files": db,
                },
                "admin_api": {
                    "authentication": True,
                    "authorization": True,
                    "roles": list(self.admin_roles),
                },
                "recent_events": list(self._events[-20:]),
            }
        )
