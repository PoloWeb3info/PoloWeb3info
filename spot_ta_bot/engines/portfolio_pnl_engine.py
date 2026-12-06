"""Portfolio and PnL Engine (Backend Engine B.12)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.analytics.engine import AnalyticsEngine
from spot_ta_bot.modules.execution.engine import ExecutionEngine
from spot_ta_bot.engines.fee_engine import FeeCalculationEngine


class PortfolioPnLEngine:
    name = "Portfolio and PnL Engine"
    engine_id = "portfolio_pnl_engine"

    def __init__(self, execution: ExecutionEngine, fees: FeeCalculationEngine | None = None) -> None:
        self.execution = execution
        self.analytics = AnalyticsEngine()
        self.fees = fees or FeeCalculationEngine()

    def snapshot(self) -> dict[str, Any]:
        perf = self.analytics.snapshot(self.execution.portfolio)
        perf["recent_fills"] = list(self.execution.portfolio.fills)[-20:]
        est = self.fees.calc(perf.get("equity_usdt") or 0.0)
        return {
            "engine": self.engine_id,
            "ok": True,
            "portfolio": {
                "quote_usdt": self.execution.portfolio.quote_usdt,
                "base_qty": self.execution.portfolio.base_qty,
                "equity_usdt": self.execution.portfolio.equity_usdt,
                "starting_capital_usdt": self.execution.portfolio.starting_capital_usdt,
            },
            "pnl": perf,
            "fee_context": {
                "maker_rate": self.fees.schedule.maker_rate,
                "taker_rate": self.fees.schedule.taker_rate,
                "fees_paid_usdt": self.execution.portfolio.fees_usdt,
                "round_trip_fee_on_equity_est": est["round_trip_fee_usdt"],
            },
        }
