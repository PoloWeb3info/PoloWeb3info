"""Multi-indicator TA + automatic regression trend drawing (PRD)."""

from .engine import AnalysisEngine, AnalysisSnapshot
from .indicators import IndicatorConfig, compute_indicators
from .regression import (
    DEFAULT_REGRESSION_TIMEFRAMES,
    RegressionConfig,
    compute_regression,
    least_squares_linear_regression,
    regression_drawing_overlay,
)

__all__ = [
    "AnalysisEngine",
    "AnalysisSnapshot",
    "IndicatorConfig",
    "compute_indicators",
    "DEFAULT_REGRESSION_TIMEFRAMES",
    "RegressionConfig",
    "compute_regression",
    "least_squares_linear_regression",
    "regression_drawing_overlay",
]
