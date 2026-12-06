"""PRD — Performance Analytics admin module (dedicated, not generic dump)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.account_overview import account_overview_from_status
from spot_ta_bot.modules.performance_metrics import performance_from_status
from spot_ta_bot.security import security_state

router = APIRouter(prefix="/api/admin/performance", tags=["Admin: Performance Analytics"])


@router.get("/")
async def performance(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    perf = performance_from_status(st)
    overview = account_overview_from_status(st)
    capital = st.get("capital") if isinstance(st.get("capital"), dict) else {}
    analytics = st.get("analytics") if isinstance(st.get("analytics"), dict) else {}
    sec = security_state()
    return {
        "module": "performance",
        "ok": True,
        "section": "performance_analytics",
        "title": "Performance Analytics",
        "note": "Live/session PnL from bot status — same truth as Dashboard Performance.",
        "performance": perf,
        "account_overview": overview,
        "capital": capital,
        "analytics": analytics,
        "backtest": st.get("backtest"),
        # Flat aliases for metric cards (match Dashboard PERF keys)
        "total_realized_net_pnl": perf.get("total_realized_net_pnl_usdt"),
        "unrealized_pnl": perf.get("unrealized_pnl_usdt"),
        "daily_pnl": perf.get("daily_pnl_usdt"),
        "weekly_pnl": perf.get("weekly_pnl_usdt"),
        "monthly_pnl": perf.get("monthly_pnl_usdt"),
        "total_trading_fees": perf.get("total_trading_fees_usdt"),
        "win_rate": perf.get("win_rate"),
        "win_rate_pct": perf.get("win_rate_pct"),
        "profit_factor": perf.get("profit_factor"),
        "profit_factor_display": perf.get("profit_factor_display"),
        "maximum_drawdown": perf.get("maximum_drawdown_pct"),
        "closed_trades": perf.get("closed_trades"),
        "winning_trades": perf.get("winning_trades"),
        "currency": perf.get("currency") or "USDT",
        "trading_mode": st.get("trading_mode") or st.get("effective_execution_mode"),
        "symbol": st.get("symbol"),
        "primary_symbol": st.get("primary_symbol") or st.get("symbol"),
        "price": st.get("price"),
        "cycle": st.get("cycle"),
        "balance_source": overview.get("balance_source") or capital.get("balance_source") or st.get("balance_source"),
        "live_orders_allowed": sec.live_orders_allowed,
        "equity_usdt": (
            capital.get("equity_usdt")
            or overview.get("current_simulated_equity_usdt")
            or overview.get("equity_usdt")
        ),
        "available_balance": (
            capital.get("available_balance_usdt")
            or capital.get("quote_usdt")
            or overview.get("available_balance_usdt")
        ),
        "active_positions": capital.get("active_positions") or overview.get("active_positions"),
        "initial_capital": (
            capital.get("starting_usdt")
            or overview.get("initial_capital_usdt")
        ),
    }
