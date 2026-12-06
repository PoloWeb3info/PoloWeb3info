"""PRD §20 — Security and Failure Management admin module."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.admin.security_deps import require_secure
from spot_ta_bot.modules.security_failure import SecurityFailureEngine, full_catalog, register_client_order_id
from spot_ta_bot.modules.security_failure.auth import (
    create_session,
    destroy_session,
    disable_totp,
    enable_totp,
    password_strength,
    set_allowed_ips,
    totp_enabled,
    verify_totp,
)
from spot_ta_bot.modules.security_failure.ops import (
    check_clock_synchronization,
    create_database_backup,
    reconcile_on_startup,
)
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/security-failure", tags=["Admin: Security Failure §20"])


def _engine() -> SecurityFailureEngine:
    bot = get_bot()
    if bot is not None and hasattr(bot, "backend") and hasattr(bot.backend, "security_failure"):
        return bot.backend.security_failure
    return SecurityFailureEngine()


def _eval_now() -> dict:
    eng = _engine()
    st = current_status()
    api = st.get("api_monitor") or {}
    ws = (st.get("backend_engines") or {}).get("websocket_manager") or st.get("websocket") or {}
    return eng.evaluate(
        api_monitor=api if isinstance(api, dict) else {},
        websocket=ws if isinstance(ws, dict) else {},
        last_price_ts=st.get("updated_at") or api.get("last_ok_ts"),
        risk_ok=None if st.get("risk") is None else bool((st.get("risk") or {}).get("allow", True)),
        protection_verified=None,
    )


@router.get("/")
async def security_failure_overview(_: None = Depends(require_admin)) -> dict:
    return {**_engine().admin_overview(), "live_evaluate": _eval_now()}


@router.get("/catalog")
async def security_failure_catalog(_: None = Depends(require_admin)) -> dict:
    return full_catalog()


@router.get("/gates")
async def security_failure_gates(_: None = Depends(require_admin)) -> dict:
    return {"ok": True, "section": "20_security_and_failure_management", "evaluate": _eval_now()}


@router.get("/clock")
async def security_failure_clock(_: None = Depends(require_admin)) -> dict:
    return {"ok": True, "section": "20_security_and_failure_management", "clock": check_clock_synchronization()}


@router.post("/backup")
async def security_failure_backup(_: dict = Depends(require_secure("api.catalog.read", mutating=True))) -> dict:
    # reuse catalog permission for ops; admin role required via require_secure default
    return {"ok": True, "section": "20_security_and_failure_management", "backup": create_database_backup()}


@router.post("/reconcile")
async def security_failure_reconcile(_: dict = Depends(require_secure("bot.control", mutating=True))) -> dict:
    return reconcile_on_startup()


class TotpEnableBody(BaseModel):
    secret: str | None = None


class TotpVerifyBody(BaseModel):
    code: str = Field(..., min_length=6, max_length=8)


@router.post("/totp/enable")
async def totp_enable(
    body: TotpEnableBody = TotpEnableBody(),
    _: dict = Depends(require_secure("api.catalog.read", mutating=True)),
) -> dict:
    return enable_totp(secret=body.secret)


@router.post("/totp/disable")
async def totp_disable(_: dict = Depends(require_secure("api.catalog.read", mutating=True))) -> dict:
    return disable_totp()


@router.post("/totp/verify")
async def totp_verify(body: TotpVerifyBody, _: None = Depends(require_admin)) -> dict:
    from spot_ta_bot.modules.security_failure.auth import totp_secret

    secret = totp_secret()
    ok = verify_totp(secret, body.code) if secret else False
    return {"ok": ok, "totp_enabled": totp_enabled(), "verified": ok}


class SessionBody(BaseModel):
    role: str | None = Field(default=None, max_length=32)


@router.post("/session")
async def open_session(
    request: Request,
    body: SessionBody = SessionBody(),
    _: None = Depends(require_admin),
) -> dict:
    ip = request.client.host if request.client else None
    return create_session(role=body.role, ip=ip)


@router.post("/session/logout")
async def close_session(
    x_admin_session: str | None = Header(default=None),
    _: None = Depends(require_admin),
) -> dict:
    return destroy_session(x_admin_session)


class IpBody(BaseModel):
    allowed_ips: list[str] = Field(default_factory=list)


@router.put("/ip-allowlist")
async def put_ip_allowlist(
    body: IpBody,
    _: dict = Depends(require_secure("api.catalog.read", mutating=True)),
) -> dict:
    return set_allowed_ips(body.allowed_ips)


class DupCheckBody(BaseModel):
    client_order_id: str = Field(..., min_length=1, max_length=64)


@router.post("/duplicate-order-check")
async def duplicate_order_check(
    body: DupCheckBody,
    _: dict = Depends(require_secure("trades.read", mutating=True)),
) -> dict:
    return register_client_order_id(body.client_order_id)


@router.get("/password-policy")
async def password_policy_check(_: None = Depends(require_admin)) -> dict:
    import os

    pw = os.getenv("ADMIN_PASSWORD") or os.getenv("CONTROL_PANEL_PASSWORD") or "change-me"
    return {"ok": True, "policy": password_strength(pw)}
