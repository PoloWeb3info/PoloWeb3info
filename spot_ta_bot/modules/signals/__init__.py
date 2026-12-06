"""Multi-factor signal generation (PRD §9)."""

from .engine import (
    FACTOR_PURPOSE,
    SIGNAL_INPUT_FACTORS,
    FactorContribution,
    SignalEngine,
    StrategySubmission,
    TradeSignal,
)
from .regression_channel import RegressionChannelSignal, detect_regression_channel_signals

__all__ = [
    "SIGNAL_INPUT_FACTORS",
    "FACTOR_PURPOSE",
    "FactorContribution",
    "SignalEngine",
    "StrategySubmission",
    "TradeSignal",
    "RegressionChannelSignal",
    "detect_regression_channel_signals",
]
