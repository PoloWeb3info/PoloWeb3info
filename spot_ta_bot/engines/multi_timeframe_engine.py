"""Multi-Timeframe Analysis Engine (Backend Engine / PRD §8)."""

from __future__ import annotations

from typing import Any, Callable

from spot_ta_bot.modules.analysis.indicators import IndicatorConfig
from spot_ta_bot.modules.analysis.multi_timeframe import (
    MultiTimeframeConfig,
    analyze_multi_timeframe,
    apply_mtf_to_signal,
    fetch_and_analyze_mtf,
)
from spot_ta_bot.modules.analysis.regression import RegressionConfig


class MultiTimeframeEngine:
    name = "Multi-Timeframe Analysis Engine"
    engine_id = "multi_timeframe_engine"

    def __init__(
        self,
        config: MultiTimeframeConfig | None = None,
        *,
        indicator_cfg: IndicatorConfig | None = None,
        regression_cfg: RegressionConfig | None = None,
    ) -> None:
        self.config = (config or MultiTimeframeConfig()).normalized()
        self.indicator_cfg = indicator_cfg
        self.regression_cfg = regression_cfg

    def analyze(
        self,
        candles_by_tf: dict[str, list[dict[str, float]]],
        *,
        indicator_cfg: IndicatorConfig | None = None,
        regression_cfg: RegressionConfig | None = None,
    ) -> dict[str, Any]:
        result = analyze_multi_timeframe(
            candles_by_tf,
            cfg=self.config,
            indicator_cfg=indicator_cfg or self.indicator_cfg,
            regression_cfg=regression_cfg or self.regression_cfg,
        )
        return {
            "engine": self.engine_id,
            "ok": bool(result.get("ready")),
            **result,
        }

    def fetch_and_analyze(
        self,
        *,
        symbol: str,
        fetch_klines: Callable[..., list[dict[str, float]]],
        indicator_cfg: IndicatorConfig | None = None,
        regression_cfg: RegressionConfig | None = None,
    ) -> dict[str, Any]:
        result = fetch_and_analyze_mtf(
            symbol=symbol,
            fetch_klines=fetch_klines,
            cfg=self.config,
            indicator_cfg=indicator_cfg or self.indicator_cfg,
            regression_cfg=regression_cfg or self.regression_cfg,
        )
        return {
            "engine": self.engine_id,
            "ok": bool(result.get("ready")),
            **result,
        }

    def apply_to_scored(self, scored: dict[str, Any], mtf: dict[str, Any] | None) -> dict[str, Any]:
        return apply_mtf_to_signal(scored, mtf)
