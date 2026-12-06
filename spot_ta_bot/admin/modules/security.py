"""Admin Security Settings — live gate status + §20 control summary."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.security_failure.auth import auth_capabilities, password_strength
from spot_ta_bot.modules.security_failure.catalog import CRITICAL_FAILURE_RULES, SECURITY_CONTROLS
from spot_ta_bot.modules.security_failure.failure import evaluate_failure_gates, failure_state_snapshot
from spot_ta_bot.security import security_state

router = APIRouter(prefix="/api/admin/security", tags=["Admin: Security Settings"])


@router.get("/")
async def security(_: None = Depends(require_admin)) -> dict:
    import os

    sec = security_state()
    st = current_status()
    api = st.get("api_monitor") or {}
    ws = (st.get("backend_engines") or {}).get("websocket_manager") or st.get("websocket") or {}
    gates = evaluate_failure_gates(
        api_monitor=api if isinstance(api, dict) else {},
        websocket=ws if isinstance(ws, dict) else {},
        last_price_ts=st.get("updated_at") or api.get("last_ok_ts"),
    )
    pw = os.getenv("ADMIN_PASSWORD") or os.getenv("CONTROL_PANEL_PASSWORD") or "change-me"
    return {
        "module": "security",
        "ok": True,
        "section": "20_security_and_failure_management",
        "security_is_mandatory": True,
        "live_orders_allowed": sec.live_orders_allowed,
        "reason": sec.reason,
        "legal_requirements_verified": sec.legal_requirements_verified,
        "live_trading_enabled_flag": sec.live_trading_enabled_flag,
        "api_key_present": sec.api_key_present,
        "api_secret_present": sec.api_secret_present,
        "withdraw_permission_forbidden": sec.withdraw_permission_forbidden,
        "spot_only": True,
        "api_monitor": st.get("api_monitor"),
        "auth_capabilities": auth_capabilities(),
        "password_policy": password_strength(pw),
        "failure_gates": gates.as_dict(),
        "failure_state": failure_state_snapshot(),
        "controls": [c["id"] for c in SECURITY_CONTROLS],
        "critical_failure_rules": [r["id"] for r in CRITICAL_FAILURE_RULES],
        "related_module": "/api/admin/security-failure/",
        "policy": [
            "Security is mandatory",
            "Live trading disabled until legal requirements independently verified",
            "Withdraw permissions must never be granted to bot API keys",
            "Admin password required for all /api/admin/* routes",
            "Never automatically enable live trading after a restart",
            "Stale market data disables new signals; disconnect disables new entries",
        ],
    }
