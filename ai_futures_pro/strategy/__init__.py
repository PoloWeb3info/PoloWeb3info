"""Strategy management — Entry Decision families + validation promotion."""

from ai_futures_pro.strategy.registry import (
    DEFAULT_STRATEGIES,
    StrategyManager,
)
from ai_futures_pro.strategy.validation import (
    BASELINE_OLD_LOGIC,
    VALIDATION_STAGES,
    compare_to_baseline,
)

__all__ = [
    "BASELINE_OLD_LOGIC",
    "DEFAULT_STRATEGIES",
    "VALIDATION_STAGES",
    "StrategyManager",
    "compare_to_baseline",
]
