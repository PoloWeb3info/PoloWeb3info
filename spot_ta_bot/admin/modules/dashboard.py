"""Admin Panel §3.1 — Main Dashboard / Account Overview."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.account_overview import account_overview_from_status

router = APIRouter(prefix="/api/admin/dashboard", tags=["Admin: Dashboard"])


@router.get("/")
async def dashboard(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    overview = account_overview_from_status(st)
    return {
        "module": "dashboard",
        "ok": True,
        "section": "3.1_main_dashboard",
        "title": "Main Dashboard",
        "account_overview": overview,
        # flat aliases for simple clients / UI cards
        "initial_capital": overview["initial_capital_usdt"],
        "current_simulated_equity": overview["current_simulated_equity_usdt"],
        "available_balance": overview["available_balance_usdt"],
        "locked_balance": overview["locked_balance_usdt"],
        "active_positions": overview["active_positions"],
        "total_trades": overview["total_trades"],
        "total_buy_orders": overview["total_buy_orders"],
        "total_sell_orders": overview["total_sell_orders"],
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
