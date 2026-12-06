"""Signal Scoring Engine (Backend Engine B.6)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.engine import SignalEngine, TradeSignal


class SignalScoringEngine:
    name = "Signal Scoring Engine"
    engine_id = "signal_scoring_engine"

    def __init__(self, indicator_cfg: IndicatorConfig | None = None, min_confirmations: int = 3) -> None:
        self._engine = SignalEngine(indicator_cfg, min_confirmations=min_confirmations)

    def score(
        self,
        *,
        symbol: str,
        analysis: AnalysisSnapshot,
        market: MarketSnapshot,
        strategy_enabled: bool = True,
    ) -> dict[str, Any]:
        sig: TradeSignal = self._engine.generate(
            symbol=symbol, analysis=analysis, market=market, strategy_enabled=strategy_enabled
        )
        score = round(float(sig.confidence) * 100.0, 2)
        channel_signals = (analysis.regression or {}).get("channel_signals") or {}
        return {
            "engine": self.engine_id,
            "ok": True,
            "action": sig.action,
            "allow_trade": sig.allow_trade,
            "score": score,
            "confidence": sig.confidence,
            "confirmations": list(sig.confirmations),
            "confirmation_count": len(sig.confirmations),
            "required_confirmations": sig.required_confirmations,
            "reasons": list(sig.reasons),
            "regression_channel_signals": channel_signals,
            "spot_only": True,
            "never_opens_short": True,
            "signal": sig,
        }
