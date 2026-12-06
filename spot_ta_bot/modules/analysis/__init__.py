"""Multi-indicator TA + automatic regression trend drawing (PRD)."""

from .engine import AnalysisEngine, AnalysisSnapshot
from .indicators import IndicatorConfig, compute_indicators
from .indicator_management import (
    apply_indicator_settings_to_bot,
    compare_indicator_performance,
    load_indicator_history,
    load_indicator_settings,
    save_indicator_settings,
)
from .multi_timeframe import (
    MultiTimeframeConfig,
    analyze_multi_timeframe,
    apply_mtf_to_signal,
    synchronize_closed_candles,
)
from .regression import (
    DEFAULT_REGRESSION_TIMEFRAMES,
    REGRESSION_CLASSIFICATIONS,
    RegressionConfig,
    apply_regression_settings_to_bot,
    classify_regression_trend,
    compute_regression,
    least_squares_linear_regression,
    load_regression_settings,
    refine_regression_with_market_regime,
    regression_drawing_overlay,
    save_regression_settings,
)
from .regression_drawing import apply_regression_drawing_rules
from .regression_history import commit_confirmed_signals, load_history

__all__ = [
    "AnalysisEngine",
    "AnalysisSnapshot",
    "IndicatorConfig",
    "apply_indicator_settings_to_bot",
    "compare_indicator_performance",
    "compute_indicators",
    "load_indicator_history",
    "load_indicator_settings",
    "save_indicator_settings",
    "MultiTimeframeConfig",
    "analyze_multi_timeframe",
    "apply_mtf_to_signal",
    "synchronize_closed_candles",
    "DEFAULT_REGRESSION_TIMEFRAMES",
    "REGRESSION_CLASSIFICATIONS",
    "RegressionConfig",
    "apply_regression_drawing_rules",
    "apply_regression_settings_to_bot",
    "classify_regression_trend",
    "commit_confirmed_signals",
    "compute_regression",
    "least_squares_linear_regression",
    "load_history",
    "load_regression_settings",
    "refine_regression_with_market_regime",
    "regression_drawing_overlay",
    "save_regression_settings",
]
