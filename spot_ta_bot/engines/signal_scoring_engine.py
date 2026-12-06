"""Signal Generation Engine (Backend Engine / PRD §9).

Central combiner for strategy analysis submissions. Historically named
Signal Scoring Engine; catalog title is now Signal Generation Engine.
"""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.engine import (
    SIGNAL_INPUT_FACTORS,
    FactorContribution,
    SignalEngine,
    StrategySubmission,
    TradeSignal,
)


class SignalScoringEngine:
    """Facade kept for runtime compatibility — implements §9 Signal Generation."""

    name = "Signal Generation Engine"
    engine_id = "signal_generation_engine"
    # Legacy id still accepted in status lookups
    legacy_engine_id = "signal_scoring_engine"
    section = "9_signal_generation_engine"

    def __init__(self, indicator_cfg: IndicatorConfig | None = None, min_confirmations: int = 3) -> None:
        self._engine = SignalEngine(indicator_cfg, min_confirmations=min_confirmations)

    @property
    def engine(self) -> SignalEngine:
        return self._engine

    def submit(self, submission: StrategySubmission) -> StrategySubmission:
        return self._engine.submit(submission)

    def score(
        self,
        *,
        symbol: str,
        analysis: AnalysisSnapshot,
        market: MarketSnapshot,
        strategy_enabled: bool = True,
        mtf: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        sig: TradeSignal = self._engine.generate(
            symbol=symbol,
            analysis=analysis,
            market=market,
            strategy_enabled=strategy_enabled,
            mtf=mtf,
        )
        score = round(float(sig.confidence) * 100.0, 2)
        channel_signals = (analysis.regression or {}).get("channel_signals") or {}
        factors = list(sig.factor_breakdown)
        buy_factors = [f for f in factors if f.get("side") == "buy"]
        sell_factors = [f for f in factors if f.get("side") == "sell"]
        block_factors = [f for f in factors if f.get("side") == "block"]
        return {
            "engine": self.engine_id,
            "legacy_engine": self.legacy_engine_id,
            "ok": True,
            "section": self.section,
            "action": sig.action,
            "allow_trade": sig.allow_trade,
            "score": score,
            "confidence": sig.confidence,
            "confirmations": list(sig.confirmations),
            "confirmation_count": len(sig.confirmations),
            "required_confirmations": sig.required_confirmations,
            "reasons": list(sig.reasons),
            "regression_channel_signals": channel_signals,
            "factor_breakdown": factors,
            "inputs_used": list(sig.inputs_used) or list(SIGNAL_INPUT_FACTORS),
            "input_catalog": self._engine.input_catalog(),
            "buy_factor_count": len(buy_factors),
            "sell_factor_count": len(sell_factors),
            "block_factor_count": len(block_factors),
            "strategy_submissions_consumed": True,
            "centralized": True,
            "spot_only": True,
            "never_opens_short": True,
            "mtf_applied": bool(mtf and mtf.get("ready")),
            "signal": sig,
        }


# Explicit alias matching PRD naming
SignalGenerationEngine = SignalScoringEngine

__all__ = [
    "SignalScoringEngine",
    "SignalGenerationEngine",
    "FactorContribution",
    "StrategySubmission",
    "SIGNAL_INPUT_FACTORS",
]
