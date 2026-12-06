"""PRD §25 — Important Development Instructions."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.development_instructions.catalog import (
    EVALUATION_METRICS,
    FINAL_OBJECTIVE,
    FORBIDDEN_APPROACHES,
    HARD_RULES,
    PLATFORM_REQUIREMENTS,
    PRIORITIES,
    full_catalog,
)
from spot_ta_bot.modules.development_instructions.evaluate import evaluate_instructions

__all__ = [
    "EVALUATION_METRICS",
    "FINAL_OBJECTIVE",
    "FORBIDDEN_APPROACHES",
    "HARD_RULES",
    "PLATFORM_REQUIREMENTS",
    "PRIORITIES",
    "DevelopmentInstructionsEngine",
    "evaluate_instructions",
    "full_catalog",
]


def __getattr__(name: str) -> Any:
    if name == "DevelopmentInstructionsEngine":
        from spot_ta_bot.modules.development_instructions.engine import DevelopmentInstructionsEngine

        return DevelopmentInstructionsEngine
    raise AttributeError(name)
