from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin

router = APIRouter(prefix="/api/admin/risk", tags=["Admin: Risk Management"])


@router.get("/")
async def risk(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    return {
        "module": "risk",
        "ok": True,
        "risk": st.get("risk"),
        "capital": st.get("capital"),
        "primary_objective": st.get("primary_objective"),
        "drawdown_pct": (st.get("risk") or {}).get("drawdown_pct"),
    }
