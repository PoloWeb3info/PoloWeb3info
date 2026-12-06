"""PRD §23 — Development Phases admin module."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import require_admin
from spot_ta_bot.admin.security_deps import require_secure
from spot_ta_bot.modules.development_phases import (
    DevelopmentPhasesEngine,
    evaluate_phase_coverage,
    full_catalog,
)
from spot_ta_bot.runtime_registry import get_bot
from spot_ta_bot.security import security_state

router = APIRouter(prefix="/api/admin/development-phases", tags=["Admin: Development Phases §23"])


def _engine() -> DevelopmentPhasesEngine:
    bot = get_bot()
    if bot is not None and hasattr(bot, "backend") and hasattr(bot.backend, "development_phases"):
        return bot.backend.development_phases
    return DevelopmentPhasesEngine()


@router.get("/")
async def development_phases_overview(_: None = Depends(require_admin)) -> dict:
    return {**_engine().admin_overview(), "live_evaluate": _engine().evaluate()}


@router.get("/catalog")
async def development_phases_catalog(_: None = Depends(require_admin)) -> dict:
    return full_catalog()


@router.get("/coverage")
async def development_phases_coverage(
    _: dict = Depends(require_secure("permissions.read")),
) -> dict:
    return evaluate_phase_coverage()


@router.get("/live-lock")
async def development_phases_live_lock(_: None = Depends(require_admin)) -> dict:
    sec = security_state()
    return {
        "ok": True,
        "section": "23_development_phases",
        "phase": 8,
        "deliverable": "live_mode_locked",
        "live_orders_allowed": sec.live_orders_allowed,
        "live_block_reason": sec.reason,
        "legal_requirements_verified": sec.legal_requirements_verified,
        "live_trading_enabled_flag": sec.live_trading_enabled_flag,
        "live_mode_locked_unless_independently_approved": True,
        "never_auto_enable_live_after_restart": True,
        "hard_rule": "live_mode_remains_locked_unless_independently_approved",
        "note": "Live mode remains locked unless independently approved.",
    }
