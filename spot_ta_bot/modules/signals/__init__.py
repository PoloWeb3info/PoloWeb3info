"""Multi-factor signal generation (PRD)."""

from .engine import SignalEngine, TradeSignal
from .regression_channel import RegressionChannelSignal, detect_regression_channel_signals

__all__ = [
    "SignalEngine",
    "TradeSignal",
    "RegressionChannelSignal",
    "detect_regression_channel_signals",
]
