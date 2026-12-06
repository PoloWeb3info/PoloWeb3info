"""Multi-indicator TA + automatic regression trend drawing (PRD)."""

from .engine import AnalysisEngine, AnalysisSnapshot
from .indicators import IndicatorConfig, compute_indicators
from .regression import (
    DEFAULT_REGRESSION_TIMEFRAMES,
    RegressionConfig,
    apply_regression_settings_to_bot,
    compute_regression,
    least_squares_linear_regression,
    load_regression_settings,
    regression_drawing_overlay,
    save_regression_settings,
)

__all__ = [
    "AnalysisEngine",
    "AnalysisSnapshot",
    "IndicatorConfig",
    "compute_indicators",
    "DEFAULT_REGRESSION_TIMEFRAMES",
    "RegressionConfig",
    "apply_regression_settings_to_bot",
    "compute_regression",
    "least_squares_linear_regression",
    "load_regression_settings",
    "regression_drawing_overlay",
    "save_regression_settings",
]
