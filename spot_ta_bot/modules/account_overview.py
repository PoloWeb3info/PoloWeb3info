"""Account Overview metrics for Admin Panel §3.1 Main Dashboard."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.execution.engine import Portfolio


def account_overview_from_portfolio(portfolio: Portfolio) -> dict[str, Any]:
    """Build PRD §3.1 Account Overview from the live portfolio ledger."""
    fills = list(portfolio.fills)
    buys = [f for f in fills if f.get("side") == "buy"]
    sells = [f for f in fills if f.get("side") == "sell"]
    pos = portfolio.position
    mark = float(portfolio.mark_px or 0.0)
    locked = 0.0
    active_positions = 0
    if pos is not None:
        active_positions = 1
        locked = float(pos.qty) * mark if mark > 0 else float(pos.size_usdt)
    available = float(portfolio.quote_usdt)
    equity = float(portfolio.equity_usdt)
    initial = float(portfolio.starting_capital_usdt)
    return {
        "initial_capital_usdt": round(initial, 4),
        "current_simulated_equity_usdt": round(equity, 4),
        "available_balance_usdt": round(available, 4),
        "locked_balance_usdt": round(locked, 4),
        "active_positions": active_positions,
        "total_trades": len(sells),  # closed round-trips
        "total_buy_orders": len(buys),
        "total_sell_orders": len(sells),
        "currency": "USDT",
        "spot_only": True,
    }


def account_overview_from_status(st: dict[str, Any]) -> dict[str, Any]:
    """Derive Account Overview from persisted status JSON (admin-side)."""
    if isinstance(st.get("account_overview"), dict) and st["account_overview"].get("initial_capital_usdt") is not None:
        return dict(st["account_overview"])

    capital = st.get("capital") or {}
    analytics = st.get("analytics") or {}
    pnl_block = ((st.get("portfolio_pnl") or {}).get("pnl")) or analytics
    open_pos = pnl_block.get("open_position") or analytics.get("open_position")
    equity = float(capital.get("equity_usdt") or pnl_block.get("equity_usdt") or 0.0)
    available = float(capital.get("quote_usdt") or capital.get("available_balance_usdt") or 0.0)
    initial = float(
        capital.get("starting_usdt")
        or st.get("simulation_capital_usdt")
        or pnl_block.get("starting_capital_usdt")
        or 0.0
    )
    locked = float(capital.get("locked_balance_usdt") or 0.0)
    active = int(capital.get("active_positions") or 0)
    if open_pos:
        active = max(active, 1)
        if locked <= 0:
            qty = float(open_pos.get("qty") or 0.0)
            px = float(st.get("price") or open_pos.get("entry_px") or 0.0)
            locked = qty * px
    buys = int(capital.get("total_buy_orders") or 0)
    sells = int(capital.get("total_sell_orders") or capital.get("total_trades") or pnl_block.get("round_trips") or 0)
    trades = int(capital.get("total_trades") or sells)
    fill_count = int(pnl_block.get("fill_count") or 0)
    if buys == 0 and fill_count:
        # approximate when only aggregate fill_count known
        buys = max(0, fill_count - sells)
    return {
        "initial_capital_usdt": round(initial, 4),
        "current_simulated_equity_usdt": round(equity, 4),
        "available_balance_usdt": round(available, 4),
        "locked_balance_usdt": round(locked, 4),
        "active_positions": active,
        "total_trades": trades,
        "total_buy_orders": buys,
        "total_sell_orders": sells,
        "currency": "USDT",
        "spot_only": True,
    }
