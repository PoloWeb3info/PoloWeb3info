"""Performance metrics for Admin Panel §3.1 Main Dashboard."""

from __future__ import annotations

import time
from typing import Any

from spot_ta_bot.modules.execution.engine import Portfolio


def _unrealized(portfolio: Portfolio) -> float:
    pos = portfolio.position
    if not pos:
        return 0.0
    mark = float(portfolio.mark_px or 0.0)
    if mark <= 0:
        return 0.0
    return (mark - float(pos.entry_px)) * float(pos.qty)


def _period_realized(sells: list[dict], *, now: float, window_sec: float) -> float:
    cutoff = now - window_sec
    total = 0.0
    for f in sells:
        ts = float(f.get("ts") or 0.0)
        if ts >= cutoff:
            total += float(f.get("pnl") or 0.0)
    return total


def _profit_factor(sells: list[dict]) -> float | None:
    gains = sum(float(f.get("pnl") or 0.0) for f in sells if float(f.get("pnl") or 0.0) > 0)
    losses = sum(float(f.get("pnl") or 0.0) for f in sells if float(f.get("pnl") or 0.0) < 0)
    if losses == 0:
        return None if gains == 0 else float("inf")
    return gains / abs(losses)


def _max_drawdown_pct(portfolio: Portfolio) -> float:
    """Peak-to-trough drawdown % from fill chronology + current equity."""
    start = float(portfolio.starting_capital_usdt)
    equity = start
    peak = start
    max_dd = 0.0
    cash = start
    for f in sorted(portfolio.fills, key=lambda x: float(x.get("ts") or 0.0)):
        side = f.get("side")
        px = float(f.get("price") or 0.0)
        qty = float(f.get("qty") or 0.0)
        fee = float(f.get("fee") or 0.0)
        if side == "buy" and px > 0:
            cash -= qty * px + fee
            equity = cash + qty * px
        elif side == "sell" and px > 0:
            cash += qty * px - fee
            equity = cash
        else:
            continue
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak * 100.0)
    equity = float(portfolio.equity_usdt)
    peak = max(peak, equity)
    if peak > 0:
        max_dd = max(max_dd, (peak - equity) / peak * 100.0)
    if start > 0:
        max_dd = max(max_dd, max(0.0, (start - equity) / start * 100.0))
    return max_dd


def performance_from_portfolio(portfolio: Portfolio, *, now: float | None = None) -> dict[str, Any]:
    now_ts = float(now if now is not None else time.time())
    sells = [f for f in portfolio.fills if f.get("side") == "sell"]
    wins = [f for f in sells if float(f.get("pnl") or 0.0) > 0]
    win_rate = (len(wins) / len(sells)) if sells else 0.0
    pf = _profit_factor(sells)
    if pf is None:
        pf_out: float | None = None
        pf_disp: str | float = "—"
    elif pf == float("inf"):
        pf_out = None
        pf_disp = "∞"
    else:
        pf_out = round(pf, 4)
        pf_disp = pf_out
    return {
        "total_realized_net_pnl_usdt": round(float(portfolio.realized_pnl_usdt), 4),
        "unrealized_pnl_usdt": round(_unrealized(portfolio), 4),
        "daily_pnl_usdt": round(_period_realized(sells, now=now_ts, window_sec=86400.0), 4),
        "weekly_pnl_usdt": round(_period_realized(sells, now=now_ts, window_sec=7 * 86400.0), 4),
        "monthly_pnl_usdt": round(_period_realized(sells, now=now_ts, window_sec=30 * 86400.0), 4),
        "total_trading_fees_usdt": round(float(portfolio.fees_usdt), 4),
        "win_rate": round(win_rate, 4),
        "win_rate_pct": round(win_rate * 100.0, 2),
        "profit_factor": pf_out,
        "profit_factor_display": pf_disp,
        "maximum_drawdown_pct": round(_max_drawdown_pct(portfolio), 4),
        "currency": "USDT",
        "closed_trades": len(sells),
        "winning_trades": len(wins),
        "note": "daily/weekly/monthly = realized PnL of closes in window",
    }


def performance_from_status(st: dict[str, Any]) -> dict[str, Any]:
    if isinstance(st.get("performance"), dict) and "total_realized_net_pnl_usdt" in st["performance"]:
        return dict(st["performance"])
    analytics = st.get("analytics") or {}
    pnl = ((st.get("portfolio_pnl") or {}).get("pnl")) or analytics
    wr = float(pnl.get("win_rate") or 0.0)
    return {
        "total_realized_net_pnl_usdt": round(float(pnl.get("realized_net_profit_usdt") or 0.0), 4),
        "unrealized_pnl_usdt": round(float(pnl.get("unrealized_pnl_usdt") or 0.0), 4),
        "daily_pnl_usdt": round(float(pnl.get("daily_pnl_usdt") or 0.0), 4),
        "weekly_pnl_usdt": round(float(pnl.get("weekly_pnl_usdt") or 0.0), 4),
        "monthly_pnl_usdt": round(float(pnl.get("monthly_pnl_usdt") or 0.0), 4),
        "total_trading_fees_usdt": round(float(pnl.get("fees_usdt") or 0.0), 4),
        "win_rate": round(wr, 4),
        "win_rate_pct": round(wr * 100.0, 2),
        "profit_factor": pnl.get("profit_factor"),
        "profit_factor_display": pnl.get("profit_factor_display", "—"),
        "maximum_drawdown_pct": round(float(pnl.get("maximum_drawdown_pct") or 0.0), 4),
        "currency": "USDT",
        "closed_trades": int(pnl.get("round_trips") or 0),
        "winning_trades": int(pnl.get("winning_trades") or 0),
    }
