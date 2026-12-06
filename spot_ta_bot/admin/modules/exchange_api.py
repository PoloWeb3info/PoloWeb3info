from __future__ import annotations

import os

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.security import security_state

router = APIRouter(prefix="/api/admin/exchange-api", tags=["Admin: Exchange API"])


@router.get("/")
async def exchange_api(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    sec = security_state()
    return {
        "module": "exchange_api",
        "ok": True,
        "exchange": st.get("exchange") or "binance",
        "market_type": "spot",
        "api_monitor": st.get("api_monitor"),
        "api_key_present": sec.api_key_present,
        "api_secret_present": sec.api_secret_present,
        "key_hint": ("****" + (os.getenv("BINANCE_API_KEY") or "")[-4:]) if sec.api_key_present else None,
        "withdraw_permission_forbidden": True,
        "live_orders_allowed": sec.live_orders_allowed,
        "note": "Secrets never returned. Live trading gated by legal/security settings.",
    }
