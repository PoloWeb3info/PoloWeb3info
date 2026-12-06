"""Strategy Engine (Backend Engine B.7).

Hard rule: Strategy NEVER sends orders to Binance (or any exchange).
It only decides whether to emit an OrderIntent. Placement is exclusively
Risk Management Engine → Order Management Engine.
"""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.strategy_controls import StrategyControls, load_controls


class StrategyEngine:
    name = "Strategy Engine"
    engine_id = "strategy_engine"

    # Explicitly no execution / exchange clients on this engine.
    FORBIDDEN_ATTRS = ("execution", "place", "client", "orders", "exchange")

    def controls(self) -> StrategyControls:
        return load_controls()

    def decide(self, scored_signal: dict[str, Any]) -> dict[str, Any]:
        """Return execute intent flag only — never places an order."""
        ctrl = self.controls()
        base = {
            "engine": self.engine_id,
            "ok": True,
            "controls": ctrl.as_dict(),
            "emits": "order_intent_only",
        }
        if ctrl.kill_switch_active:
            return {**base, "execute": False, "reason": "kill_switch_active"}
        if ctrl.trading_paused:
            return {**base, "execute": False, "reason": "trading_paused"}
        if not ctrl.master_enabled:
            return {**base, "execute": False, "reason": "master_disabled"}
        if not ctrl.signal_strategy_enabled:
            return {**base, "execute": False, "reason": "signal_strategy_disabled"}
        if not ctrl.auto_execute_enabled:
            return {**base, "execute": False, "reason": "auto_execute_disabled"}
        if not ctrl.paper_trading_enabled:
            return {**base, "execute": False, "reason": "paper_trading_disabled"}
        if not scored_signal.get("allow_trade"):
            return {**base, "execute": False, "reason": "signal_not_actionable"}
        return {
            **base,
            "execute": True,
            "reason": "strategy_go",
            "action": scored_signal.get("action"),
            "note": "strategy_never_sends_orders_to_binance",
        }
