"""Price Action Engine — Step 3.1 candle behavior + Step 3.2 market structure."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.analysis.candle_behavior import analyze_candle_behavior
from ai_futures_pro.analysis.structure import analyze_market_structure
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
        structure = analyze_market_structure(series.highs, series.lows, series.closes)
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
            "market_structure": structure,
            "pivot_count": len(structure.get("pivots") or []),
            "rule": "pattern_alone_never_places",
            "steps": ["3.1", "3.2"],
        }
