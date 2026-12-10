"""Spot trade-frequency surge — free Binance spot aggTrades → Futures confirm.

Normal tape is quiet (~1–5 trades/sec). Breakouts print much denser
(~20–100+/sec). When current trades/sec ≥ ``surge_mult`` × recent baseline,
that is a positive confirmation for the Futures signal (never places alone).
"""

from __future__ import annotations

from typing import Any


DEFAULT_CURRENT_SEC = 3.0
DEFAULT_BASELINE_SEC = 30.0
DEFAULT_SURGE_MULT = 3.0
# Floor so a dead baseline (0.01 tps) does not make every tick a "surge"
MIN_BASELINE_TPS = 0.5


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _trade_ts_ms(t: dict[str, Any]) -> int:
    for k in ("T", "time", "timestamp", "E"):
        if t.get(k) is not None:
            try:
                return int(t[k])
            except (TypeError, ValueError):
                continue
    return 0


def analyze_spot_trade_frequency(
    trades: list[dict[str, Any]] | None,
    *,
    symbol: str | None = None,
    current_window_sec: float = DEFAULT_CURRENT_SEC,
    baseline_window_sec: float = DEFAULT_BASELINE_SEC,
    surge_mult: float = DEFAULT_SURGE_MULT,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Compare recent spot trade density vs prior baseline.

    Returns surge flag when current_tps >= surge_mult × baseline_tps.
    """
    trades = list(trades or [])
    cur_w = max(1.0, float(current_window_sec))
    base_w = max(cur_w, float(baseline_window_sec))
    mult = max(1.5, float(surge_mult))

    if len(trades) < 5:
        return {
            "ok": False,
            "status": "insufficient_trades",
            "symbol": (symbol or "").upper() or None,
            "source": "spot_aggTrades",
            "surge": False,
            "surge_mult_required": mult,
            "rule": "spot_trade_freq_3x_baseline_confirms_futures_breakout",
            "places_alone": False,
        }

    stamped = [( _trade_ts_ms(t), t) for t in trades]
    stamped = [(ts, t) for ts, t in stamped if ts > 0]
    if not stamped:
        return {
            "ok": False,
            "status": "missing_timestamps",
            "symbol": (symbol or "").upper() or None,
            "source": "spot_aggTrades",
            "surge": False,
            "surge_mult_required": mult,
            "rule": "spot_trade_freq_3x_baseline_confirms_futures_breakout",
            "places_alone": False,
        }

    stamped.sort(key=lambda x: x[0])
    latest = stamped[-1][0]
    now = int(now_ms) if now_ms is not None else latest
    cur_start = now - int(cur_w * 1000)
    base_start = now - int((base_w + cur_w) * 1000)
    base_end = cur_start

    current = [t for ts, t in stamped if cur_start <= ts <= now]
    baseline = [t for ts, t in stamped if base_start <= ts < base_end]

    current_tps = len(current) / cur_w
    baseline_tps = len(baseline) / base_w
    baseline_for_ratio = max(baseline_tps, MIN_BASELINE_TPS)
    ratio = current_tps / baseline_for_ratio if baseline_for_ratio > 0 else 0.0
    surge = bool(current_tps >= mult * baseline_for_ratio and len(current) >= 6)

    buy_qty = 0.0
    sell_qty = 0.0
    for t in current:
        qty = _f(t.get("q") or t.get("qty"))
        # Spot aggTrade: m=true → buyer is maker → seller aggressive
        if bool(t.get("m")):
            sell_qty += qty
        else:
            buy_qty += qty
    if buy_qty > sell_qty * 1.05:
        aggressor = "buyers"
    elif sell_qty > buy_qty * 1.05:
        aggressor = "sellers"
    else:
        aggressor = "mixed"

    return {
        "ok": True,
        "status": "ok",
        "symbol": (symbol or "").upper() or None,
        "source": "spot_aggTrades",
        "current_window_sec": cur_w,
        "baseline_window_sec": base_w,
        "current_trade_count": len(current),
        "baseline_trade_count": len(baseline),
        "current_tps": round(current_tps, 3),
        "baseline_tps": round(baseline_tps, 3),
        "ratio": round(ratio, 3),
        "surge_mult_required": mult,
        "surge": surge,
        "aggressor": aggressor,
        "buy_qty": round(buy_qty, 6),
        "sell_qty": round(sell_qty, 6),
        "sample_trades": len(stamped),
        "rule": "spot_trade_freq_3x_baseline_confirms_futures_breakout",
        "places_alone": False,
        "meaning": (
            "Spot tape denser than ~3× recent baseline → breakout activity "
            "confirm for Futures signal"
        ),
    }
