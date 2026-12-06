"""Strategy Engine (Backend Engine B.7)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.strategy_controls import StrategyControls, load_controls


class StrategyEngine:
    name = "Strategy Engine"
    engine_id = "strategy_engine"

    def controls(self) -> StrategyControls:
        return load_controls()

    def decide(self, scored_signal: dict[str, Any]) -> dict[str, Any]:
        ctrl = self.controls()
        if not ctrl.master_enabled:
            return {"engine": self.engine_id, "ok": True, "execute": False, "reason": "master_disabled", "controls": ctrl.as_dict()}
        if not ctrl.signal_strategy_enabled:
            return {"engine": self.engine_id, "ok": True, "execute": False, "reason": "signal_strategy_disabled", "controls": ctrl.as_dict()}
        if not ctrl.auto_execute_enabled:
            return {"engine": self.engine_id, "ok": True, "execute": False, "reason": "auto_execute_disabled", "controls": ctrl.as_dict()}
        if not ctrl.paper_trading_enabled:
            return {"engine": self.engine_id, "ok": True, "execute": False, "reason": "paper_trading_disabled", "controls": ctrl.as_dict()}
        if not scored_signal.get("allow_trade"):
            return {"engine": self.engine_id, "ok": True, "execute": False, "reason": "signal_not_actionable", "controls": ctrl.as_dict()}
        return {
            "engine": self.engine_id,
            "ok": True,
            "execute": True,
            "reason": "strategy_go",
            "action": scored_signal.get("action"),
            "controls": ctrl.as_dict(),
        }
