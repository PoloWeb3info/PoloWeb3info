"""PRD §12 — Stop-Loss and Take-Profit Engine."""

from .config import (
    STOP_LOSS_MODES,
    TAKE_PROFIT_FEATURES,
    PaperRiskLimits,
    StopTakeConfig,
)
from .engine import (
    StopTakePlan,
    evaluate_paper_risk_gates,
    manage_open_stops,
    plan_stop_take,
)

__all__ = [
    "STOP_LOSS_MODES",
    "TAKE_PROFIT_FEATURES",
    "PaperRiskLimits",
    "StopTakeConfig",
    "StopTakePlan",
    "plan_stop_take",
    "evaluate_paper_risk_gates",
    "manage_open_stops",
]
