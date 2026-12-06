"""PRD §18 — Database Structure."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.database_structure.catalog import (
    HARD_RULES,
    INDICATOR_CALC_VERSION,
    REQUIRED_TABLES,
    full_catalog,
)

__all__ = [
    "HARD_RULES",
    "INDICATOR_CALC_VERSION",
    "REQUIRED_TABLES",
    "DatabaseStructureEngine",
    "full_catalog",
]


def __getattr__(name: str) -> Any:
    if name == "DatabaseStructureEngine":
        from spot_ta_bot.modules.database_structure.engine import DatabaseStructureEngine

        return DatabaseStructureEngine
    raise AttributeError(name)
