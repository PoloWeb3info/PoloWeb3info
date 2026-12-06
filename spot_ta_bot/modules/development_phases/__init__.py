"""PRD §23 — Development Phases."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.development_phases.catalog import (
    DEVELOPMENT_PHASES,
    HARD_RULES,
    full_catalog,
)
from spot_ta_bot.modules.development_phases.coverage import evaluate_phase_coverage

__all__ = [
    "DEVELOPMENT_PHASES",
    "DevelopmentPhasesEngine",
    "HARD_RULES",
    "evaluate_phase_coverage",
    "full_catalog",
]


def __getattr__(name: str) -> Any:
    if name == "DevelopmentPhasesEngine":
        from spot_ta_bot.modules.development_phases.engine import DevelopmentPhasesEngine

        return DevelopmentPhasesEngine
    raise AttributeError(name)
