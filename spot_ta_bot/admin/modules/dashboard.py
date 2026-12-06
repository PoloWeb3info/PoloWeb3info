from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin

router = APIRouter(prefix="/api/admin/dashboard", tags=["Admin: Dashboard"])


@router.get("/")
async def dashboard(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    return {
        "module": "dashboard",
        "ok": True,
        "equity_usdt": (st.get("capital") or {}).get("equity_usdt"),
        "trading_mode": st.get("trading_mode"),
        "symbol": st.get("symbol"),
        "price": st.get("price"),
        "signal": (st.get("signal") or {}).get("action"),
        "running": st.get("running"),
        "live_orders_allowed": (st.get("security") or {}).get("live_orders_allowed"),
        "api_ok": (st.get("api_monitor") or {}).get("ok"),
        "cycle": st.get("cycle"),
    }
