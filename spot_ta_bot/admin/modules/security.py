from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.security import security_state

router = APIRouter(prefix="/api/admin/security", tags=["Admin: Security Settings"])


@router.get("/")
async def security(_: None = Depends(require_admin)) -> dict:
    sec = security_state()
    st = current_status()
    return {
        "module": "security",
        "ok": True,
        "live_orders_allowed": sec.live_orders_allowed,
        "reason": sec.reason,
        "legal_requirements_verified": sec.legal_requirements_verified,
        "live_trading_enabled_flag": sec.live_trading_enabled_flag,
        "api_key_present": sec.api_key_present,
        "api_secret_present": sec.api_secret_present,
        "withdraw_permission_forbidden": sec.withdraw_permission_forbidden,
        "spot_only": True,
        "api_monitor": st.get("api_monitor"),
        "policy": [
            "Live trading disabled until legal requirements independently verified",
            "Withdraw permissions must never be granted to bot API keys",
            "Admin password required for all /api/admin/* routes",
        ],
    }
