from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.strategy_controls import load_controls

router = APIRouter(prefix="/api/admin/paper-trading", tags=["Admin: Paper Trading"])


@router.get("/")
async def paper_trading(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    ctrl = load_controls()
    return {
        "module": "paper_trading",
        "ok": True,
        "enabled": ctrl.paper_trading_enabled and ctrl.master_enabled,
        "controls": ctrl.as_dict(),
        "trading_mode": st.get("trading_mode"),
        "effective_execution_mode": st.get("effective_execution_mode"),
        "equity_usdt": (st.get("capital") or {}).get("equity_usdt"),
        "last_execution": st.get("execution"),
    }
