"""Price Action Engine — market structure analysis (BOS/CHoCH/HH-HL)."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.analysis.structure import detect_bos_choch, label_structure, swing_pivots
from ai_futures_pro.candles.engine import CandleSeries


class PriceActionEngine:
    name = "price_action_engine"

    def analyze(self, series: CandleSeries) -> dict[str, Any]:
        piv = swing_pivots(series.highs, series.lows)
        labeled = label_structure(piv)
        structure = detect_bos_choch(labeled)
        anatomy = {}
        if series.closes:
            o, h, l, c = series.opens[-1], series.highs[-1], series.lows[-1], series.closes[-1]
            body = abs(c - o)
            full = max(h - l, 1e-12)
            anatomy = {
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "body": body,
                "upper_wick": h - max(o, c),
                "lower_wick": min(o, c) - l,
                "body_frac": body / full,
                "side": "bull" if c > o else "bear",
            }
        return {"structure": structure, "anatomy": anatomy, "pivot_count": len(labeled)}
