"""PRD §12 — Stop-Loss and Take-Profit Engine (admin)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.stop_take import (
    STOP_LOSS_MODES,
    TAKE_PROFIT_FEATURES,
    PaperRiskLimits,
    StopTakeConfig,
    evaluate_paper_risk_gates,
    plan_stop_take,
)
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/stop-take", tags=["Admin: Stop-Take Engine §12"])


@router.get("/")
async def stop_take_overview(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    cfg = StopTakeConfig()
    return {
        "ok": True,
        "module": "stop_take",
        "section": "12_stop_loss_and_take_profit_engine",
        "supported_stop_modes": list(STOP_LOSS_MODES),
        "supported_take_profit_features": list(TAKE_PROFIT_FEATURES),
        "config": cfg.as_dict(),
        "paper_limits": PaperRiskLimits().as_dict(),
        "status": st.get("stop_take_engine"),
        "protection_and_exit": st.get("protection_and_exit"),
        "features": [
            "fixed_percentage_stop_loss",
            "atr_based_stop_loss",
            "swing_low_based_stop_loss",
            "regression_structure_based_stop_loss",
            "fixed_risk_reward_target",
            "partial_take_profit",
            "trailing_stop",
            "break_even_stop",
            "oco_protective_orders",
            "paper_limits_before_live",
            "spot_only_never_short",
        ],
        "hard_rule": "spot_only_never_short;paper_limits_before_live",
        "note": (
            "Initial paper-trading limits must be validated before any live-mode consideration. "
            "Spot-only: may sell inventory, never open a short."
        ),
    }


@router.get("/plan")
async def stop_take_plan_live(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    existing = st.get("stop_take_engine")
    if existing and existing.get("stop_loss_price") is not None:
        return {
            "ok": True,
            "module": "stop_take",
            "section": "12_stop_loss_and_take_profit_engine",
            "plan": existing,
            "places_order": False,
            "hard_rule": "spot_only_never_short;paper_limits_before_live",
        }

    entry = float(
        ((st.get("protection_and_exit") or {}).get("actual_average_entry"))
        or ((st.get("fill_confirmation") or {}).get("average_fill_price"))
        or (st.get("price") or 0)
        or 0
    )
    atr = None
    ind = ((st.get("analysis") or {}).get("indicators") or {}).get("values") or {}
    if ind.get("atr") is not None:
        atr = float(ind["atr"])
    ms = (st.get("market") or {}).get("market_structure")
    reg = (st.get("analysis") or {}).get("regression")
    plan = plan_stop_take(
        entry_price=entry,
        cfg=StopTakeConfig(),
        atr=atr,
        market_structure=ms if isinstance(ms, dict) else None,
        regression=reg if isinstance(reg, dict) else None,
    )
    return {
        "ok": True,
        "module": "stop_take",
        "section": "12_stop_loss_and_take_profit_engine",
        "plan": plan.as_dict(),
        "places_order": False,
        "hard_rule": "spot_only_never_short;paper_limits_before_live",
    }


@router.get("/paper-limits")
async def paper_limits_live(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    bot = get_bot()
    limits = PaperRiskLimits()
    if bot is not None:
        gates = evaluate_paper_risk_gates(portfolio=bot.execution.portfolio, limits=limits)
    else:
        gates = {
            "ok": True,
            "allow_new_entry": True,
            "failed": [],
            "metrics": {},
            "limits": limits.as_dict(),
            "validated_for_live": False,
        }
    return {
        "ok": True,
        "module": "stop_take",
        "section": "12_stop_loss_and_take_profit_engine",
        "paper_risk_gates": gates,
        "status_block": (st.get("stop_take_engine") or {}).get("paper_risk_gates"),
        "hard_rule": "paper_limits_must_validate_before_live",
        "note": "Initial paper-trading limits. Must be validated before any live-mode consideration.",
    }
