"""Automatic chart + indicator + regression analysis (PRD §2 #2–#4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from spot_ta_bot.modules.analysis.indicators import IndicatorConfig, compute_indicators
from spot_ta_bot.modules.analysis.regression import RegressionConfig, compute_regression


@dataclass
class AnalysisSnapshot:
    symbol: str
    indicators: dict[str, Any] = field(default_factory=dict)
    regression: dict[str, Any] = field(default_factory=dict)
    ready: bool = False
    note: str = ""


class AnalysisEngine:
    name = "analysis"

    def __init__(
        self,
        indicator_cfg: IndicatorConfig | None = None,
        regression_cfg: RegressionConfig | None = None,
    ) -> None:
        self.indicator_cfg = indicator_cfg or IndicatorConfig()
        self.regression_cfg = regression_cfg or RegressionConfig()

    def evaluate(self, symbol: str, candles: list[dict[str, Any]] | None = None) -> AnalysisSnapshot:
        if not candles:
            return AnalysisSnapshot(symbol=symbol, ready=False, note="no_candles")
        ind = compute_indicators(candles, self.indicator_cfg)
        reg = compute_regression(candles, self.regression_cfg)
        ready = bool(ind.get("ready") and reg.get("ready"))
        return AnalysisSnapshot(
            symbol=symbol,
            indicators=ind,
            regression=reg,
            ready=ready,
            note="ok" if ready else "indicators_or_regression_not_ready",
        )
