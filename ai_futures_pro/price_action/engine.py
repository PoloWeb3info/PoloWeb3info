"""Price Action Engine — market structure + Phase 3.1 candle behavior."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.analysis.candle_behavior import analyze_candle_behavior
from ai_futures_pro.analysis.structure import detect_bos_choch, label_structure, swing_pivots
from ai_futures_pro.candles.engine import CandleSeries


class PriceActionEngine:
    name = "price_action_engine"

    def analyze(
        self,
        series: CandleSeries,
        *,
        htf_series: CandleSeries | None = None,
        htf_bias: str | None = None,
    ) -> dict[str, Any]:
        piv = swing_pivots(series.highs, series.lows)
        labeled = label_structure(piv)
        structure = detect_bos_choch(labeled)
        behavior = analyze_candle_behavior(
            series, htf_series=htf_series, htf_bias=htf_bias
        )
        return {
            "structure": structure,
            "anatomy": behavior.get("anatomy") or {},
            "patterns": behavior.get("patterns") or [],
            "pattern_context": behavior.get("pattern_context") or {},
            "psychology": behavior.get("psychology") or {},
            "volume": behavior.get("volume") or {},
            "location": behavior.get("location") or {},
            "htf_bias": behavior.get("htf_bias"),
            "candle_behavior": behavior,
            "pivot_count": len(labeled),
            "rule": "pattern_alone_never_places",
        }
