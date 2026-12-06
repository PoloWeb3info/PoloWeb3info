"""Signal Generation + Scoring Engine (PRD §9 / §9.1).

§9  — Central combiner for strategy analysis submissions.
§9.1 — Weighted 100-point score with Strong/Qualified/Reject bands.
       Score must not independently authorize a trade.
"""

from __future__ import annotations

from typing import Any

from spot_ta_bot.config import SystemConfig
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
from spot_ta_bot.modules.signals.scoring import (
    CLASSIFICATION_REJECT,
    SignalScoringConfig,
    apply_score_gate,
    score_signal,
)


class SignalScoringEngine:
    """Facade — §9 Signal Generation + §9.1 Signal Scoring."""

    name = "Signal Generation Engine"
    engine_id = "signal_generation_engine"
    legacy_engine_id = "signal_scoring_engine"
    section = "9_signal_generation_engine"

    def __init__(
        self,
        indicator_cfg: IndicatorConfig | None = None,
        min_confirmations: int = 3,
        *,
        scoring_cfg: SignalScoringConfig | None = None,
        system_cfg: SystemConfig | None = None,
    ) -> None:
        self._engine = SignalEngine(indicator_cfg, min_confirmations=min_confirmations)
        sc = scoring_cfg or SignalScoringConfig()
        if system_cfg is not None:
            sc.stop_loss_pct = float(system_cfg.stop_loss_pct)
            sc.take_profit_pct = float(system_cfg.take_profit_pct)
        self.scoring_cfg = sc.normalized()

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
        factors = list(sig.factor_breakdown)
        buy_factors = [f for f in factors if f.get("side") == "buy"]
        sell_factors = [f for f in factors if f.get("side") == "sell"]
        block_factors = [f for f in factors if f.get("side") == "block"]

        # §9.1 weighted score — score BUY candidates (or exit when action=sell)
        side = "sell" if sig.action == "sell" else "buy"
        scoring = score_signal(
            analysis=analysis,
            market=market,
            mtf=mtf,
            factor_breakdown=factors,
            cfg=self.scoring_cfg,
            side=side,
        )

        gated = apply_score_gate(
            allow_trade=bool(sig.allow_trade),
            action=sig.action,
            scoring=scoring,
        )
        # Never let score alone authorize
        allow_trade = bool(gated["allow_trade"]) and bool(sig.allow_trade)
        if scoring.get("classification") == CLASSIFICATION_REJECT and sig.action == "buy":
            allow_trade = False
        action = str(gated["action"])
        if not allow_trade and action == "buy":
            action = "hold"

        # Rebuild TradeSignal with gated fields; keep factor breakdown
        from spot_ta_bot.modules.signals.engine import TradeSignal as TS

        reasons = list(sig.reasons)
        if gated.get("score_gate", {}).get("reasons"):
            reasons.extend(gated["score_gate"]["reasons"])
        reasons.append("score_does_not_authorize_trade")

        new_sig = TS(
            action=action,
            symbol=sig.symbol,
            confidence=float(scoring.get("score") or 0) / 100.0,
            reasons=tuple(reasons),
            allow_trade=allow_trade,
            confirmations=tuple(sig.confirmations),
            required_confirmations=sig.required_confirmations,
            factor_breakdown=tuple(factors),
            inputs_used=tuple(sig.inputs_used),
            section="9_signal_generation_engine",
            signal_id=str(getattr(sig, "signal_id", "") or ""),
        )

        channel_signals = (analysis.regression or {}).get("channel_signals") or {}
        return {
            "engine": self.engine_id,
            "legacy_engine": self.legacy_engine_id,
            "ok": True,
            "section": self.section,
            "sections": ["9_signal_generation_engine", "9.1_signal_scoring"],
            "action": new_sig.action,
            "allow_trade": new_sig.allow_trade,
            "score": float(scoring.get("score") or 0),
            "confidence": new_sig.confidence,
            "classification": scoring.get("classification"),
            "classification_label": scoring.get("classification_label"),
            "scoring": scoring,
            "score_authorizes_trade": False,
            "score_gate": gated.get("score_gate"),
            "confirmations": list(new_sig.confirmations),
            "confirmation_count": len(new_sig.confirmations),
            "required_confirmations": new_sig.required_confirmations,
            "reasons": list(new_sig.reasons),
            "regression_channel_signals": channel_signals,
            "factor_breakdown": factors,
            "inputs_used": list(new_sig.inputs_used) or list(SIGNAL_INPUT_FACTORS),
            "input_catalog": self._engine.input_catalog(),
            "buy_factor_count": len(buy_factors),
            "sell_factor_count": len(sell_factors),
            "block_factor_count": len(block_factors),
            "strategy_submissions_consumed": True,
            "centralized": True,
            "spot_only": True,
            "never_opens_short": True,
            "mtf_applied": bool(mtf and mtf.get("ready")),
            "engineering_parameters_only": True,
            "note": scoring.get("note"),
            "signal": new_sig,
        }


SignalGenerationEngine = SignalScoringEngine

__all__ = [
    "SignalScoringEngine",
    "SignalGenerationEngine",
    "FactorContribution",
    "StrategySubmission",
    "SIGNAL_INPUT_FACTORS",
    "SignalScoringConfig",
]
