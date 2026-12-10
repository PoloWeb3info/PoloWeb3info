"""Strategy management — Entry Decision families + validation promotion."""

from ai_futures_pro.strategy.registry import (
    DEFAULT_STRATEGIES,
    StrategyManager,
)
from ai_futures_pro.strategy.validation import (
    BASELINE_OLD_LOGIC,
    MIN_SAMPLE_TRADES,
    VALIDATION_STAGES,
    can_authorize_live,
    compare_to_baseline,
    proof_pack_status,
)
from ai_futures_pro.strategy.validation_engine import (
    apply_evidence_pack,
    evaluate_strategy_validation,
    refuse_live_without_proof,
)

__all__ = [
    "BASELINE_OLD_LOGIC",
    "DEFAULT_STRATEGIES",
    "MIN_SAMPLE_TRADES",
    "VALIDATION_STAGES",
    "StrategyManager",
    "apply_evidence_pack",
    "can_authorize_live",
    "compare_to_baseline",
    "evaluate_strategy_validation",
    "proof_pack_status",
    "refuse_live_without_proof",
]
