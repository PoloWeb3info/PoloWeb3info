"""Step 7.6 — Trade History & Performance + Loss Analysis Engine."""

from ai_futures_pro.performance.history import (
    TRADE_HISTORY_FIELDS,
    TradeHistoryStore,
)
from ai_futures_pro.performance.loss_analysis import (
    LOSS_FACTOR_IDS,
    aggregate_loss_analysis,
    analyze_losing_trade,
    strategy_performance_analysis,
)
from ai_futures_pro.performance.metrics import (
    PERFORMANCE_METRIC_FIELDS,
    compute_performance,
)

__all__ = [
    "LOSS_FACTOR_IDS",
    "PERFORMANCE_METRIC_FIELDS",
    "TRADE_HISTORY_FIELDS",
    "TradeHistoryStore",
    "aggregate_loss_analysis",
    "analyze_losing_trade",
    "compute_performance",
    "strategy_performance_analysis",
]
