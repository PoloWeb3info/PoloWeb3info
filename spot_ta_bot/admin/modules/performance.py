from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin

router = APIRouter(prefix="/api/admin/performance", tags=["Admin: Performance Analytics"])


@router.get("/")
async def performance(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    return {
        "module": "performance",
        "ok": True,
        "analytics": st.get("analytics"),
        "backtest": st.get("backtest"),
    }
