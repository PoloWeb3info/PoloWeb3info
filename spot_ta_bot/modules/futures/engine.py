"""Futures entry engine — long/short from 15m+30m bias, Top-100 only, low leverage."""

from __future__ import annotations

import math
import os
from typing import Any

from spot_ta_bot.market_data.binance_futures_public import BinanceFuturesPublicClient
from spot_ta_bot.modules.futures import client as fclient
from spot_ta_bot.modules.futures.config import FuturesConfig, load_futures_config, market_type_is_futures
from spot_ta_bot.modules.futures.signals import evaluate_futures_signal
from spot_ta_bot.modules.futures.universe import check_symbol_in_top100


def _bool_env(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def futures_live_gate(cfg: FuturesConfig | None = None) -> dict[str, Any]:
    """Arm check for USDT-M live orders — independent of spot LIVE_TRADING_ENABLED.

    Spot LIVE_TRADING_ENABLED stays false so spot cannot re-enter. Futures live
    requires FUTURES_LIVE_ENABLED plus legal/stage/credential gates.
    """
    cfg = cfg or load_futures_config()
    if not market_type_is_futures() or not cfg.enabled:
        return {"allowed": False, "reason": "futures_mode_disabled"}
    if not bool(cfg.futures_live_enabled):
        return {
            "allowed": False,
            "reason": "futures_live_disabled",
            "hint": "Keep FUTURES_LIVE_ENABLED=0 until spot→futures USDT transfer + explicit arm",
        }
    if not _bool_env("LEGAL_REQUIREMENTS_VERIFIED", False):
        return {"allowed": False, "reason": "legal_requirements_not_verified"}
    if not _bool_env("PRD2_ALLOW_LIVE_UNLOCK", False):
        return {"allowed": False, "reason": "prd2_live_stage_locked"}
    # Spot flag must remain off during futures migration.
    if _bool_env("LIVE_TRADING_ENABLED", False):
        return {
            "allowed": False,
            "reason": "spot_live_flag_still_on",
            "hint": "Set LIVE_TRADING_ENABLED=false; futures uses FUTURES_LIVE_ENABLED only",
        }
    try:
        from spot_ta_bot.modules.exchange_credentials import credentials_present

        if not credentials_present() and not (
            (os.getenv("BINANCE_API_KEY") or "").strip() and (os.getenv("BINANCE_API_SECRET") or "").strip()
        ):
            return {"allowed": False, "reason": "api_keys_missing"}
    except Exception:  # noqa: BLE001
        if not ((os.getenv("BINANCE_API_KEY") or "").strip() and (os.getenv("BINANCE_API_SECRET") or "").strip()):
            return {"allowed": False, "reason": "api_keys_missing"}
    return {"allowed": True, "reason": "authorized"}


def futures_wallet_status() -> dict[str, Any]:
    """Read-only fapi wallet snapshot + transfer hint (no transfers performed)."""
    cfg = load_futures_config()
    out: dict[str, Any] = {
        "ok": True,
        "market_type": "futures" if market_type_is_futures() else "spot",
        "futures_live_enabled": bool(cfg.futures_live_enabled),
        "spot_live_trading_enabled": _bool_env("LIVE_TRADING_ENABLED", False),
        "gate": futures_live_gate(cfg),
        "max_position_usdt": cfg.max_position_usdt,
        "default_leverage": cfg.default_leverage,
        "transfer_hint": (
            "Transfer USDT Spot→Futures in Binance UI (or enable API Internal Transfer). "
            "sapi transfer needs key permission; -1002 = not authorized. Spot LIVE must stay false."
        ),
    }
    try:
        avail = float(fclient.futures_balance_usdt())
        out["futures_usdt_available"] = avail
        out["approx_max_notional_usdt"] = round(avail * float(cfg.default_leverage) * 0.85, 4)
    except Exception as exc:  # noqa: BLE001
        out["ok"] = False
        out["futures_balance_error"] = str(exc)[:300]
    return out


def _filters_for_symbol(symbol: str, info: dict[str, Any] | None = None) -> dict[str, float]:
    pub = BinanceFuturesPublicClient()
    info = info or pub.exchange_info()
    sym = symbol.replace("/", "").upper()
    step = 0.001
    min_qty = 0.001
    tick = 0.01
    min_notional = 5.0
    for s in info.get("symbols") or []:
        if str(s.get("symbol") or "") != sym:
            continue
        for f in s.get("filters") or []:
            if f.get("filterType") == "LOT_SIZE":
                step = float(f.get("stepSize") or step)
                min_qty = float(f.get("minQty") or min_qty)
            if f.get("filterType") == "PRICE_FILTER":
                tick = float(f.get("tickSize") or tick)
            if f.get("filterType") == "MIN_NOTIONAL":
                min_notional = float(f.get("notional") or min_notional)
        break
    return {"step": step, "min_qty": min_qty, "tick": tick, "min_notional": min_notional}


def _round_step(qty: float, step: float) -> float:
    if step <= 0:
        return qty
    precision = max(0, int(round(-math.log10(step))) if step < 1 else 0)
    floored = math.floor(qty / step) * step
    return float(f"{floored:.{precision}f}")


def _round_price(price: float, tick: float) -> float:
    if tick <= 0:
        return price
    precision = max(0, int(round(-math.log10(tick))) if tick < 1 else 0)
    floored = math.floor(price / tick) * tick
    return float(f"{floored:.{precision}f}")


def decide_side(*, direction_bias: str, confirmation_bias: str, cfg: FuturesConfig) -> str | None:
    """Return BUY (long) / SELL (short) when 15m+30m agree; else None."""
    d = (direction_bias or "").lower()
    c = (confirmation_bias or "").lower()
    if d == "bullish" and c == "bullish" and cfg.allow_long:
        return "BUY"
    if d == "bearish" and c == "bearish" and cfg.allow_short:
        return "SELL"
    return None


def open_futures_position(
    *,
    symbol: str,
    direction_bias: str,
    confirmation_bias: str,
    signal_score: float,
    mark_price: float | None = None,
    cfg: FuturesConfig | None = None,
    dry_run: bool = False,
    direction: dict[str, Any] | None = None,
    confirmation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Place market entry + protective STOP/TP on USDT-M (Top-100 + score floor).

    When FUTURES_LIVE_ENABLED is off, returns a dry plan (ok=True, executed=False).
    Never places real orders unless futures_live_gate allows.
    """
    cfg = cfg or load_futures_config()
    if not market_type_is_futures() or not cfg.enabled:
        return {"ok": False, "executed": False, "reason": "futures_mode_disabled"}

    gate = futures_live_gate(cfg)
    force_dry = dry_run or not bool(gate.get("allowed"))

    direction_block = direction if isinstance(direction, dict) else {"bias": direction_bias}
    confirmation_block = confirmation if isinstance(confirmation, dict) else {"bias": confirmation_bias}
    if "bias" not in direction_block:
        direction_block = {**direction_block, "bias": direction_bias}
    if "bias" not in confirmation_block:
        confirmation_block = {**confirmation_block, "bias": confirmation_bias}

    sig = evaluate_futures_signal(
        direction=direction_block,
        confirmation=confirmation_block,
        signal_score=float(signal_score),
        min_score=float(cfg.min_signal_score),
        allow_long=bool(cfg.allow_long),
        allow_short=bool(cfg.allow_short),
        min_volume_ratio=float(getattr(cfg, "min_volume_ratio", 1.5) or 1.5),
        require_volume_spike=bool(getattr(cfg, "require_volume_spike", False)),
        require_rsi_ema=bool(getattr(cfg, "require_rsi_ema", False)),
    )
    if not sig.get("ok"):
        return {
            "ok": False,
            "executed": False,
            "reason": sig.get("reason"),
            "signal": sig,
            "filters_failed": sig.get("filters_failed"),
            "gate": gate,
        }
    side = str(sig.get("side") or "")
    if side not in {"BUY", "SELL"}:
        return {
            "ok": False,
            "executed": False,
            "reason": "tf_not_aligned",
            "direction": direction_bias,
            "confirmation": confirmation_bias,
            "signal": sig,
            "gate": gate,
        }

    sym = symbol.replace("/", "").upper()
    uni = check_symbol_in_top100(sym, cfg=cfg)
    if not uni.get("ok"):
        return {
            "ok": False,
            "executed": False,
            "reason": uni.get("reason") or "not_in_top100_universe",
            "symbol": sym,
            "universe": uni,
            "gate": gate,
        }

    pub = BinanceFuturesPublicClient()
    if mark_price is None or mark_price <= 0:
        tickers = {t.get("symbol"): t for t in pub.ticker_24hr()}
        mark_price = float((tickers.get(sym) or {}).get("lastPrice") or 0)
    if mark_price <= 0:
        return {"ok": False, "executed": False, "reason": "mark_price_unavailable", "gate": gate}

    filt = _filters_for_symbol(sym)
    min_notional = float(filt.get("min_notional") or 5.0)
    notional = float(cfg.max_position_usdt)
    if notional < min_notional:
        # Raw $3 notional fails most pairs; bump to exchange floor when margin×lev still short.
        notional = min_notional
    # Margin required ≈ notional / leverage; leave 15% buffer for fees/funding.
    avail = None
    try:
        avail = float(fclient.futures_balance_usdt())
    except Exception as exc:  # noqa: BLE001
        if not force_dry:
            return {
                "ok": False,
                "executed": False,
                "reason": f"futures_balance_error:{exc}",
                "gate": gate,
            }
    if avail is not None:
        max_notional = max(0.0, avail * float(cfg.default_leverage) * 0.85)
        if max_notional < min_notional and not force_dry:
            return {
                "ok": False,
                "executed": False,
                "reason": "insufficient_futures_usdt",
                "available_usdt": avail,
                "min_notional": min_notional,
                "hint": (
                    "Transfer USDT Spot→Futures via Binance UI, or enable Internal Transfer on the API key "
                    "(sapi -1002 = not authorized). Do not enable spot LIVE_TRADING_ENABLED."
                ),
                "gate": gate,
            }
        if max_notional >= min_notional:
            notional = min(notional, max_notional)
    qty = _round_step(notional / mark_price, filt["step"])
    filled_notional = qty * mark_price
    if qty < filt["min_qty"] or filled_notional + 1e-9 < min_notional:
        return {
            "ok": False,
            "executed": False,
            "reason": "below_exchange_min_notional",
            "qty": qty,
            "min_qty": filt["min_qty"],
            "notional": round(filled_notional, 4),
            "min_notional": min_notional,
            "hint": "Binance rejects orders under symbol MIN_NOTIONAL (often $5; BTC/ETH higher)",
            "gate": gate,
        }

    plan = {
        "symbol": sym,
        "side": side,
        "quantity": qty,
        "notional_usdt": round(filled_notional, 4),
        "margin_usdt": round(filled_notional / float(cfg.default_leverage), 4),
        "leverage": cfg.default_leverage,
        "mark_price": mark_price,
        "available_futures_usdt": avail,
        "min_notional": min_notional,
        "stop_loss_pct": cfg.stop_loss_pct,
        "take_profit_pct": cfg.take_profit_pct,
        "direction_tf": cfg.direction_timeframe,
        "confirmation_tf": cfg.confirmation_timeframe,
        "signal_score": signal_score,
        "futures_live_enabled": bool(cfg.futures_live_enabled),
        "signal": sig,
    }

    if force_dry:
        return {
            "ok": True,
            "dry_run": True,
            "executed": False,
            "plan": plan,
            "gate": gate,
            "reason": None if gate.get("allowed") else gate.get("reason"),
        }

    prep = fclient.prepare_symbol(sym, cfg)
    entry = fclient.place_market_order(symbol=sym, side=side, quantity=qty)

    # Protective exits: opposite side reduce-only
    exit_side = "SELL" if side == "BUY" else "BUY"
    if side == "BUY":
        sl = _round_price(mark_price * (1 - cfg.stop_loss_pct / 100.0), filt["tick"])
        tp = _round_price(mark_price * (1 + cfg.take_profit_pct / 100.0), filt["tick"])
    else:
        sl = _round_price(mark_price * (1 + cfg.stop_loss_pct / 100.0), filt["tick"])
        tp = _round_price(mark_price * (1 - cfg.take_profit_pct / 100.0), filt["tick"])

    # Conditional SL/TP must use Algo Order API (/fapi/v1/algoOrder) — classic
    # /fapi/v1/order returns -4120 for STOP_MARKET / TAKE_PROFIT_MARKET.
    protection_errors: list[str] = []
    try:
        sl_order = fclient.place_stop_market(symbol=sym, side=exit_side, stop_price=sl, quantity=qty)
    except Exception as exc:  # noqa: BLE001
        sl_order = {"ok": False, "error": str(exc)[:400]}
        protection_errors.append(f"stop_loss:{exc}")
    try:
        tp_order = fclient.place_take_profit_market(symbol=sym, side=exit_side, stop_price=tp, quantity=qty)
    except Exception as exc:  # noqa: BLE001
        tp_order = {"ok": False, "error": str(exc)[:400]}
        protection_errors.append(f"take_profit:{exc}")

    return {
        "ok": not protection_errors,
        "executed": True,
        "dry_run": False,
        "plan": plan,
        "gate": gate,
        "prepare": prep,
        "entry": entry,
        "stop_loss": sl_order,
        "take_profit": tp_order,
        "sl_price": sl,
        "tp_price": tp,
        "protection_ok": not protection_errors,
        "protection_errors": protection_errors or None,
        "reason": ("protection_failed:" + ",".join(protection_errors[:2])) if protection_errors else None,
        "hint": (
            "Entry filled; conditional SL/TP use Algo Order API. "
            "If protection_failed, check Futures wallet USDT + algoOrder permission."
            if protection_errors
            else None
        ),
    }
