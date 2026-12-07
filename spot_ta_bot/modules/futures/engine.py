"""Futures entry engine — long/short from 15m+30m bias, Top-100 only, low leverage."""

from __future__ import annotations

import math
from typing import Any

from spot_ta_bot.market_data.binance_futures_public import BinanceFuturesPublicClient
from spot_ta_bot.modules.futures import client as fclient
from spot_ta_bot.modules.futures.config import FuturesConfig, load_futures_config, market_type_is_futures
from spot_ta_bot.modules.futures.universe import fetch_top100_usdtm_symbols
from spot_ta_bot.security import security_state


def _filters_for_symbol(symbol: str, info: dict[str, Any] | None = None) -> dict[str, float]:
    pub = BinanceFuturesPublicClient()
    info = info or pub.exchange_info()
    sym = symbol.replace("/", "").upper()
    step = 0.001
    min_qty = 0.001
    tick = 0.01
    for s in info.get("symbols") or []:
        if str(s.get("symbol") or "") != sym:
            continue
        for f in s.get("filters") or []:
            if f.get("filterType") == "LOT_SIZE":
                step = float(f.get("stepSize") or step)
                min_qty = float(f.get("minQty") or min_qty)
            if f.get("filterType") == "PRICE_FILTER":
                tick = float(f.get("tickSize") or tick)
        break
    return {"step": step, "min_qty": min_qty, "tick": tick}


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
) -> dict[str, Any]:
    """Place market entry + protective STOP/TP on USDT-M (Top-100 + score floor)."""
    cfg = cfg or load_futures_config()
    if not market_type_is_futures() or not cfg.enabled:
        return {"ok": False, "reason": "futures_mode_disabled"}
    sec = security_state()
    if not getattr(sec, "live_orders_allowed", False) and not dry_run:
        return {"ok": False, "reason": "live_orders_not_allowed", "security": getattr(sec, "reason", None)}

    if float(signal_score) < float(cfg.min_signal_score):
        return {"ok": False, "reason": f"score_below_floor:{cfg.min_signal_score}"}

    side = decide_side(direction_bias=direction_bias, confirmation_bias=confirmation_bias, cfg=cfg)
    if not side:
        return {
            "ok": False,
            "reason": "tf_not_aligned",
            "direction": direction_bias,
            "confirmation": confirmation_bias,
        }

    universe = fetch_top100_usdtm_symbols(cfg=cfg)
    allowed = {r["symbol"] for r in universe}
    sym = symbol.replace("/", "").upper()
    if sym not in allowed:
        return {"ok": False, "reason": "not_in_top100_universe", "symbol": sym}

    pub = BinanceFuturesPublicClient()
    if mark_price is None or mark_price <= 0:
        tickers = {t.get("symbol"): t for t in pub.ticker_24hr()}
        mark_price = float((tickers.get(sym) or {}).get("lastPrice") or 0)
    if mark_price <= 0:
        return {"ok": False, "reason": "mark_price_unavailable"}

    filt = _filters_for_symbol(sym)
    notional = float(cfg.max_position_usdt)
    qty = _round_step(notional / mark_price, filt["step"])
    if qty < filt["min_qty"]:
        return {"ok": False, "reason": "qty_below_min", "qty": qty, "min_qty": filt["min_qty"]}

    plan = {
        "symbol": sym,
        "side": side,
        "quantity": qty,
        "notional_usdt": round(qty * mark_price, 4),
        "leverage": cfg.default_leverage,
        "mark_price": mark_price,
        "stop_loss_pct": cfg.stop_loss_pct,
        "take_profit_pct": cfg.take_profit_pct,
        "direction_tf": cfg.direction_timeframe,
        "confirmation_tf": cfg.confirmation_timeframe,
        "signal_score": signal_score,
    }

    if dry_run:
        return {"ok": True, "dry_run": True, "plan": plan}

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

    sl_order = fclient.place_stop_market(symbol=sym, side=exit_side, stop_price=sl, quantity=qty)
    tp_order = fclient.place_take_profit_market(symbol=sym, side=exit_side, stop_price=tp, quantity=qty)

    return {
        "ok": True,
        "plan": plan,
        "prepare": prep,
        "entry": entry,
        "stop_loss": sl_order,
        "take_profit": tp_order,
        "sl_price": sl,
        "tp_price": tp,
    }
