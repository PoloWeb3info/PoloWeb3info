"""Admin Panel §3.2 — Trading Control Center."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import require_admin
from spot_ta_bot.modules.trading_control import ACTIONS, apply_action, control_state

router = APIRouter(prefix="/api/admin/trading-control", tags=["Admin: Trading Control Center"])


class ControlAction(BaseModel):
    action: str = Field(..., description="Trading control action id")
    policy: str | None = None
    reason: str = ""


@router.get("/")
async def get_trading_control(_: None = Depends(require_admin)) -> dict:
    state = control_state()
    return {
        "module": "trading_control",
        "ok": True,
        "section": "3.2_trading_control_center",
        "title": "Trading Control Center",
        **state,
    }


@router.post("/")
async def post_trading_control(body: ControlAction, _: None = Depends(require_admin)) -> dict:
    result = apply_action(body.action, policy=body.policy, reason=body.reason)
    return {
        "module": "trading_control",
        "section": "3.2_trading_control_center",
        **result,
    }


@router.get("/actions")
async def list_actions(_: None = Depends(require_admin)) -> dict:
    return {"ok": True, "actions": list(ACTIONS)}
