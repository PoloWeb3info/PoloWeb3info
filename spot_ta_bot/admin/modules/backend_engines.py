"""Admin discovery for Backend Engine B modules."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.engines import BACKEND_ENGINES

router = APIRouter(prefix="/api/admin/backend-engines", tags=["Admin: Backend Engines"])


@router.get("/")
async def backend_engines(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    return {
        "module": "backend_engines",
        "ok": True,
        "count": len(BACKEND_ENGINES),
        "engines": list(BACKEND_ENGINES),
        "runtime": st.get("backend_engines"),
        "websocket": st.get("websocket"),
        "fees": st.get("fees"),
        "trade_monitor": st.get("trade_monitor"),
    }
