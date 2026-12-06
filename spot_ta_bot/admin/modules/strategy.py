from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from spot_ta_bot.admin.deps import require_admin
from spot_ta_bot.modules.strategy_controls import load_controls, save_controls
from spot_ta_bot.security import security_state

router = APIRouter(prefix="/api/admin/strategy", tags=["Admin: Strategy Management"])


class StrategyUpdate(BaseModel):
    master_enabled: bool | None = None
    signal_strategy_enabled: bool | None = None
    auto_execute_enabled: bool | None = None
    sl_tp_enabled: bool | None = None
    backtest_enabled: bool | None = None
    paper_trading_enabled: bool | None = None
    live_strategy_enabled: bool | None = None


@router.get("/")
async def get_strategy(_: None = Depends(require_admin)) -> dict:
    return {"module": "strategy", "ok": True, "controls": load_controls().as_dict()}


@router.post("/")
async def set_strategy(body: StrategyUpdate, _: None = Depends(require_admin)) -> dict:
    ctrl = load_controls()
    data = body.model_dump(exclude_none=True)
    if data.get("live_strategy_enabled") is True and not security_state().live_orders_allowed:
        raise HTTPException(status_code=403, detail="Live strategy blocked by security/legal gate")
    for k, v in data.items():
        setattr(ctrl, k, v)
    save_controls(ctrl)
    return {"module": "strategy", "ok": True, "controls": ctrl.as_dict()}
