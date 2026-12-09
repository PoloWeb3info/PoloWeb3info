"""Phase 3 — Advanced candle-by-candle behavior (Step 3.1 anatomy + patterns).

Does not place trades. Feeds confirmations into the multi-confirm decision stack.
"""

from __future__ import annotations

from typing import Any

from ai_futures_pro.analysis.anatomy import (
    anatomy_series,
    location_context,
    measure_bar,
    volume_context,
)
from ai_futures_pro.analysis.indicators import ema
from ai_futures_pro.analysis.patterns import detect_patterns, score_pattern_context
from ai_futures_pro.candles.engine import CandleSeries


HTF_MAP = {
    "1m": "5m",
    "3m": "15m",
    "5m": "15m",
    "15m": "1h",
    "30m": "1h",
    "1h": "4h",
    "2h": "4h",
    "4h": "1d",
    "1d": "1d",
}


def htf_bias_from_closes(closes: list[float]) -> str:
    if len(closes) < 55:
        return "unknown"
    e20 = ema(closes, 20)
    e50 = ema(closes, 50)
    a, b = e20[-1], e50[-1]
    if a is None or b is None:
        return "unknown"
    if a > b * 1.0005:
        return "bullish"
    if a < b * 0.9995:
        return "bearish"
    return "range"


def analyze_candle_behavior(
    series: CandleSeries,
    *,
    htf_series: CandleSeries | None = None,
    htf_bias: str | None = None,
) -> dict[str, Any]:
    if len(series.closes) < 5:
        return {"status": "insufficient_bars", "step": "3.1"}

    anatomies = anatomy_series(
        series.opens, series.highs, series.lows, series.closes, series.volumes
    )
    last = anatomies[-1]
    vol = volume_context(series.volumes)
    loc = location_context(last, series.highs, series.lows)
    patterns = detect_patterns(
        series.opens, series.highs, series.lows, series.closes, series.volumes
    )

    if htf_bias is None:
        if htf_series is not None and len(htf_series.closes) >= 55:
            htf_bias = htf_bias_from_closes(htf_series.closes)
        else:
            # Fallback: same-series longer EMA as weak HTF proxy
            htf_bias = htf_bias_from_closes(series.closes)

    scored = score_pattern_context(
        patterns,
        zone=str(loc.get("zone") or "unknown"),
        volume=vol,
        htf_bias=htf_bias,
    )

    psychology = {
        "side": last.side,
        "rejection_up": last.rejection_up,
        "rejection_down": last.rejection_down,
        "indecision": last.indecision,
        "momentum": last.momentum_body,
        "buyer_strength": last.buyer_strength,
        "seller_strength": last.seller_strength,
    }

    return {
        "step": "3.1",
        "engine": "candle_behavior_v1",
        "timeframe": series.timeframe,
        "htf_timeframe": HTF_MAP.get(series.timeframe, "1h"),
        "htf_bias": htf_bias,
        "anatomy": last.to_dict(),
        "psychology": psychology,
        "volume": vol,
        "location": loc,
        "patterns": [p.to_dict() for p in patterns],
        "pattern_context": scored,
        "rule": "pattern_alone_never_places",
        "data_fields": [
            "open",
            "high",
            "low",
            "close",
            "body",
            "upper_wick",
            "lower_wick",
            "range",
            "volume",
        ],
    }


def anatomy_dict_from_ohlcv(
    o: float, h: float, l: float, c: float, v: float
) -> dict[str, Any]:
    return measure_bar(o, h, l, c, v).to_dict()
