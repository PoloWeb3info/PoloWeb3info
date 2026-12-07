"""API security + live-trading legal gate (PRD §2 #13, #15)."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class SecurityState:
    live_trading_enabled_flag: bool
    legal_requirements_verified: bool
    live_orders_allowed: bool
    reason: str
    api_key_present: bool
    api_secret_present: bool
    withdraw_permission_forbidden: bool


def security_state() -> SecurityState:
    """Live spot orders stay blocked until legal verification is satisfied.

    PRD §2 #15: Live trading must remain disabled until applicable legal
    requirements are independently verified and satisfied.

    PRD §14 Mode 3:
    - Disabled by default (LIVE_TRADING_ENABLED defaults false).
    - Requires separate legal/compliance approval (LEGAL_REQUIREMENTS_VERIFIED).
    - Requires explicit authorized configuration change (env flags + PRD2_ALLOW_LIVE_UNLOCK).
    - Never enabled automatically after restart (no durable auto-promote; each boot
      re-reads env and keeps live blocked unless all gates remain explicitly set).
    """
    live_flag = _bool("LIVE_TRADING_ENABLED", False)
    legal = _bool("LEGAL_REQUIREMENTS_VERIFIED", False)
    env_key = bool((os.getenv("BINANCE_API_KEY") or "").strip())
    env_secret = bool((os.getenv("BINANCE_API_SECRET") or "").strip())
    try:
        from spot_ta_bot.modules.exchange_credentials import credentials_present, load_record

        stored = credentials_present()
        rec = load_record()
        key = env_key or rec.has_key()
        secret = env_secret or rec.has_secret()
    except Exception:  # noqa: BLE001
        key, secret = env_key, env_secret
    # §2 hard rule: even if flags flip, refuse live orders in this product stage
    # until a later PRD step explicitly authorizes unlocking.
    stage_lock = _bool("PRD2_ALLOW_LIVE_UNLOCK", False)
    if not legal:
        reason = "legal_requirements_not_verified"
        allowed = False
    elif not live_flag:
        reason = "live_trading_flag_off"
        allowed = False
    elif not stage_lock:
        reason = "prd2_live_stage_locked"
        allowed = False
    elif not (key and secret):
        reason = "api_keys_missing"
        allowed = False
    else:
        reason = "authorized"
        allowed = True
    return SecurityState(
        live_trading_enabled_flag=live_flag,
        legal_requirements_verified=legal,
        live_orders_allowed=allowed,
        reason=reason,
        api_key_present=key,
        api_secret_present=secret,
        withdraw_permission_forbidden=True,  # policy: never request withdraw scope
    )


def live_execution_authorized() -> tuple[bool, str]:
    """Whether live order placement is authorized for the active market.

    Spot path uses LIVE_TRADING_ENABLED (+ legal/stage). Futures path uses
    FUTURES_LIVE_ENABLED via futures_live_gate and keeps spot LIVE off — so
    mandatory §9.2 must not require the spot flag when futures is armed.
    """
    raw = (os.getenv("MARKET_TYPE") or os.getenv("TRADE_MARKET") or "futures").strip().lower()
    if raw in {"futures", "usdtm", "perp", "perpetual", "fapi"}:
        try:
            from spot_ta_bot.modules.futures.engine import futures_live_gate

            gate = futures_live_gate()
            if bool(gate.get("allowed")):
                return True, str(gate.get("reason") or "futures_authorized")
            return False, str(gate.get("reason") or "futures_live_disabled")
        except Exception as exc:  # noqa: BLE001
            return False, f"futures_gate_error:{exc}"
    sec = security_state()
    return bool(sec.live_orders_allowed), str(sec.reason)
