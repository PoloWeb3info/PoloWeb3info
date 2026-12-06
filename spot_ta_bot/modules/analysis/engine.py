"""Analysis module stub — filled by later PRD indicator/regression sections."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AnalysisSnapshot:
    symbol: str
    indicators: dict[str, Any] = field(default_factory=dict)
    regression: dict[str, Any] = field(default_factory=dict)
    ready: bool = False
    note: str = "awaiting_prd_indicator_specs"


class AnalysisEngine:
    """Must not depend on a single indicator (PRD §1)."""

    name = "analysis"

    def evaluate(self, symbol: str, candles: list[dict[str, Any]] | None = None) -> AnalysisSnapshot:
        _ = candles
        return AnalysisSnapshot(
            symbol=symbol,
            indicators={},  # multi-indicator payload arrives in later steps
            regression={},  # regression channels arrive in later steps
            ready=False,
            note="multi_indicator_regression_pending_prd",
        )
