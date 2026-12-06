"""Regression Analysis Engine (Backend Engine B.4 / PRD §5.1)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.analysis.regression import RegressionConfig, compute_regression


class RegressionAnalysisEngine:
    name = "Regression Analysis Engine"
    engine_id = "regression_engine"

    def __init__(self, config: RegressionConfig | None = None) -> None:
        self.config = config or RegressionConfig()

    def compute(self, candles: list[dict[str, float]]) -> dict[str, Any]:
        """Recompute OLS trendline every cycle — continuous auto-drawing source."""
        result = compute_regression(candles, self.config)
        return {
            "engine": self.engine_id,
            "ok": bool(result.get("ready")),
            "auto_update": True,
            **result,
        }
