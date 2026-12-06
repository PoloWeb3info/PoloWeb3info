"""Admin Panel §3.3 — Exchange API Management (Binance)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.admin.security_deps import require_secure
from spot_ta_bot.modules import exchange_credentials as creds
from spot_ta_bot.security import security_state

router = APIRouter(prefix="/api/admin/exchange-api", tags=["Admin: Exchange API"])


class ConnectBody(BaseModel):
    api_name: str = Field(default="Binance Spot")
    api_key: str
    api_secret: str


class RotateBody(BaseModel):
    api_key: str
    api_secret: str
    api_name: str | None = None


class ActionBody(BaseModel):
    action: str


def _scrub(obj: dict) -> dict:
    """Ensure no credential material leaks into responses."""
    banned = {
        "api_key",
        "api_secret",
        "apiKey",
        "apiSecret",
        "secret",
        "api_key_encrypted",
        "api_secret_encrypted",
        "BINANCE_API_KEY",
        "BINANCE_API_SECRET",
    }

    def walk(v):
        if isinstance(v, dict):
            return {k: walk(val) for k, val in v.items() if k not in banned}
        if isinstance(v, list):
            return [walk(i) for i in v]
        return v

    return walk(obj)


@router.get("/")
async def get_exchange_api(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    sec = security_state()
    view = creds.public_view()
    return _scrub(
        {
            "module": "exchange_api",
            "ok": True,
            "section": "3.3_exchange_api_management",
            "title": "Exchange API Management",
            "exchange": st.get("exchange") or "binance",
            "market_type": "spot",
            "settings": view,
            # flat fields for UI
            "api_name": view.get("api_name"),
            "api_key_hint": view.get("api_key_hint"),
            "connection_status": view.get("connection_status"),
            "last_successful_connection": view.get("last_successful_connection"),
            "permission_status": view.get("permission_status"),
            "ip_restriction_status": view.get("ip_restriction_status"),
            "last_api_error": view.get("last_api_error"),
            "api_monitor": st.get("api_monitor"),
            "withdraw_permission_forbidden": True,
            "live_orders_allowed": sec.live_orders_allowed,
            "live_block_reason": sec.reason,
            "public_market_data_without_credentials": True,
            "actions": [
                "connect_api",
                "verify_connection",
                "test_account_access",
                "live_balances",
                "disconnect_api",
                "rotate_credentials",
            ],
            "note": "Secrets never returned. Live trading gated by legal/security settings.",
        }
    )


@router.post("/connect")
async def connect_api(
    body: ConnectBody,
    _: dict = Depends(require_secure("api.credentials.write", mutating=True, high_risk=True)),
) -> dict:
    try:
        creds.store_credentials(api_name=body.api_name, api_key=body.api_key, api_secret=body.api_secret)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # auto-verify after connect
    result = creds.verify_connection()
    return _scrub({"ok": True, "action": "connect_api", **result})


@router.post("/verify")
async def verify_connection(_: dict = Depends(require_secure("api.catalog.read", mutating=True))) -> dict:
    result = creds.verify_connection()
    return _scrub({"ok": bool(result.get("ok")), "action": "verify_connection", **result})


@router.post("/test-account")
async def test_account_access(_: dict = Depends(require_secure("api.catalog.read", mutating=True))) -> dict:
    result = creds.test_account_access()
    return _scrub({"ok": bool(result.get("ok")), "action": "test_account_access", **result})


@router.get("/live-balances")
async def live_balances(_: None = Depends(require_admin)) -> dict:
    """Read-only Binance spot balances for Admin dashboard (does not unlock live orders)."""
    st = current_status()
    symbol = str(st.get("symbol") or "BTC/USDT")
    base = symbol.split("/")[0] if "/" in symbol else None
    snap = creds.fetch_live_spot_balances(force=True, quote_asset="USDT", base_asset=base)
    return _scrub(
        {
            "ok": bool(snap.get("ok")),
            "action": "live_balances",
            "module": "exchange_api",
            "symbol": symbol,
            "price": st.get("price"),
            **snap,
            "live_orders_allowed": security_state().live_orders_allowed,
            "note": "Display-only live balances; order placement remains legally gated",
        }
    )


@router.post("/disconnect")
async def disconnect_api(
    _: dict = Depends(require_secure("api.credentials.write", mutating=True, high_risk=True)),
) -> dict:
    view = creds.public_view(creds.clear_credentials())
    return _scrub({"ok": True, "action": "disconnect_api", "view": view})


@router.post("/rotate")
async def rotate_credentials(
    body: RotateBody,
    _: dict = Depends(require_secure("api.credentials.write", mutating=True, high_risk=True)),
) -> dict:
    try:
        creds.rotate_credentials(api_key=body.api_key, api_secret=body.api_secret, api_name=body.api_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result = creds.verify_connection()
    return _scrub({"ok": True, "action": "rotate_credentials", **result})


@router.post("/")
async def post_action(
    body: ActionBody,
    _: dict = Depends(require_secure("api.catalog.read", mutating=True)),
) -> dict:
    """Dispatch by action name (UI convenience). Connect/rotate need dedicated bodies."""
    action = body.action.strip().lower()
    if action == "verify_connection":
        result = creds.verify_connection()
        return _scrub({"ok": bool(result.get("ok")), "action": "verify_connection", **result})
    if action == "test_account_access":
        result = creds.test_account_access()
        return _scrub({"ok": bool(result.get("ok")), "action": "test_account_access", **result})
    if action == "disconnect_api":
        # high-risk path must go through dedicated endpoint with confirmation
        raise HTTPException(
            status_code=400,
            detail="disconnect_api requires POST /disconnect with Super Admin + X-Confirm-High-Risk: CONFIRM",
        )
    raise HTTPException(
        status_code=400,
        detail="use /connect or /rotate with credentials; or verify_connection|test_account_access|disconnect_api",
    )
