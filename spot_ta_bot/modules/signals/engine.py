from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot


@dataclass(frozen=True)
class TradeSignal:
    action: str  # hold | buy | sell
    symbol: str
    confidence: float
    reasons: tuple[str, ...]
    allow_trade: bool


class SignalEngine:
    """Combines analysis + market; never a single-indicator decision (PRD §1)."""

    name = "signals"

    def generate(
        self,
        *,
        symbol: str,
        analysis: AnalysisSnapshot,
        market: MarketSnapshot,
    ) -> TradeSignal:
        reasons: list[str] = []
        if not analysis.ready:
            reasons.append("analysis_not_ready")
        if not market.ready:
            reasons.append("market_not_ready")
        # Until later PRD steps land, capital-safe default is HOLD.
        return TradeSignal(
            action="hold",
            symbol=symbol,
            confidence=0.0,
            reasons=tuple(reasons or ["awaiting_multi_factor_rules"]),
            allow_trade=False,
        )
