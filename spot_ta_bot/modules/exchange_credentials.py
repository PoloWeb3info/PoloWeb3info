"""Encrypted Binance API credential store (Admin §3.3).

Security rules:
- Secrets encrypted at rest (Fernet).
- Full API secret is never returned after save.
- Credentials never appear in API responses / frontend payloads.
- Withdrawal permission is never requested or enabled by this module.
- Public market data does not require these credentials.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken


def _data_dir() -> Path:
    raw = os.getenv("EXCHANGE_CREDENTIALS_PATH") or os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
    return Path(raw).resolve().parent


def credentials_path() -> Path:
    override = os.getenv("EXCHANGE_CREDENTIALS_PATH")
    if override:
        return Path(override)
    return _data_dir() / "exchange_credentials.enc.json"


def _key_path() -> Path:
    return _data_dir() / "exchange_credentials.key"


def _fernet() -> Fernet:
    env_key = (os.getenv("EXCHANGE_CREDENTIALS_KEY") or "").strip()
    if env_key:
        try:
            return Fernet(env_key.encode("ascii"))
        except (ValueError, TypeError):
            digest = hashlib.sha256(env_key.encode("utf-8")).digest()
            return Fernet(base64.urlsafe_b64encode(digest))
    path = _key_path()
    if path.is_file():
        return Fernet(path.read_bytes().strip())
    key = Fernet.generate_key()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(key)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return Fernet(key)


def _encrypt(plain: str) -> str:
    return _fernet().encrypt(plain.encode("utf-8")).decode("ascii")


def _decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode("ascii")).decode("utf-8")


@dataclass
class ExchangeCredentialRecord:
    api_name: str = ""
    api_key_encrypted: str = ""
    api_secret_encrypted: str = ""
    api_key_hint: str = ""  # ****last4 only
    connected: bool = False
    connection_status: str = "disconnected"  # disconnected|connected|error|verifying
    last_successful_connection_ts: float | None = None
    permission_status: str = "unknown"
    permissions: dict[str, Any] = field(default_factory=dict)
    ip_restriction_status: str = "unknown"
    ip_restrictions: dict[str, Any] = field(default_factory=dict)
    last_api_error: str = ""
    withdraw_permission: bool = False  # always forced false in policy
    min_permissions_note: str = "enableReading + enableSpotAndMarginTrading only; enableWithdrawals forbidden"
    updated_at: float | None = None

    def has_secret(self) -> bool:
        return bool(self.api_secret_encrypted)

    def has_key(self) -> bool:
        return bool(self.api_key_encrypted)


def load_record() -> ExchangeCredentialRecord:
    path = credentials_path()
    if not path.is_file():
        return ExchangeCredentialRecord()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return ExchangeCredentialRecord(
            api_name=str(raw.get("api_name") or ""),
            api_key_encrypted=str(raw.get("api_key_encrypted") or ""),
            api_secret_encrypted=str(raw.get("api_secret_encrypted") or ""),
            api_key_hint=str(raw.get("api_key_hint") or ""),
            connected=bool(raw.get("connected")),
            connection_status=str(raw.get("connection_status") or "disconnected"),
            last_successful_connection_ts=raw.get("last_successful_connection_ts"),
            permission_status=str(raw.get("permission_status") or "unknown"),
            permissions=dict(raw.get("permissions") or {}),
            ip_restriction_status=str(raw.get("ip_restriction_status") or "unknown"),
            ip_restrictions=dict(raw.get("ip_restrictions") or {}),
            last_api_error=str(raw.get("last_api_error") or ""),
            withdraw_permission=False,
            min_permissions_note=str(
                raw.get("min_permissions_note")
                or "enableReading + enableSpotAndMarginTrading only; enableWithdrawals forbidden"
            ),
            updated_at=raw.get("updated_at"),
        )
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return ExchangeCredentialRecord()


def save_record(rec: ExchangeCredentialRecord) -> None:
    rec.withdraw_permission = False
    path = credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = asdict(rec)
    # belt-and-suspenders: never persist plaintext secret fields
    payload.pop("api_secret", None)
    payload.pop("api_key", None)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def public_view(rec: ExchangeCredentialRecord | None = None) -> dict[str, Any]:
    """Safe response for Admin UI — no secrets, no full keys."""
    rec = rec or load_record()
    return {
        "api_name": rec.api_name or None,
        "api_key_hint": rec.api_key_hint or None,
        "api_key_present": rec.has_key(),
        "api_secret_present": rec.has_secret(),
        "api_secret_display": "••••••••" if rec.has_secret() else None,
        "connection_status": rec.connection_status,
        "connected": rec.connected,
        "last_successful_connection": rec.last_successful_connection_ts,
        "permission_status": rec.permission_status,
        "permissions": {
            k: v
            for k, v in (rec.permissions or {}).items()
            if k
            not in {
                "apiKey",
                "api_key",
                "secret",
                "apiSecret",
            }
        },
        "ip_restriction_status": rec.ip_restriction_status,
        "ip_restrictions": rec.ip_restrictions,
        "last_api_error": rec.last_api_error or None,
        "withdraw_permission": False,
        "withdraw_permission_forbidden": True,
        "min_permissions_note": rec.min_permissions_note,
        "live_execution_note": "Live execution stays disabled until legal authorization is verified",
        "public_market_data_without_credentials": True,
        "updated_at": rec.updated_at,
    }


def _mask_key(api_key: str) -> str:
    key = api_key.strip()
    if len(key) < 8:
        return "****"
    return "****" + key[-4:]


def store_credentials(*, api_name: str, api_key: str, api_secret: str) -> ExchangeCredentialRecord:
    if not api_key.strip() or not api_secret.strip():
        raise ValueError("api_key_and_secret_required")
    rec = load_record()
    rec.api_name = (api_name or "Binance Spot").strip() or "Binance Spot"
    rec.api_key_encrypted = _encrypt(api_key.strip())
    rec.api_secret_encrypted = _encrypt(api_secret.strip())
    rec.api_key_hint = _mask_key(api_key)
    rec.updated_at = time.time()
    rec.last_api_error = ""
    rec.connection_status = "saved_not_verified"
    rec.connected = False
    rec.withdraw_permission = False
    save_record(rec)
    return rec


def clear_credentials() -> ExchangeCredentialRecord:
    rec = ExchangeCredentialRecord(
        connection_status="disconnected",
        connected=False,
        updated_at=time.time(),
        last_api_error="",
    )
    save_record(rec)
    return rec


def rotate_credentials(*, api_key: str, api_secret: str, api_name: str | None = None) -> ExchangeCredentialRecord:
    rec = load_record()
    name = api_name if api_name is not None else rec.api_name
    return store_credentials(api_name=name or "Binance Spot", api_key=api_key, api_secret=api_secret)


def _get_plain_credentials() -> tuple[str, str] | None:
    rec = load_record()
    if not rec.has_key() or not rec.has_secret():
        # fall back to env for ops, but never expose them
        key = (os.getenv("BINANCE_API_KEY") or "").strip()
        secret = (os.getenv("BINANCE_API_SECRET") or "").strip()
        if key and secret:
            return key, secret
        return None
    try:
        return _decrypt(rec.api_key_encrypted), _decrypt(rec.api_secret_encrypted)
    except (InvalidToken, ValueError, TypeError):
        return None


def credentials_present() -> bool:
    rec = load_record()
    if rec.has_key() and rec.has_secret():
        return True
    return bool((os.getenv("BINANCE_API_KEY") or "").strip() and (os.getenv("BINANCE_API_SECRET") or "").strip())


def _signed_get(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    creds = _get_plain_credentials()
    if not creds:
        raise RuntimeError("credentials_missing")
    api_key, api_secret = creds
    q = dict(params or {})
    q["timestamp"] = int(time.time() * 1000)
    query = urllib.parse.urlencode(q)
    sig = hmac.new(api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
    url = f"https://api.binance.com{path}?{query}&signature={sig}"
    req = urllib.request.Request(
        url,
        headers={"X-MBX-APIKEY": api_key, "User-Agent": "spot-ta-bot/exchange-api"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = resp.read().decode("utf-8")
            return json.loads(body)
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"http_{exc.code}:{err_body[:300]}") from exc
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(str(exc)[:300]) from exc


def _sanitize_permissions(raw: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "ipRestrict",
        "createTime",
        "enableReading",
        "enableSpotAndMarginTrading",
        "enableWithdrawals",
        "enableInternalTransfer",
        "permitsUniversalTransfer",
        "enableVanillaOptions",
        "enableFutures",
        "enableMargin",
    }
    out = {k: raw.get(k) for k in allowed if k in raw}
    # Force policy view
    out["enableWithdrawals"] = False
    out["policy_withdrawals_forbidden"] = True
    return out


def verify_connection() -> dict[str, Any]:
    """Verify signed API connectivity + permission / IP restriction status."""
    rec = load_record()
    if not credentials_present():
        rec.connection_status = "error"
        rec.connected = False
        rec.last_api_error = "credentials_missing"
        save_record(rec)
        return {"ok": False, "error": "credentials_missing", "view": public_view(rec)}

    try:
        # Lightweight signed ping
        _signed_get("/api/v3/account", {"recvWindow": 5000})
        # Permissions / IP restrictions (sapi)
        try:
            restrictions = _signed_get("/sapi/v1/account/apiRestrictions", {"recvWindow": 5000})
        except RuntimeError as exc:
            # Some keys/regions may block sapi; treat account ping success as connected
            restrictions = {"note": f"apiRestrictions_unavailable:{exc}"}

        perms = _sanitize_permissions(restrictions if isinstance(restrictions, dict) else {})
        withdraw_enabled = bool(
            (restrictions or {}).get("enableWithdrawals")
        ) if isinstance(restrictions, dict) else False
        if withdraw_enabled:
            # Do not keep using a withdraw-enabled key for trading automation
            rec.connection_status = "error"
            rec.connected = False
            rec.permission_status = "withdraw_enabled_forbidden"
            rec.permissions = perms
            rec.last_api_error = "api_key_has_withdraw_permission_rejected"
            rec.ip_restriction_status = (
                "enabled" if (restrictions or {}).get("ipRestrict") else "disabled_or_unknown"
            )
            save_record(rec)
            return {
                "ok": False,
                "error": "withdraw_permission_must_be_disabled_on_api_key",
                "view": public_view(rec),
            }

        rec.connected = True
        rec.connection_status = "connected"
        rec.last_successful_connection_ts = time.time()
        rec.last_api_error = ""
        rec.permissions = perms
        reading = bool(perms.get("enableReading", True))
        spot = bool(perms.get("enableSpotAndMarginTrading", False))
        if reading and spot:
            rec.permission_status = "ok_min_spot_read_trade"
        elif reading:
            rec.permission_status = "read_only"
        else:
            rec.permission_status = "limited_or_unknown"
        if isinstance(restrictions, dict) and "ipRestrict" in restrictions:
            rec.ip_restriction_status = "enabled" if restrictions.get("ipRestrict") else "disabled"
            rec.ip_restrictions = {
                "ipRestrict": bool(restrictions.get("ipRestrict")),
                "recommendation": "enable IP restriction on Binance API key management",
            }
        else:
            rec.ip_restriction_status = "unknown"
            rec.ip_restrictions = {"recommendation": "enable IP restriction where supported"}
        rec.updated_at = time.time()
        save_record(rec)
        return {"ok": True, "view": public_view(rec)}
    except RuntimeError as exc:
        rec.connected = False
        rec.connection_status = "error"
        rec.last_api_error = str(exc)[:400]
        rec.updated_at = time.time()
        save_record(rec)
        return {"ok": False, "error": "verify_failed", "view": public_view(rec)}


def test_account_access() -> dict[str, Any]:
    """Test private spot account access; includes USDT live balances for Admin overview."""
    snap = fetch_live_spot_balances(force=True)
    if not snap.get("ok"):
        return {
            "ok": False,
            "error": snap.get("error") or "account_access_failed",
            "view": public_view(),
        }
    return {
        "ok": True,
        "account_access": True,
        "can_trade": snap.get("can_trade"),
        "can_withdraw": False,  # policy: never treat withdraw as allowed
        "account_type": snap.get("account_type"),
        "non_zero_asset_count": snap.get("non_zero_asset_count"),
        "usdt_free": snap.get("usdt_free"),
        "usdt_locked": snap.get("usdt_locked"),
        "usdt_total": snap.get("usdt_total"),
        "assets": snap.get("assets"),
        "view": public_view(),
        "balance_source": "binance_live",
        "note": "Live spot balances for dashboard; live order placement remains legally gated",
    }


_LIVE_BAL_CACHE: dict[str, Any] = {"ts": 0.0, "payload": None}
_LIVE_BAL_TTL_SEC = float(os.getenv("LIVE_BALANCE_CACHE_SEC") or 12)


def fetch_live_spot_balances(
    *,
    force: bool = False,
    quote_asset: str = "USDT",
    base_asset: str | None = None,
) -> dict[str, Any]:
    """Signed Binance spot account balances for Admin live overview (read-only).

    Does not enable live order placement. Short TTL cache avoids rate-limit on panel refresh.
    """
    now = time.time()
    cached = _LIVE_BAL_CACHE.get("payload")
    if (
        not force
        and isinstance(cached, dict)
        and cached.get("ok")
        and (now - float(_LIVE_BAL_CACHE.get("ts") or 0)) < _LIVE_BAL_TTL_SEC
    ):
        return dict(cached)

    if not credentials_present():
        out = {
            "ok": False,
            "error": "credentials_missing",
            "balance_source": "none",
            "live_orders_not_implied": True,
        }
        _LIVE_BAL_CACHE["ts"] = now
        _LIVE_BAL_CACHE["payload"] = out
        return dict(out)

    try:
        acct = _signed_get("/api/v3/account", {"recvWindow": 5000})
        balances = acct.get("balances") if isinstance(acct, dict) else []
        by_asset: dict[str, dict[str, float]] = {}
        non_zero = 0
        assets: list[dict[str, Any]] = []
        if isinstance(balances, list):
            for b in balances:
                asset = str(b.get("asset") or "").upper()
                if not asset:
                    continue
                try:
                    free = float(b.get("free") or 0)
                    locked = float(b.get("locked") or 0)
                except (TypeError, ValueError):
                    continue
                total = free + locked
                if total <= 0:
                    continue
                non_zero += 1
                by_asset[asset] = {"free": free, "locked": locked, "total": total}
                assets.append(
                    {
                        "asset": asset,
                        "free": round(free, 8),
                        "locked": round(locked, 8),
                        "total": round(total, 8),
                    }
                )
        assets.sort(key=lambda r: r["total"], reverse=True)
        quote = quote_asset.upper()
        q = by_asset.get(quote) or {"free": 0.0, "locked": 0.0, "total": 0.0}
        base_info = None
        if base_asset:
            base_info = by_asset.get(base_asset.upper())

        rec = load_record()
        rec.connected = True
        rec.connection_status = "connected"
        rec.last_successful_connection_ts = now
        rec.last_api_error = ""
        rec.updated_at = now
        save_record(rec)

        out = {
            "ok": True,
            "balance_source": "binance_live",
            "live_orders_not_implied": True,
            "fetched_at": now,
            "account_type": acct.get("accountType") if isinstance(acct, dict) else None,
            "can_trade": bool(acct.get("canTrade")) if isinstance(acct, dict) else None,
            "non_zero_asset_count": non_zero,
            "quote_asset": quote,
            "usdt_free": round(float(q["free"]), 8) if quote == "USDT" else round(float(q["free"]), 8),
            "usdt_locked": round(float(q["locked"]), 8),
            "usdt_total": round(float(q["total"]), 8),
            "quote_free": round(float(q["free"]), 8),
            "quote_locked": round(float(q["locked"]), 8),
            "quote_total": round(float(q["total"]), 8),
            "base_asset": (base_asset.upper() if base_asset else None),
            "base_free": round(float(base_info["free"]), 8) if base_info else 0.0,
            "base_locked": round(float(base_info["locked"]), 8) if base_info else 0.0,
            "base_total": round(float(base_info["total"]), 8) if base_info else 0.0,
            "assets": assets[:25],
            "view": public_view(rec),
        }
        _LIVE_BAL_CACHE["ts"] = now
        _LIVE_BAL_CACHE["payload"] = out
        return dict(out)
    except RuntimeError as exc:
        rec = load_record()
        rec.connected = False
        rec.connection_status = "error"
        rec.last_api_error = str(exc)[:400]
        rec.updated_at = time.time()
        save_record(rec)
        out = {
            "ok": False,
            "error": str(exc)[:400],
            "balance_source": "binance_live",
            "live_orders_not_implied": True,
            "view": public_view(rec),
        }
        _LIVE_BAL_CACHE["ts"] = now
        _LIVE_BAL_CACHE["payload"] = out
        return dict(out)
