from __future__ import annotations

from spot_ta_bot.modules.execution.engine import Portfolio


class AnalyticsEngine:
    name = "analytics"

    def snapshot(self, portfolio: Portfolio) -> dict:
        start = float(portfolio.starting_capital_usdt)
        eq = float(portfolio.equity_usdt)
        pnl = eq - start
        ret_pct = 0.0 if start <= 0 else pnl / start * 100.0
        return {
            "starting_capital_usdt": round(start, 4),
            "equity_usdt": round(eq, 4),
            "pnl_usdt": round(pnl, 4),
            "return_pct": round(ret_pct, 4),
            "fill_count": len(portfolio.fills),
            "net_expectancy": None,  # needs trade sample — later PRD
            "note": "expectancy_pending_trade_history",
        }
