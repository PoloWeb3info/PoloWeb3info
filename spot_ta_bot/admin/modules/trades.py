"""Admin: PRD §16 Trade Management page."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import require_admin
from spot_ta_bot.modules.trade_management import (
    ADMIN_ACTIONS,
    DISPLAY_FIELDS,
    TradeManagementConfig,
    TradeManagementEngine,
)

router = APIRouter(prefix="/api/admin/trades", tags=["Admin: Trade Management"])


def _eng() -> TradeManagementEngine:
    return TradeManagementEngine(TradeManagementConfig())


@router.get("/")
async def trades(_: None = Depends(require_admin)) -> dict:
    eng = _eng()
    snap = eng.snapshot()
    return {
        "module": "trades",
        "ok": True,
        "prd_section": 16,
        "title": "Trade Management",
        "section": "16_trade_management_page",
        **snap,
        "features": [
            "open_positions",
            "pending_orders",
            "completed_trades",
            "cancelled_orders",
            "rejected_orders",
            "partial_fills",
            "view_trade_details",
            "cancel_pending_entry",
            "pause_new_entries",
            "request_simulated_exit",
            "view_chart",
            "view_signal_snapshot",
            "export_trade_history",
            "permissioned_audited_actions",
        ],
    }


@router.get("/catalog")
async def trades_catalog(_: None = Depends(require_admin)) -> dict:
    return {"module": "trades", **_eng().catalog()}


@router.get("/details/{trade_id:path}")
async def trade_details(trade_id: str, _: None = Depends(require_admin)) -> dict:
    """``:path`` allows ids that embed symbols with ``/`` (e.g. reject_BTC/USDT_…)."""
    return {"module": "trades", **_eng().trade_details(trade_id)}


@router.get("/audit")
async def trades_audit(_: None = Depends(require_admin), limit: int = Query(default=100, ge=1, le=500)) -> dict:
    return {"module": "trades", **_eng().audit_log(limit=limit)}


@router.get("/export")
async def export_trades(
    _: None = Depends(require_admin),
    fmt: str = Query(default="json"),
    note: str = Query(default="export"),
) -> Response:
    result = _eng().run_action(
        action="export_trade_history",
        actor="admin",
        note=note or "export",
        export_format=fmt,
    )
    if not result.get("ok"):
        return Response(
            content=str(result.get("reason") or "export_failed"),
            media_type="text/plain",
            status_code=403 if "permission" in str(result.get("reason")) else 400,
        )
    content = result.get("content") or ""
    filename = result.get("filename") or "trade_history.json"
    media = "text/csv" if (fmt or "").lower() == "csv" else "application/json"
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class TradeActionBody(BaseModel):
    action: str = Field(..., description="Trade management action id")
    note: str = ""
    actor: str = "admin"
    order_id: str | None = None
    trade_id: str | None = None
    signal_id: str | None = None
    symbol: str | None = None
    export_format: str = "json"


@router.post("/action")
async def trade_action(body: TradeActionBody, _: None = Depends(require_admin)) -> dict:
    """Administrative actions — permission-checked and audited."""
    result = _eng().run_action(
        action=body.action,
        actor=body.actor,
        note=body.note,
        order_id=body.order_id,
        trade_id=body.trade_id,
        signal_id=body.signal_id,
        symbol=body.symbol,
        export_format=body.export_format,
    )
    return {
        "module": "trades",
        "section": "16_trade_management_page",
        "actions_catalog": list(ADMIN_ACTIONS),
        "display_fields": list(DISPLAY_FIELDS),
        **result,
    }
