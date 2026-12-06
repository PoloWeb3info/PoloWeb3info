from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin

router = APIRouter(prefix="/api/admin/regression", tags=["Admin: Regression Trend Engine"])


@router.get("/")
async def regression(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    reg = (st.get("analysis") or {}).get("regression") or {}
    return {
        "module": "regression",
        "ok": True,
        "symbol": st.get("symbol"),
        "trend": reg.get("trend"),
        "slope_bps_per_bar": reg.get("slope_bps_per_bar"),
        "trendline": reg.get("trendline"),
        "channel": reg.get("channel"),
        "channel_position": reg.get("channel_position"),
        "near_lower": reg.get("near_lower"),
        "near_upper": reg.get("near_upper"),
    }
