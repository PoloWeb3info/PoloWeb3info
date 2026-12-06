from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin

router = APIRouter(prefix="/api/admin/signals", tags=["Admin: Signal Management"])


@router.get("/")
async def signals(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    return {
        "module": "signals",
        "ok": True,
        "signal": st.get("signal"),
        "symbol": st.get("symbol"),
        "price": st.get("price"),
        "required_confirmations": (st.get("signal") or {}).get("required_confirmations"),
    }
