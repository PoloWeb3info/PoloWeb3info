"""Stop-Loss and Take-Profit Engine (Backend Engine — PRD §12)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.stop_take import (
    STOP_LOSS_MODES,
    TAKE_PROFIT_FEATURES,
    PaperRiskLimits,
    StopTakeConfig,
    evaluate_paper_risk_gates,
    manage_open_stops,
    plan_stop_take,
)


class StopTakeEngine:
    name = "Stop-Loss and Take-Profit Engine"
    engine_id = "stop_take_engine"

    def __init__(self, cfg: StopTakeConfig | None = None) -> None:
        self.cfg = (cfg or StopTakeConfig()).normalized()

    def plan(
        self,
        *,
        entry_price: float,
        atr: float | None = None,
        market_structure: dict[str, Any] | None = None,
        regression: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return plan_stop_take(
            entry_price=entry_price,
            cfg=self.cfg,
            atr=atr,
            market_structure=market_structure,
            regression=regression,
        ).as_dict()

    def paper_gates(self, portfolio: Any) -> dict[str, Any]:
        return evaluate_paper_risk_gates(portfolio=portfolio, limits=self.cfg.paper_limits)

    def manage(self, *, execution: Any, plan: dict[str, Any] | None, mark_price: float) -> dict[str, Any]:
        return manage_open_stops(execution=execution, plan=plan, mark_price=mark_price, cfg=self.cfg)

    def status(self) -> dict[str, Any]:
        return {
            "ok": True,
            "engine": self.engine_id,
            "supported_stop_modes": list(STOP_LOSS_MODES),
            "supported_take_profit_features": list(TAKE_PROFIT_FEATURES),
            "config": self.cfg.as_dict(),
            "paper_limits": self.cfg.paper_limits.as_dict()
            if isinstance(self.cfg.paper_limits, PaperRiskLimits)
            else PaperRiskLimits().as_dict(),
            "spot_only": True,
            "never_open_short": True,
        }
