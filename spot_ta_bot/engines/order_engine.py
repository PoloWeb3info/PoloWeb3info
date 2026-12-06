"""Order Management Engine (Backend Engine B.10).

Hard rule: accepts only Risk-approved intents. Strategy cannot call this
without a RiskApproval. This engine is the only path to paper/authorized
execution — Strategy never talks to Binance.
"""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

from spot_ta_bot.modules.execution.engine import ExecutionEngine
from spot_ta_bot.modules.risk.engine import RiskDecision
from spot_ta_bot.modules.signals.engine import TradeSignal
from spot_ta_bot.security import security_state

if TYPE_CHECKING:
    from spot_ta_bot.workflow.pipeline import OrderIntent, RiskApproval


class OrderManagementEngine:
    name = "Order Management Engine"
    engine_id = "order_engine"

    def __init__(self, execution: ExecutionEngine) -> None:
        self.execution = execution

    def place_from_approval(
        self,
        *,
        signal: TradeSignal,
        risk: RiskDecision,
        intent: OrderIntent | None,
        approval: RiskApproval,
        price: float,
        sl_tp_enabled: bool = True,
    ) -> dict[str, Any]:
        """Only entry point for new orders. Requires RiskApproval.allow."""
        sec = security_state()
        if self.execution.trading_mode == "live" and not sec.live_orders_allowed:
            return {
                "engine": self.engine_id,
                "ok": True,
                "executed": False,
                "reason": f"live_blocked:{sec.reason}",
                "gate": "legal",
            }
        if sl_tp_enabled:
            pos = self.execution.portfolio.position
            exit_symbol = None
            if pos is not None:
                exit_symbol = pos.symbol
            elif intent is not None:
                exit_symbol = getattr(intent, "symbol", None)
            exited = self.execution.manage_exits(price, symbol=exit_symbol)
            if exited:
                return {"engine": self.engine_id, "ok": True, "gate": "sl_tp", **exited}

        if intent is None:
            return {
                "engine": self.engine_id,
                "ok": True,
                "executed": False,
                "reason": "no_strategy_intent",
                "gate": "strategy",
            }
        if not approval.allow:
            return {
                "engine": self.engine_id,
                "ok": True,
                "executed": False,
                "reason": f"risk_rejected:{approval.reason}",
                "gate": "risk_approval",
                "approval_id": approval.approval_id,
                "intent_id": intent.intent_id,
            }
        if approval.intent_id != intent.intent_id:
            return {
                "engine": self.engine_id,
                "ok": False,
                "executed": False,
                "reason": "approval_intent_mismatch",
                "gate": "risk_approval",
            }

        result = self.execution.execute(signal, risk, price=price)
        return {
            "engine": self.engine_id,
            "ok": True,
            "gate": "risk_approved",
            "approval_id": approval.approval_id,
            "intent_id": intent.intent_id,
            **result,
        }

    def place(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Deprecated direct path — blocked to enforce Risk→Order gate."""
        return {
            "engine": self.engine_id,
            "ok": False,
            "executed": False,
            "reason": "direct_place_blocked_use_place_from_approval",
            "gate": "hard_rule",
        }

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
