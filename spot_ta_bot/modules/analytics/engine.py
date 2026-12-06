"""Realized net profit + performance analytics (PRD §2 #12 + Admin §3.1)."""

from __future__ import annotations

from spot_ta_bot.modules.execution.engine import Portfolio
from spot_ta_bot.modules.performance_metrics import performance_from_portfolio


class AnalyticsEngine:
    name = "analytics"

    def snapshot(self, portfolio: Portfolio) -> dict:
        start = float(portfolio.starting_capital_usdt)
        eq = float(portfolio.equity_usdt)
        pnl = eq - start
        ret_pct = 0.0 if start <= 0 else pnl / start * 100.0
        sells = [f for f in portfolio.fills if f.get("side") == "sell"]
        wins = [f for f in sells if (f.get("pnl") or 0) > 0]
        losses = [f for f in sells if (f.get("pnl") or 0) <= 0]
        win_rate = len(wins) / len(sells) if sells else 0.0
        avg_win = sum(float(f["pnl"]) for f in wins) / len(wins) if wins else 0.0
        avg_loss = sum(float(f["pnl"]) for f in losses) / len(losses) if losses else 0.0
        expectancy = win_rate * avg_win + (1 - win_rate) * avg_loss if sells else None
        perf = performance_from_portfolio(portfolio)
        return {
            "starting_capital_usdt": round(start, 4),
            "equity_usdt": round(eq, 4),
            "unrealized_pnl_usdt": perf["unrealized_pnl_usdt"],
            "realized_net_profit_usdt": perf["total_realized_net_pnl_usdt"],
            "fees_usdt": perf["total_trading_fees_usdt"],
            "pnl_usdt": round(pnl, 4),
            "return_pct": round(ret_pct, 4),
            "fill_count": len(portfolio.fills),
            "round_trips": len(sells),
            "winning_trades": len(wins),
            "win_rate": round(win_rate, 4),
            "net_expectancy_usdt": None if expectancy is None else round(expectancy, 6),
            "daily_pnl_usdt": perf["daily_pnl_usdt"],
            "weekly_pnl_usdt": perf["weekly_pnl_usdt"],
            "monthly_pnl_usdt": perf["monthly_pnl_usdt"],
            "profit_factor": perf["profit_factor"],
            "profit_factor_display": perf["profit_factor_display"],
            "maximum_drawdown_pct": perf["maximum_drawdown_pct"],
            "open_position": (
                {
                    "symbol": portfolio.position.symbol,
                    "qty": portfolio.position.qty,
                    "entry_px": portfolio.position.entry_px,
                    "stop_px": portfolio.position.stop_px,
                    "take_px": portfolio.position.take_px,
                }
                if portfolio.position
                else None
            ),
            "open_positions": [
                {
                    "symbol": p.symbol,
                    "qty": p.qty,
                    "entry_px": p.entry_px,
                    "stop_px": p.stop_px,
                    "take_px": p.take_px,
                }
                for p in (getattr(portfolio, "positions", {}) or {}).values()
            ],
            "open_position_count": int(getattr(portfolio, "open_position_count", lambda: 0)()),
        }
