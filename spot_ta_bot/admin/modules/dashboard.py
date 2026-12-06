"""Admin Panel §3.1 — Main Dashboard / Account Overview + Performance."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.account_overview import account_overview_from_status
from spot_ta_bot.modules.performance_metrics import performance_from_status

router = APIRouter(prefix="/api/admin/dashboard", tags=["Admin: Dashboard"])


@router.get("/")
async def dashboard(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    overview = account_overview_from_status(st)
    performance = performance_from_status(st)
    return {
        "module": "dashboard",
        "ok": True,
        "section": "3.1_main_dashboard",
        "title": "Main Dashboard",
        "account_overview": overview,
        "performance": performance,
        # Account Overview flat aliases
        "initial_capital": overview["initial_capital_usdt"],
        "current_simulated_equity": overview["current_simulated_equity_usdt"],
        "available_balance": overview["available_balance_usdt"],
        "locked_balance": overview["locked_balance_usdt"],
        "active_positions": overview["active_positions"],
        "total_trades": overview["total_trades"],
        "total_buy_orders": overview["total_buy_orders"],
        "total_sell_orders": overview["total_sell_orders"],
        # Performance flat aliases
        "total_realized_net_pnl": performance["total_realized_net_pnl_usdt"],
        "unrealized_pnl": performance["unrealized_pnl_usdt"],
        "daily_pnl": performance["daily_pnl_usdt"],
        "weekly_pnl": performance["weekly_pnl_usdt"],
        "monthly_pnl": performance["monthly_pnl_usdt"],
        "total_trading_fees": performance["total_trading_fees_usdt"],
        "win_rate": performance["win_rate"],
        "win_rate_pct": performance["win_rate_pct"],
        "profit_factor": performance["profit_factor"],
        "profit_factor_display": performance["profit_factor_display"],
        "maximum_drawdown": performance["maximum_drawdown_pct"],
        "trading_mode": st.get("trading_mode"),
        "symbol": st.get("symbol"),
        "price": st.get("price"),
        "signal": (st.get("signal") or {}).get("action"),
        "running": st.get("running"),
        "live_orders_allowed": (st.get("security") or {}).get("live_orders_allowed"),
        "api_ok": (st.get("api_monitor") or {}).get("ok"),
        "cycle": st.get("cycle"),
        "spot_only": True,
    }
