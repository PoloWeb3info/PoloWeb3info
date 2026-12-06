"""Multi-indicator TA + automatic regression trend drawing (PRD)."""

from .engine import AnalysisEngine, AnalysisSnapshot
from .indicators import IndicatorConfig, compute_indicators
from .regression import RegressionConfig, compute_regression

__all__ = [
    "AnalysisEngine",
    "AnalysisSnapshot",
    "IndicatorConfig",
    "compute_indicators",
    "RegressionConfig",
    "compute_regression",
]
