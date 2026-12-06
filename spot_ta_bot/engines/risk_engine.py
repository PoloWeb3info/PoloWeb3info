"""Risk Management Engine (Backend Engine B.8)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.risk.engine import RiskEngine as CoreRisk
from spot_ta_bot.modules.signals.engine import TradeSignal


class RiskManagementEngine:
    name = "Risk Management Engine"
    engine_id = "risk_engine"

    def __init__(self, core: CoreRisk) -> None:
        self.core = core

    def evaluate(self, *, equity_usdt: float, signal: TradeSignal) -> dict[str, Any]:
        d = self.core.check(equity_usdt=equity_usdt, signal=signal)
        return {
            "engine": self.engine_id,
            "ok": True,
            "allow": d.allow,
            "reason": d.reason,
            "position_size_usdt": d.position_size_usdt,
            "stop_loss_pct": d.stop_loss_pct,
            "take_profit_pct": d.take_profit_pct,
            "drawdown_pct": d.drawdown_pct,
            "decision": d,
        }
