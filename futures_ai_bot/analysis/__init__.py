"""Deterministic AI analysis — scoring and BUY/SELL decisions (no LLM orders)."""

from futures_ai_bot.analysis.decision import TradeDecision, decide_trade
from futures_ai_bot.analysis.scoring import SoftContext, ScoreBreakdown, score_structure_side

__all__ = [
    "ScoreBreakdown",
    "SoftContext",
    "TradeDecision",
    "decide_trade",
    "score_structure_side",
]
