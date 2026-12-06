"""PRD §25 — Important Development Instructions admin module."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import require_admin
from spot_ta_bot.admin.security_deps import require_secure
from spot_ta_bot.modules.development_instructions import (
    DevelopmentInstructionsEngine,
    evaluate_instructions,
    full_catalog,
)
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(
    prefix="/api/admin/development-instructions",
    tags=["Admin: Development Instructions §25"],
)


def _engine() -> DevelopmentInstructionsEngine:
    bot = get_bot()
    if bot is not None and hasattr(bot, "backend") and hasattr(bot.backend, "development_instructions"):
        return bot.backend.development_instructions
    return DevelopmentInstructionsEngine()


@router.get("/")
async def development_instructions_overview(_: None = Depends(require_admin)) -> dict:
    return {**_engine().admin_overview(), "live_evaluate": _engine().evaluate()}


@router.get("/catalog")
async def development_instructions_catalog(_: None = Depends(require_admin)) -> dict:
    return full_catalog()


@router.get("/evaluate")
async def development_instructions_evaluate(
    _: dict = Depends(require_secure("permissions.read")),
) -> dict:
    return evaluate_instructions()


@router.get("/final-objective")
async def development_instructions_final_objective(_: None = Depends(require_admin)) -> dict:
    cat = full_catalog()
    return {
        "ok": True,
        "section": "25_important_development_instructions",
        "final_objective": cat["final_objective"],
        "priorities": cat["priorities"],
        "evaluation_metrics": cat["evaluation_metrics"],
        "not_a_simple_rsi_buy_sell_bot": True,
        "never_promise_profitability": True,
        "spot_only": True,
    }
