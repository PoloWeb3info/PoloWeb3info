"""Step 7.6 — Trade History & Performance + Outcome Learning + Loss Analysis."""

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
from ai_futures_pro.performance.trade_outcome_learning import (
    OUTCOME_QUESTION_IDS,
    aggregate_outcome_learning,
    analyze_trade_outcome,
    apply_outcome_learning_mutations,
    refuse_auto_mutation,
    strategy_loss_ranking,
)

__all__ = [
    "LOSS_FACTOR_IDS",
    "OUTCOME_QUESTION_IDS",
    "PERFORMANCE_METRIC_FIELDS",
    "TRADE_HISTORY_FIELDS",
    "TradeHistoryStore",
    "aggregate_loss_analysis",
    "aggregate_outcome_learning",
    "analyze_losing_trade",
    "analyze_trade_outcome",
    "apply_outcome_learning_mutations",
    "compute_performance",
    "refuse_auto_mutation",
    "strategy_loss_ranking",
    "strategy_performance_analysis",
]
