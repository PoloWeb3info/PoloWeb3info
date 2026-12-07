"""Futures signal confluence — researched MTF + EMA/RSI/volume pattern (no profit promise).

Public bot / quant writeups converge on the same skeleton (not a guarantee of edge):
- Multi-timeframe agreement (here: 30m direction + 15m confirmation)
- EMA trend alignment on the entry TF
- RSI in a tradeable band (avoid chase / dump extremes)
- Volume ≥ ~1.5× average (breakout participation)
- Fixed or ATR-style SL/TP with ≥1:1.5 reward target (wired in engine)

Sources reviewed for pattern shape (educational; not endorsements):
- FMZ multi-timeframe EMA/RSI/volume confluence strategies
- StockSharp / open crypto bots: EMA cross + RSI + volume ×1.5 + ATR exits
- Small-account futures guides: fee-aware sizing, hard stops before liquidation
"""

from __future__ import annotations

from typing import Any


def _tf_vals(block: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(block, dict):
        return {}
    # analyze_timeframe nests indicators.values; bias helpers may put rsi on the bias dict.
    ind = block.get("indicators") if isinstance(block.get("indicators"), dict) else {}
    vals = ind.get("values") if isinstance(ind.get("values"), dict) else {}
    out = dict(vals)
    for k in ("rsi", "ema_trend", "ema_crossover_bullish", "volume_ratio", "volume_breakout", "adx_regime"):
        if block.get(k) is not None and k not in out:
            out[k] = block.get(k)
    # volume ratio aliases used across indicator packs
    if "volume_ratio" not in out:
        for key in ("vol_ratio", "volume_vs_ma", "volume_breakout_ratio"):
            if out.get(key) is not None:
                out["volume_ratio"] = out.get(key)
                break
    return out


def evaluate_futures_signal(
    *,
    direction: dict[str, Any] | None,
    confirmation: dict[str, Any] | None,
    signal_score: float,
    min_score: float = 80.0,
    allow_long: bool = True,
    allow_short: bool = True,
    rsi_long_min: float = 40.0,
    rsi_long_max: float = 68.0,
    rsi_short_min: float = 32.0,
    rsi_short_max: float = 60.0,
    min_volume_ratio: float = 1.5,
    require_volume_spike: bool = False,
    require_rsi_ema: bool = False,
) -> dict[str, Any]:
    """Return side BUY/SELL or None with reject reasons (best-practice futures filter).

    Volume / RSI / EMA are soft hints by default so score≥80 + MTF agree can place.
    Set require_* flags to hard-reject.
    """
    d_bias = str((direction or {}).get("bias") or "").lower()
    c_bias = str((confirmation or {}).get("bias") or "").lower()
    d_vals = _tf_vals(direction)
    c_vals = _tf_vals(confirmation)
    reasons: list[str] = []
    # Prefer confirmation (15m) RSI/volume for entry; fall back to direction TF.
    rsi = c_vals.get("rsi")
    if rsi is None:
        rsi = d_vals.get("rsi")
    vol_ratio = c_vals.get("volume_ratio")
    if vol_ratio is None:
        vol_ratio = d_vals.get("volume_ratio")
    ema_trend = (c_vals.get("ema_trend") or d_vals.get("ema_trend") or "").lower()
    ema_bull = bool(c_vals.get("ema_crossover_bullish") or d_vals.get("ema_crossover_bullish")) or ema_trend == "bullish"
    ema_bear = ema_trend == "bearish" or (
        c_vals.get("ema_9") is not None
        and c_vals.get("ema_20") is not None
        and float(c_vals["ema_9"]) < float(c_vals["ema_20"])
    )

    if float(signal_score) < float(min_score):
        return {
            "ok": False,
            "side": None,
            "reason": f"score_below_floor:{min_score}",
            "signal_score": signal_score,
        }

    if d_bias != c_bias or d_bias not in {"bullish", "bearish"}:
        return {
            "ok": False,
            "side": None,
            "reason": "tf_not_aligned",
            "direction": d_bias,
            "confirmation": c_bias,
        }

    soft_notes: list[str] = []
    side: str | None = None
    if d_bias == "bullish" and allow_long:
        side = "BUY"
        if rsi is not None and not (rsi_long_min <= float(rsi) <= rsi_long_max):
            msg = f"rsi_out_of_long_band:{rsi}"
            (reasons if require_rsi_ema else soft_notes).append(msg)
        if not ema_bull and ema_trend and ema_trend != "bullish":
            msg = "ema_not_bullish"
            (reasons if require_rsi_ema else soft_notes).append(msg)
    elif d_bias == "bearish" and allow_short:
        side = "SELL"
        if rsi is not None and not (rsi_short_min <= float(rsi) <= rsi_short_max):
            msg = f"rsi_out_of_short_band:{rsi}"
            (reasons if require_rsi_ema else soft_notes).append(msg)
        if not ema_bear and ema_trend and ema_trend != "bearish":
            msg = "ema_not_bearish"
            (reasons if require_rsi_ema else soft_notes).append(msg)
    else:
        return {
            "ok": False,
            "side": None,
            "reason": "side_disabled",
            "direction": d_bias,
        }

    if vol_ratio is not None and float(vol_ratio) < float(min_volume_ratio):
        if require_volume_spike:
            reasons.append(f"volume_ratio_below:{min_volume_ratio}")
        else:
            soft_notes.append(f"volume_ratio_soft:{vol_ratio}<{min_volume_ratio}")

    if reasons:
        return {
            "ok": False,
            "side": None,
            "reason": "futures_signal_filters",
            "filters_failed": reasons,
            "rsi": rsi,
            "volume_ratio": vol_ratio,
            "ema_trend": ema_trend or None,
            "wanted_side": side,
            "pattern": "mtf_ema_rsi_volume",
        }

    return {
        "ok": True,
        "side": side,
        "reason": "futures_confluence_ok",
        "rsi": rsi,
        "volume_ratio": vol_ratio,
        "volume_optional": not require_volume_spike,
        "rsi_ema_optional": not require_rsi_ema,
        "soft_notes": soft_notes,
        "ema_trend": ema_trend or ("bullish" if ema_bull else "bearish" if ema_bear else None),
        "pattern": "mtf_ema_rsi_volume",
        "signal_score": signal_score,
        "note": "Research-shaped confluence; not a profitability promise",
    }
