"""PRD §11 Step 6 — Fill Confirmation.

After order placement, wait for actual Binance execution events (sim: ledger fills).

Record:
- Actual filled quantity
- Average fill price
- Commission
- Commission asset
- Execution time
- Order status

A submitted order is not a completed trade.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FILL_RECORD_FIELDS: tuple[str, ...] = (
    "actual_filled_quantity",
    "average_fill_price",
    "commission",
    "commission_asset",
    "execution_time",
    "order_status",
)

FIELD_LABELS: dict[str, str] = {
    "actual_filled_quantity": "Actual filled quantity",
    "average_fill_price": "Average fill price",
    "commission": "Commission",
    "commission_asset": "Commission asset",
    "execution_time": "Execution time",
    "order_status": "Order status",
}


@dataclass
class FillConfirmation:
    confirmed: bool
    trade_completed: bool
    submitted_only: bool
    actual_filled_quantity: float = 0.0
    average_fill_price: float = 0.0
    commission: float = 0.0
    commission_asset: str = "USDT"
    execution_time: float | None = None
    execution_time_iso: str | None = None
    order_status: str = "NEW"
    order_id: str | None = None
    symbol: str | None = None
    side: str | None = None
    source: str = "none"
    events_waited: bool = False
    notes: list[str] = field(default_factory=list)
    section: str = "11_how_the_bot_should_place_a_trade"
    step: str = "6_fill_confirmation"
    note: str = "A submitted order is not a completed trade. Wait for actual execution events."

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "step": self.step,
            "confirmed": self.confirmed,
            "trade_completed": self.trade_completed,
            "submitted_only": self.submitted_only,
            "actual_filled_quantity": round(self.actual_filled_quantity, 8),
            "average_fill_price": round(self.average_fill_price, 8),
            "commission": round(self.commission, 8),
            "commission_asset": self.commission_asset,
            "execution_time": self.execution_time,
            "execution_time_iso": self.execution_time_iso,
            "order_status": self.order_status,
            "order_id": self.order_id,
            "symbol": self.symbol,
            "side": self.side,
            "source": self.source,
            "events_waited": self.events_waited,
            "recorded_fields": [
                {"id": f, "label": FIELD_LABELS.get(f, f)} for f in FILL_RECORD_FIELDS
            ],
            "notes": list(self.notes),
            "places_order": False,
            "note": self.note,
            "hard_rule": "submitted_order_is_not_completed_trade",
        }


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(ts)))
    except (TypeError, ValueError, OSError):
        return None


def _from_fill_dict(
    fill: dict[str, Any],
    *,
    order_id: str | None = None,
    order_status: str = "FILLED",
    source: str = "execution_fill",
) -> FillConfirmation:
    qty = float(fill.get("qty") or fill.get("executedQty") or fill.get("actual_filled_quantity") or 0)
    px = float(fill.get("price") or fill.get("avgPrice") or fill.get("average_fill_price") or 0)
    fee = float(fill.get("fee") or fill.get("commission") or 0)
    asset = str(fill.get("commission_asset") or fill.get("commissionAsset") or "USDT")
    ts = fill.get("ts") or fill.get("time") or fill.get("execution_time") or time.time()
    ts_f = float(ts) if ts is not None else None
    oid = order_id or fill.get("order_id") or fill.get("orderId")
    status = str(fill.get("order_status") or fill.get("status") or order_status)
    confirmed = qty > 0 and px > 0 and status.upper() in {"FILLED", "PARTIALLY_FILLED", "filled", "partial"}
    # Normalize status casing for display
    status_norm = status.upper() if status else "UNKNOWN"
    if status_norm == "FILLED" or status.lower() == "filled":
        status_norm = "FILLED"
    elif "PARTIAL" in status_norm:
        status_norm = "PARTIALLY_FILLED"

    return FillConfirmation(
        confirmed=confirmed,
        trade_completed=confirmed and status_norm == "FILLED",
        submitted_only=not confirmed,
        actual_filled_quantity=qty,
        average_fill_price=px,
        commission=fee,
        commission_asset=asset,
        execution_time=ts_f,
        execution_time_iso=_iso(ts_f),
        order_status=status_norm if confirmed else str(status or "NEW"),
        order_id=str(oid) if oid else None,
        symbol=str(fill.get("symbol") or "") or None,
        side=str(fill.get("side") or "") or None,
        source=source,
        events_waited=True,
        notes=["execution_event_recorded"] if confirmed else ["awaiting_execution_events"],
    )


def confirm_fill_from_execution(
    *,
    exec_result: dict[str, Any] | None = None,
    pending_tick: dict[str, Any] | None = None,
    portfolio_fills: list[dict[str, Any]] | None = None,
    order_placement: dict[str, Any] | None = None,
    commission_asset: str = "USDT",
) -> FillConfirmation:
    """Build fill confirmation from sim/live execution events — not from submit alone."""
    exec_result = exec_result or {}
    pending_tick = pending_tick or {}
    order_placement = order_placement or {}
    notes: list[str] = []

    # 1) Immediate fill from this cycle's execution
    fill = exec_result.get("fill")
    if isinstance(fill, dict) and float(fill.get("qty") or 0) > 0:
        conf = _from_fill_dict(
            {**fill, "commission_asset": fill.get("commission_asset") or commission_asset},
            order_id=exec_result.get("order_id") or fill.get("order_id"),
            order_status="FILLED",
            source="execution_fill",
        )
        conf.notes = list(conf.notes) + ["waited_for_execution_event"]
        return conf

    # 2) Pending entry that filled this cycle
    filled_list = pending_tick.get("filled") or []
    if filled_list and isinstance(filled_list[0], dict) and float(filled_list[0].get("qty") or 0) > 0:
        conf = _from_fill_dict(
            {**filled_list[0], "commission_asset": filled_list[0].get("commission_asset") or commission_asset},
            order_id=filled_list[0].get("order_id"),
            order_status="FILLED",
            source="pending_entry_fill",
        )
        conf.notes = list(conf.notes) + ["waited_for_execution_event"]
        return conf

    # 3a) Futures market entry already filled this cycle
    if (
        exec_result.get("executed")
        and (exec_result.get("engine") == "futures_usdtm" or exec_result.get("entry"))
    ):
        entry = exec_result.get("entry") if isinstance(exec_result.get("entry"), dict) else {}
        plan = exec_result.get("plan") if isinstance(exec_result.get("plan"), dict) else {}
        qty = float(
            entry.get("executedQty")
            or entry.get("cumQty")
            or plan.get("quantity")
            or 0
        )
        avg = float(
            entry.get("avgPrice")
            or entry.get("price")
            or plan.get("mark_price")
            or 0
        )
        side = str(plan.get("side") or entry.get("side") or "BUY").lower()
        if side == "buy":
            side = "buy"
        elif side == "sell":
            side = "sell"
        notes.append("futures_market_entry_filled")
        return FillConfirmation(
            confirmed=qty > 0,
            trade_completed=qty > 0,
            submitted_only=False,
            actual_filled_quantity=qty,
            average_fill_price=avg,
            commission=0.0,
            commission_asset=commission_asset,
            execution_time=None,
            execution_time_iso=None,
            order_status=str(entry.get("status") or "FILLED"),
            order_id=str(entry.get("orderId") or entry.get("order_id") or "") or None,
            symbol=str(plan.get("symbol") or entry.get("symbol") or "") or None,
            side=side,
            source="futures_usdtm_entry",
            events_waited=True,
            notes=notes,
        )

    # 3b) Submitted / resting — NOT a completed trade
    # `gate` may be a str label or (futures) a nested dict from live_gate — never hash a dict.
    _gate_raw = exec_result.get("gate")
    _gate_label = _gate_raw if isinstance(_gate_raw, str) else str(
        exec_result.get("gate_label") or exec_result.get("placement_gate") or ""
    )
    if (exec_result.get("pending") or _gate_label in {
        "order_placement_pending",
        "order_placement",
        "futures_order_placement",
    }) and not exec_result.get("executed"):
        notes.append("order_submitted_awaiting_fill")
        notes.append("submitted_order_is_not_completed_trade")
        if exec_result.get("reason"):
            notes.append(f"exec_reason:{exec_result.get('reason')}")
        return FillConfirmation(
            confirmed=False,
            trade_completed=False,
            submitted_only=True,
            actual_filled_quantity=float((exec_result.get("meta") or {}).get("filled_qty") or 0),
            average_fill_price=0.0,
            commission=0.0,
            commission_asset=commission_asset,
            execution_time=None,
            execution_time_iso=None,
            order_status=str(exec_result.get("status") or "NEW"),
            order_id=str(exec_result.get("order_id") or "") or None,
            symbol=None,
            side="buy",
            source="order_submit",
            events_waited=True,
            notes=notes,
        )

    # 4) Latest portfolio fill as fallback event stream (sim Binance execution ledger)
    fills = list(portfolio_fills or [])
    if fills:
        last = fills[-1]
        if float(last.get("qty") or 0) > 0 and str(last.get("side") or "").lower() == "buy":
            # Only treat as this cycle's confirmation if very recent
            age = time.time() - float(last.get("ts") or 0)
            if age <= 30.0:
                conf = _from_fill_dict(
                    {**last, "commission_asset": last.get("commission_asset") or commission_asset},
                    source="portfolio_fill_stream",
                )
                conf.notes = list(conf.notes) + ["waited_for_execution_event"]
                return conf

    # 5) No execution event — submission alone never completes the trade
    if order_placement.get("ok") and order_placement.get("style") not in {None, "", "hold_no_chase"}:
        notes.append("placement_planned_or_submitted")
    notes.append("no_execution_event_yet")
    notes.append("submitted_order_is_not_completed_trade")
    return FillConfirmation(
        confirmed=False,
        trade_completed=False,
        submitted_only=bool(exec_result.get("pending") or exec_result.get("order_id")),
        order_status=str(exec_result.get("status") or "NONE"),
        commission_asset=commission_asset,
        source="none",
        events_waited=True,
        notes=notes,
    )


def apply_fill_confirmation_to_scored(scored: dict[str, Any], confirmation: dict[str, Any]) -> dict[str, Any]:
    out = dict(scored)
    out["fill_confirmation"] = confirmation
    out["trade_completed"] = bool(confirmation.get("trade_completed"))
    if confirmation.get("submitted_only") and not confirmation.get("trade_completed"):
        reasons = list(out.get("reasons") or [])
        if "section_11_submitted_not_completed_trade" not in reasons:
            reasons.append("section_11_submitted_not_completed_trade")
        out["reasons"] = reasons
    return out


def _confirmations_path() -> Path:
    base = Path(
        os.getenv("STATUS_PATH")
        or "/opt/spot-ta-bot/data/status.json"
    ).expanduser().resolve().parent
    return base / "fill_confirmations.json"


def persist_fill_confirmation(confirmation: FillConfirmation | dict[str, Any], *, limit: int = 200) -> dict[str, Any]:
    path = _confirmations_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    row = confirmation.as_dict() if isinstance(confirmation, FillConfirmation) else dict(confirmation)
    rows: list[dict[str, Any]] = []
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            rows = list(raw.get("confirmations") or [])
        except Exception:  # noqa: BLE001
            rows = []
    rows.append(row)
    if limit and len(rows) > limit:
        rows = rows[-limit:]
    payload = {"confirmations": rows, "updated_at": time.time()}
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"ok": True, "path": str(path), "count": len(rows)}


def load_fill_confirmations(*, limit: int = 50) -> dict[str, Any]:
    path = _confirmations_path()
    if not path.exists():
        return {"confirmations": [], "path": str(path)}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        rows = list(raw.get("confirmations") or [])
    except Exception:  # noqa: BLE001
        rows = []
    if limit:
        rows = rows[-limit:]
    return {"confirmations": rows, "path": str(path)}
