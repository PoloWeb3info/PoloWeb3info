"""Deterministic AI analysis — scoring and BUY/SELL decisions (no LLM orders)."""

from futures_ai_bot.analysis.cool_down import CoolDownResult, evaluate_anti_chase
from futures_ai_bot.analysis.decision import TradeDecision, decide_trade
from futures_ai_bot.analysis.regression import (
    RegressionTrend,
    compute_regression_trend,
    evaluate_regression_zone,
    zone_confirm_label,
    zone_confirms_side,
)
from futures_ai_bot.analysis.scoring import SoftContext, ScoreBreakdown, score_structure_side
from futures_ai_bot.analysis.smart_exits import SmartExitPlan, compute_smart_sl_tp
from futures_ai_bot.analysis.stochastic import StochasticSignal, summarize_stochastic
from futures_ai_bot.analysis.triple import TripleAlign, align_bos_choch_regression

__all__ = [
    "CoolDownResult",
    "RegressionTrend",
    "ScoreBreakdown",
    "SoftContext",
    "SmartExitPlan",
    "StochasticSignal",
    "TradeDecision",
    "TripleAlign",
    "align_bos_choch_regression",
    "compute_regression_trend",
    "compute_smart_sl_tp",
    "decide_trade",
    "evaluate_anti_chase",
    "evaluate_regression_zone",
    "score_structure_side",
    "summarize_stochastic",
    "zone_confirm_label",
    "zone_confirms_side",
]
