"""Realized net profit + performance analytics (PRD §2 #12)."""

from __future__ import annotations

from spot_ta_bot.modules.execution.engine import Portfolio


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
        return {
            "starting_capital_usdt": round(start, 4),
            "equity_usdt": round(eq, 4),
            "unrealized_pnl_usdt": round(eq - start - portfolio.realized_pnl_usdt, 4),
            "realized_net_profit_usdt": round(portfolio.realized_pnl_usdt, 4),
            "fees_usdt": round(portfolio.fees_usdt, 4),
            "pnl_usdt": round(pnl, 4),
            "return_pct": round(ret_pct, 4),
            "fill_count": len(portfolio.fills),
            "round_trips": len(sells),
            "win_rate": round(win_rate, 4),
            "net_expectancy_usdt": None if expectancy is None else round(expectancy, 6),
            "open_position": None
            if not portfolio.position
            else {
                "symbol": portfolio.position.symbol,
                "qty": portfolio.position.qty,
                "entry_px": portfolio.position.entry_px,
                "stop_px": portfolio.position.stop_px,
                "take_px": portfolio.position.take_px,
            },
        }
