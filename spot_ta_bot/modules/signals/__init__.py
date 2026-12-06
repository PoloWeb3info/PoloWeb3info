"""Multi-factor signal generation + scoring (PRD §9 / §9.1)."""

from .engine import (
    FACTOR_PURPOSE,
    SIGNAL_INPUT_FACTORS,
    FactorContribution,
    SignalEngine,
    StrategySubmission,
    TradeSignal,
)
from .regression_channel import RegressionChannelSignal, detect_regression_channel_signals
from .scoring import (
    CLASSIFICATION_QUALIFIED,
    CLASSIFICATION_REJECT,
    CLASSIFICATION_STRONG,
    SCORE_WEIGHTS,
    SignalScoringConfig,
    apply_score_gate,
    classify_score,
    score_signal,
)

__all__ = [
    "SIGNAL_INPUT_FACTORS",
    "FACTOR_PURPOSE",
    "FactorContribution",
    "SignalEngine",
    "StrategySubmission",
    "TradeSignal",
    "RegressionChannelSignal",
    "detect_regression_channel_signals",
    "SCORE_WEIGHTS",
    "SignalScoringConfig",
    "score_signal",
    "classify_score",
    "apply_score_gate",
    "CLASSIFICATION_STRONG",
    "CLASSIFICATION_QUALIFIED",
    "CLASSIFICATION_REJECT",
]
