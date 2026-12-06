from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin

router = APIRouter(prefix="/api/admin/chart-analysis", tags=["Admin: Chart Analysis"])


@router.get("/")
async def chart_analysis(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    analysis = st.get("analysis") or {}
    return {
        "module": "chart_analysis",
        "ok": True,
        "symbol": st.get("symbol"),
        "price": st.get("price"),
        "ready": analysis.get("ready"),
        "indicators": analysis.get("indicators"),
        "regression": analysis.get("regression"),
        "market": st.get("market"),
        "note": analysis.get("note"),
    }
