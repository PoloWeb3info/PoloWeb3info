from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin

router = APIRouter(prefix="/api/admin/trades", tags=["Admin: Trade Management"])


@router.get("/")
async def trades(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    fills = (st.get("analytics") or {}).get("recent_fills") or []
    return {
        "module": "trades",
        "ok": True,
        "last_execution": st.get("execution"),
        "open_position": (st.get("analytics") or {}).get("open_position"),
        "fill_count": (st.get("analytics") or {}).get("fill_count"),
        "round_trips": (st.get("analytics") or {}).get("round_trips"),
        "recent_fills": fills,
        "mode": st.get("effective_execution_mode") or st.get("trading_mode"),
        "note": "Live order placement remains disabled until legal verification.",
    }
