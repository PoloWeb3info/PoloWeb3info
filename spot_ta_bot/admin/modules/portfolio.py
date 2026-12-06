from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin

router = APIRouter(prefix="/api/admin/portfolio", tags=["Admin: Portfolio Management"])


@router.get("/")
async def portfolio(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    return {
        "module": "portfolio",
        "ok": True,
        "capital": st.get("capital"),
        "open_position": (st.get("analytics") or {}).get("open_position"),
        "spot_only": True,
        "starting_capital_usdt": st.get("simulation_capital_usdt"),
    }
