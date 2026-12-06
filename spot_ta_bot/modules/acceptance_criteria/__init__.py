"""PRD §24 — Final Acceptance Criteria."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.acceptance_criteria.catalog import (
    ACCEPTANCE_CRITERIA,
    HARD_RULES,
    full_catalog,
)
from spot_ta_bot.modules.acceptance_criteria.evaluate import evaluate_acceptance

__all__ = [
    "ACCEPTANCE_CRITERIA",
    "AcceptanceCriteriaEngine",
    "HARD_RULES",
    "evaluate_acceptance",
    "full_catalog",
]


def __getattr__(name: str) -> Any:
    if name == "AcceptanceCriteriaEngine":
        from spot_ta_bot.modules.acceptance_criteria.engine import AcceptanceCriteriaEngine

        return AcceptanceCriteriaEngine
    raise AttributeError(name)
