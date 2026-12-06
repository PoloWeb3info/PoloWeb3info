"""Order Management Engine (Backend Engine B.10)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.execution.engine import ExecutionEngine
from spot_ta_bot.modules.risk.engine import RiskDecision
from spot_ta_bot.modules.signals.engine import TradeSignal
from spot_ta_bot.security import security_state


class OrderManagementEngine:
    name = "Order Management Engine"
    engine_id = "order_engine"

    def __init__(self, execution: ExecutionEngine) -> None:
        self.execution = execution

    def place(
        self,
        signal: TradeSignal,
        risk: RiskDecision,
        *,
        price: float,
        strategy_execute: bool,
        sl_tp_enabled: bool = True,
    ) -> dict[str, Any]:
        sec = security_state()
        if self.execution.trading_mode == "live" and not sec.live_orders_allowed:
            return {
                "engine": self.engine_id,
                "ok": True,
                "executed": False,
                "reason": f"live_blocked:{sec.reason}",
            }
        if sl_tp_enabled:
            exited = self.execution.manage_exits(price)
            if exited:
                return {"engine": self.engine_id, "ok": True, **exited}
        if not strategy_execute:
            return {"engine": self.engine_id, "ok": True, "executed": False, "reason": "strategy_hold"}
        result = self.execution.execute(signal, risk, price=price)
        return {"engine": self.engine_id, "ok": True, **result}

    def open_orders_view(self) -> dict[str, Any]:
        pos = self.execution.portfolio.position
        return {
            "engine": self.engine_id,
            "ok": True,
            "open_position": None
            if not pos
            else {
                "symbol": pos.symbol,
                "qty": pos.qty,
                "entry_px": pos.entry_px,
                "stop_px": pos.stop_px,
                "take_px": pos.take_px,
            },
            "mode": self.execution.trading_mode,
        }
