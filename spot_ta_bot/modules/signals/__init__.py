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
from .mandatory_conditions import (
    MANDATORY_CONDITIONS,
    MandatoryConditionsConfig,
    apply_mandatory_gate_to_scored,
    evaluate_mandatory_buy_conditions,
    load_signal_snapshots,
    new_signal_id,
    persist_signal_snapshot,
)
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
    "MANDATORY_CONDITIONS",
    "MandatoryConditionsConfig",
    "evaluate_mandatory_buy_conditions",
    "apply_mandatory_gate_to_scored",
    "new_signal_id",
    "persist_signal_snapshot",
    "load_signal_snapshots",
]
