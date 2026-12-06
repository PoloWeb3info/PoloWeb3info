"""PRD §24 — Final Acceptance Criteria admin module."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import require_admin
from spot_ta_bot.admin.security_deps import require_secure
from spot_ta_bot.modules.acceptance_criteria import (
    AcceptanceCriteriaEngine,
    evaluate_acceptance,
    full_catalog,
)
from spot_ta_bot.runtime_registry import get_bot
from spot_ta_bot.security import security_state

router = APIRouter(prefix="/api/admin/acceptance-criteria", tags=["Admin: Acceptance Criteria §24"])


def _engine() -> AcceptanceCriteriaEngine:
    bot = get_bot()
    if bot is not None and hasattr(bot, "backend") and hasattr(bot.backend, "acceptance_criteria"):
        return bot.backend.acceptance_criteria
    return AcceptanceCriteriaEngine()


@router.get("/")
async def acceptance_criteria_overview(_: None = Depends(require_admin)) -> dict:
    return {**_engine().admin_overview(), "live_evaluate": _engine().evaluate()}


@router.get("/catalog")
async def acceptance_criteria_catalog(_: None = Depends(require_admin)) -> dict:
    return full_catalog()


@router.get("/evaluate")
async def acceptance_criteria_evaluate(
    _: dict = Depends(require_secure("permissions.read")),
) -> dict:
    return evaluate_acceptance()


@router.get("/live-gate")
async def acceptance_criteria_live_gate(_: None = Depends(require_admin)) -> dict:
    sec = security_state()
    return {
        "ok": True,
        "section": "24_final_acceptance_criteria",
        "criterion": 16,
        "id": "live_disabled_until_legal_approval",
        "live_orders_allowed": sec.live_orders_allowed,
        "live_block_reason": sec.reason,
        "legal_requirements_verified": sec.legal_requirements_verified,
        "live_trading_enabled_flag": sec.live_trading_enabled_flag,
        "satisfied": not sec.live_orders_allowed,
        "hard_rule": "live_trading_disabled_until_legal_and_independent_approval",
        "note": (
            "Live Trading is disabled until legal authorization and "
            "independent approval are satisfied."
        ),
    }
