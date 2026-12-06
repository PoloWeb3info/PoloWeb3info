"""Technical Indicator Engine (Backend Engine B.3 / PRD §6)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.analysis.indicator_management import load_indicator_settings
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig, compute_indicators


class TechnicalIndicatorEngine:
    name = "Technical Indicator Engine"
    engine_id = "indicator_engine"

    def __init__(self, config: IndicatorConfig | None = None) -> None:
        self.config = load_indicator_settings(config or IndicatorConfig())

    def compute(self, candles: list[dict[str, float]]) -> dict[str, Any]:
        result = compute_indicators(candles, self.config)
        return {
            "engine": self.engine_id,
            "ok": bool(result.get("ready")),
            "section": "6_technical_indicator_engine",
            "auto_calculated": True,
            **result,
        }
