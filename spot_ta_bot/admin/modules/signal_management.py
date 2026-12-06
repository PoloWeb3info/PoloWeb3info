"""Admin: PRD §15 Signal Management page."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.signal_management import (
    DISPLAY_FIELDS,
    SIGNAL_STATUSES,
    SignalManagementConfig,
    SignalManagementEngine,
)

router = APIRouter(prefix="/api/admin/signal-management", tags=["Admin: Signal Management"])


def _eng() -> SignalManagementEngine:
    return SignalManagementEngine(SignalManagementConfig())


@router.get("/")
async def signal_management_page(_: None = Depends(require_admin)) -> dict:
    eng = _eng()
    listed = eng.list_signals(limit=100)
    st = current_status()
    return {
        "module": "signal_management",
        "ok": True,
        "prd_section": 15,
        "section": "15_admin_signal_management_page",
        "title": "Signal Management",
        "statuses": list(SIGNAL_STATUSES),
        "display_fields": list(DISPLAY_FIELDS),
        "config": SignalManagementConfig().as_dict(),
        "hard_rule": "never_silently_change_historical_signal_after_execution;changes_must_be_logged",
        "count": listed.get("count"),
        "signals": listed.get("signals"),
        "live_signal": st.get("signal"),
        "features": [
            "dedicated_signal_management_page",
            "acceptance_rejection_inspect",
            "audited_admin_changes",
            "immutable_after_paper_execution",
        ],
    }


@router.get("/signals")
async def list_signals(
    _: None = Depends(require_admin),
    status: str | None = Query(default=None),
    symbol: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    return {"module": "signal_management", **_eng().list_signals(status=status, symbol=symbol, limit=limit)}


@router.get("/signals/{signal_id}")
async def get_signal(signal_id: str, _: None = Depends(require_admin)) -> dict:
    row = _eng().get_signal(signal_id)
    if not row:
        return {"ok": False, "module": "signal_management", "reason": "signal_not_found", "signal_id": signal_id}
    return {"ok": True, "module": "signal_management", "signal": row}


@router.get("/signals/{signal_id}/decision")
async def inspect_decision(signal_id: str, _: None = Depends(require_admin)) -> dict:
    """Inspect why a signal was accepted or rejected."""
    return {"module": "signal_management", **_eng().inspect_decision(signal_id)}


@router.get("/audit")
async def audit_log(
    _: None = Depends(require_admin),
    signal_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    return {"module": "signal_management", **_eng().audit_log(signal_id=signal_id, limit=limit)}


class AdminChangeBody(BaseModel):
    action: str = Field(..., description="cancel|expire|annotate|edit")
    note: str = Field(..., min_length=1, description="Required audit note")
    actor: str = Field(default="admin")
    fields: dict[str, Any] = Field(default_factory=dict)


@router.post("/signals/{signal_id}/change")
async def admin_change(signal_id: str, body: AdminChangeBody, _: None = Depends(require_admin)) -> dict:
    """Mutate a signal — always logged. Post-execution core history is immutable."""
    result = _eng().admin_change(
        signal_id=signal_id,
        actor=body.actor,
        action=body.action,
        note=body.note,
        fields=body.fields,
    )
    return {"module": "signal_management", **result}
