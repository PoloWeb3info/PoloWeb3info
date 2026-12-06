"""PRD §11 Step 8 — Trade Completion.

When the position closes:
- Record actual exit fills
- Calculate gross PnL
- Subtract all commissions
- Subtract estimated or measured execution costs
- Calculate realized net PnL
- Update performance analytics
- Store the complete strategy snapshot
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spot_ta_bot.modules.performance_metrics import performance_from_portfolio

COMPLETION_ACTIONS: tuple[str, ...] = (
    "record_actual_exit_fills",
    "calculate_gross_pnl",
    "subtract_all_commissions",
    "subtract_execution_costs",
    "calculate_realized_net_pnl",
    "update_performance_analytics",
    "store_complete_strategy_snapshot",
)

ACTION_LABELS: dict[str, str] = {
    "record_actual_exit_fills": "Record actual exit fills",
    "calculate_gross_pnl": "Calculate gross PnL",
    "subtract_all_commissions": "Subtract all commissions",
    "subtract_execution_costs": "Subtract estimated or measured execution costs",
    "calculate_realized_net_pnl": "Calculate realized net PnL",
    "update_performance_analytics": "Update performance analytics",
    "store_complete_strategy_snapshot": "Store the complete strategy snapshot",
}


@dataclass
class TradeCompletionResult:
    completed: bool
    idle: bool
    symbol: str | None = None
    actual_exit_fills: list[dict[str, Any]] = field(default_factory=list)
    exit_quantity: float = 0.0
    exit_average_price: float = 0.0
    entry_average_price: float = 0.0
    gross_pnl_usdt: float = 0.0
    commissions_usdt: float = 0.0
    execution_costs_usdt: float = 0.0
    realized_net_pnl_usdt: float = 0.0
    performance: dict[str, Any] | None = None
    strategy_snapshot: dict[str, Any] | None = None
    exit_reason: str = ""
    closed_at: float | None = None
    actions_taken: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    section: str = "11_how_the_bot_should_place_a_trade"
    step: str = "8_trade_completion"
    note: str = (
        "On close: record exit fills → gross PnL → commissions → execution costs → "
        "realized net → update performance → store strategy snapshot."
    )

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "step": self.step,
            "completed": self.completed,
            "idle": self.idle,
            "symbol": self.symbol,
            "actual_exit_fills": list(self.actual_exit_fills),
            "exit_quantity": round(self.exit_quantity, 8),
            "exit_average_price": round(self.exit_average_price, 8),
            "entry_average_price": round(self.entry_average_price, 8),
            "gross_pnl_usdt": round(self.gross_pnl_usdt, 8),
            "commissions_usdt": round(self.commissions_usdt, 8),
            "execution_costs_usdt": round(self.execution_costs_usdt, 8),
            "realized_net_pnl_usdt": round(self.realized_net_pnl_usdt, 8),
            "performance": self.performance,
            "strategy_snapshot": self.strategy_snapshot,
            "exit_reason": self.exit_reason,
            "closed_at": self.closed_at,
            "actions_taken": list(self.actions_taken),
            "required_actions": list(COMPLETION_ACTIONS),
            "action_labels": [
                {"id": a, "label": ACTION_LABELS.get(a, a)} for a in COMPLETION_ACTIONS
            ],
            "reasons": list(self.reasons),
            "places_order": False,
            "note": self.note,
            "hard_rule": "close_records_realized_net_not_gross_alone",
        }


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(float(ts)))
    except (TypeError, ValueError, OSError):
        return None


def _norm_sym(symbol: str | None) -> str:
    return str(symbol or "").replace("/", "").replace("-", "").replace(" ", "").upper()


def _pair_round_trip(fills: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any] | None]:
    """Return (entry_buys, exit_sells_for_last_close, last_sell) for the latest closed trip.

    Buys/sells are matched for the **same symbol** only — never cross-pair.
    """
    if not fills:
        return [], [], None
    last_sell: dict[str, Any] | None = None
    for f in reversed(fills):
        if str(f.get("side") or "").lower() == "sell" and float(f.get("qty") or 0) > 0:
            last_sell = f
            break
    if last_sell is None:
        return [], [], None

    sell_sym = _norm_sym(last_sell.get("symbol"))
    sell_ts = float(last_sell.get("ts") or 0)
    # Previous sell on the SAME symbol only.
    prev_sell_ts = 0.0
    for f in reversed(fills):
        if f is last_sell:
            continue
        if str(f.get("side") or "").lower() != "sell":
            continue
        if sell_sym and _norm_sym(f.get("symbol")) != sell_sym:
            continue
        prev_sell_ts = float(f.get("ts") or 0)
        break

    buys: list[dict[str, Any]] = []
    for f in fills:
        if str(f.get("side") or "").lower() != "buy":
            continue
        if sell_sym and _norm_sym(f.get("symbol")) != sell_sym:
            continue
        ts = float(f.get("ts") or 0)
        if ts > prev_sell_ts and (sell_ts <= 0 or ts <= sell_ts + 1e-6):
            buys.append(f)
    return buys, [last_sell], last_sell


def _avg_px(fills: list[dict[str, Any]]) -> tuple[float, float]:
    qty = 0.0
    notional = 0.0
    for f in fills:
        q = float(f.get("qty") or 0)
        px = float(f.get("price") or 0)
        if q <= 0 or px <= 0:
            continue
        qty += q
        notional += q * px
    if qty <= 0:
        return 0.0, 0.0
    return notional / qty, qty


def _fees_sum(fills: list[dict[str, Any]]) -> float:
    total = 0.0
    for f in fills:
        total += float(f.get("fee") or f.get("commission") or 0)
    return total


def _execution_costs(
    *,
    buys: list[dict[str, Any]],
    sells: list[dict[str, Any]],
    entry_avg: float,
    exit_avg: float,
    qty: float,
    position_sizing: dict[str, Any] | None,
) -> float:
    """Measured slip vs intended prices when available; else estimated from sizing slip allowance."""
    sizing = position_sizing or {}
    prices = sizing.get("prices") or {}
    intended_entry = float(prices.get("entry_price") or 0)
    intended_exit = float(prices.get("estimated_exit_price") or 0)
    cost = 0.0
    if intended_entry > 0 and entry_avg > 0 and qty > 0:
        # Adverse buy slip: paid higher than intended
        cost += max(0.0, (entry_avg - intended_entry) * qty)
    if intended_exit > 0 and exit_avg > 0 and qty > 0:
        # Adverse sell slip: received less than intended target (only when exit below target)
        # For stop exits, use stop intended if present
        stop_intended = float(prices.get("stop_loss_price") or 0)
        reason = str((sells[0] if sells else {}).get("reason") or "")
        if "stop" in reason and stop_intended > 0:
            cost += max(0.0, (stop_intended - exit_avg) * qty)
        else:
            cost += max(0.0, (intended_exit - exit_avg) * qty)
    if cost > 0:
        return cost
    # Fallback estimate from sizing allowance (round-trip fraction of size)
    allowance = float(sizing.get("slippage_allowance_usdt") or 0)
    if allowance > 0:
        return allowance
    # Last resort: 0 measured
    return 0.0


def build_strategy_snapshot(
    *,
    scored: dict[str, Any] | None = None,
    buy_candidate: dict[str, Any] | None = None,
    market_detection: dict[str, Any] | None = None,
    risk_validation: dict[str, Any] | None = None,
    position_sizing: dict[str, Any] | None = None,
    order_placement: dict[str, Any] | None = None,
    fill_confirmation: dict[str, Any] | None = None,
    protection_and_exit: dict[str, Any] | None = None,
    exit_fill: dict[str, Any] | None = None,
    completion_pnl: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scored = scored or {}
    return {
        "captured_at": time.time(),
        "captured_at_iso": _iso(time.time()),
        "symbol": (buy_candidate or {}).get("symbol")
        or scored.get("symbol")
        or (exit_fill or {}).get("symbol"),
        "strategy_id": scored.get("strategy_id") or (buy_candidate or {}).get("strategy_id"),
        "signal_id": scored.get("signal_id") or (buy_candidate or {}).get("signal_id"),
        "score": scored.get("score"),
        "classification": scored.get("classification"),
        "market_detection": market_detection,
        "buy_candidate": buy_candidate,
        "risk_validation": {
            "passed": (risk_validation or {}).get("passed"),
            "failed": (risk_validation or {}).get("failed"),
            "economics": (risk_validation or {}).get("economics"),
        }
        if risk_validation
        else None,
        "position_sizing": {
            "quantity": (position_sizing or {}).get("quantity"),
            "position_size_usdt": (position_sizing or {}).get("position_size_usdt"),
            "prices": (position_sizing or {}).get("prices"),
        }
        if position_sizing
        else None,
        "order_placement": {
            "style": (order_placement or {}).get("style"),
            "limit_price": (order_placement or {}).get("limit_price"),
            "ok": (order_placement or {}).get("ok"),
        }
        if order_placement
        else None,
        "fill_confirmation": {
            "confirmed": (fill_confirmation or {}).get("confirmed"),
            "average_fill_price": (fill_confirmation or {}).get("average_fill_price"),
            "actual_filled_quantity": (fill_confirmation or {}).get("actual_filled_quantity"),
            "commission": (fill_confirmation or {}).get("commission"),
        }
        if fill_confirmation
        else None,
        "protection_and_exit": {
            "actual_average_entry": (protection_and_exit or {}).get("actual_average_entry"),
            "stop_loss_price": (protection_and_exit or {}).get("stop_loss_price"),
            "take_profit_price": (protection_and_exit or {}).get("take_profit_price"),
            "protection_active": (protection_and_exit or {}).get("protection_active"),
        }
        if protection_and_exit
        else None,
        "exit": exit_fill,
        "pnl": completion_pnl,
        "section": "11_how_the_bot_should_place_a_trade",
        "step": "8_trade_completion",
    }


def evaluate_trade_completion(
    *,
    execution: Any = None,
    exit_event: dict[str, Any] | None = None,
    fill_confirmation: dict[str, Any] | None = None,
    position_sizing: dict[str, Any] | None = None,
    scored: dict[str, Any] | None = None,
    buy_candidate: dict[str, Any] | None = None,
    market_detection: dict[str, Any] | None = None,
    risk_validation: dict[str, Any] | None = None,
    order_placement: dict[str, Any] | None = None,
    protection_and_exit: dict[str, Any] | None = None,
    last_completed_ts: float | None = None,
) -> TradeCompletionResult:
    """Run §11 Step 8 when a position has closed (or idle if still open / never traded)."""
    actions: list[str] = []
    fills = list(getattr(getattr(execution, "portfolio", None), "fills", None) or []) if execution else []

    # Prefer explicit exit event from this cycle
    exit_fill = None
    if exit_event and isinstance(exit_event.get("fill"), dict):
        exit_fill = exit_event["fill"]
    elif exit_event and str(exit_event.get("side") or "").lower() == "sell":
        exit_fill = exit_event

    buys, sells, last_sell = _pair_round_trip(fills)
    if exit_fill is None:
        exit_fill = last_sell

    exit_symbol = str((exit_fill or {}).get("symbol") or "") or None
    # Multi-pair: only block completion if THIS symbol is still open.
    pos_open = False
    if execution is not None and exit_symbol:
        pf = getattr(execution, "portfolio", None)
        if pf is not None and hasattr(pf, "position_for"):
            pos_open = pf.position_for(exit_symbol) is not None
        else:
            pos = getattr(pf, "position", None)
            pos_open = pos is not None and _norm_sym(getattr(pos, "symbol", None)) == _norm_sym(exit_symbol)
    elif execution is not None:
        pos_open = getattr(getattr(execution, "portfolio", None), "position", None) is not None

    if exit_fill is None or pos_open:
        return TradeCompletionResult(
            completed=False,
            idle=True,
            symbol=exit_symbol,
            reasons=["no_closed_position"] if exit_fill is None else ["position_still_open"],
            note="No closed position this cycle — trade completion idle.",
        )

    closed_at = float(exit_fill.get("ts") or time.time())
    if last_completed_ts is not None and closed_at <= float(last_completed_ts) + 1e-9:
        return TradeCompletionResult(
            completed=False,
            idle=True,
            reasons=["already_recorded"],
            note="Latest close already recorded — trade completion idle.",
        )

    # 1) Record actual exit fills
    actions.append("record_actual_exit_fills")
    exit_fills = sells if sells else [exit_fill]
    exit_avg, exit_qty = _avg_px(exit_fills)
    entry_avg, entry_qty = _avg_px(buys)
    if entry_avg <= 0:
        entry_avg = float(
            (fill_confirmation or {}).get("average_fill_price")
            or (protection_and_exit or {}).get("actual_average_entry")
            or 0
        )
    if exit_qty <= 0:
        exit_qty = float(exit_fill.get("qty") or entry_qty or 0)
    if exit_avg <= 0:
        exit_avg = float(exit_fill.get("price") or 0)

    qty = min(exit_qty, entry_qty) if entry_qty > 0 else exit_qty

    # 2) Gross PnL
    actions.append("calculate_gross_pnl")
    gross = (exit_avg - entry_avg) * qty if entry_avg > 0 and exit_avg > 0 and qty > 0 else 0.0

    # 3) Commissions
    actions.append("subtract_all_commissions")
    commissions = _fees_sum(buys) + _fees_sum(exit_fills)

    # 4) Execution costs
    actions.append("subtract_execution_costs")
    exec_costs = _execution_costs(
        buys=buys,
        sells=exit_fills,
        entry_avg=entry_avg,
        exit_avg=exit_avg,
        qty=qty,
        position_sizing=position_sizing,
    )

    # 5) Realized net
    actions.append("calculate_realized_net_pnl")
    net = gross - commissions - exec_costs

    # 6) Performance analytics
    actions.append("update_performance_analytics")
    performance = None
    if execution is not None:
        performance = performance_from_portfolio(execution.portfolio)

    # 7) Strategy snapshot
    actions.append("store_complete_strategy_snapshot")
    pnl_block = {
        "gross_pnl_usdt": gross,
        "commissions_usdt": commissions,
        "execution_costs_usdt": exec_costs,
        "realized_net_pnl_usdt": net,
        "entry_average_price": entry_avg,
        "exit_average_price": exit_avg,
        "quantity": qty,
    }
    snapshot = build_strategy_snapshot(
        scored=scored,
        buy_candidate=buy_candidate,
        market_detection=market_detection,
        risk_validation=risk_validation,
        position_sizing=position_sizing,
        order_placement=order_placement,
        fill_confirmation=fill_confirmation,
        protection_and_exit=protection_and_exit,
        exit_fill={
            **exit_fill,
            "execution_time_iso": _iso(closed_at),
        },
        completion_pnl=pnl_block,
    )

    # Reject cross-contaminated math (entry/exit prices from different markets).
    if entry_avg > 0 and exit_avg > 0 and (exit_avg > entry_avg * 5.0 or exit_avg < entry_avg * 0.2):
        return TradeCompletionResult(
            completed=False,
            idle=True,
            symbol=exit_symbol,
            reasons=["entry_exit_price_mismatch"],
            note="Ignored contaminated close (entry/exit prices not same market).",
        )

    return TradeCompletionResult(
        completed=True,
        idle=False,
        symbol=exit_symbol,
        actual_exit_fills=[
            {
                "qty": float(f.get("qty") or 0),
                "price": float(f.get("price") or 0),
                "fee": float(f.get("fee") or f.get("commission") or 0),
                "commission_asset": f.get("commission_asset") or "USDT",
                "ts": f.get("ts"),
                "ts_iso": _iso(float(f.get("ts") or 0) or None),
                "reason": f.get("reason"),
                "order_id": f.get("order_id"),
                "side": "sell",
                "symbol": f.get("symbol") or exit_symbol,
            }
            for f in exit_fills
        ],
        exit_quantity=qty,
        exit_average_price=exit_avg,
        entry_average_price=entry_avg,
        gross_pnl_usdt=gross,
        commissions_usdt=commissions,
        execution_costs_usdt=exec_costs,
        realized_net_pnl_usdt=net,
        performance=performance,
        strategy_snapshot=snapshot,
        exit_reason=str(exit_fill.get("reason") or ""),
        closed_at=closed_at,
        actions_taken=actions,
        reasons=["position_closed"],
    )


def apply_trade_completion_to_scored(scored: dict[str, Any], completion: dict[str, Any]) -> dict[str, Any]:
    out = dict(scored)
    out["trade_completion"] = completion
    if completion.get("completed"):
        out["trade_cycle_completed"] = True
        out["realized_net_pnl_usdt"] = completion.get("realized_net_pnl_usdt")
    return out


def _completions_path() -> Path:
    base = Path(
        os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
    ).expanduser().resolve().parent
    return base / "trade_completions.json"


def persist_trade_completion(completion: TradeCompletionResult | dict[str, Any], *, limit: int = 200) -> dict[str, Any]:
    path = _completions_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    row = completion.as_dict() if isinstance(completion, TradeCompletionResult) else dict(completion)
    rows: list[dict[str, Any]] = []
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            rows = list(raw.get("completions") or [])
        except Exception:  # noqa: BLE001
            rows = []
    rows.append(row)
    if limit and len(rows) > limit:
        rows = rows[-limit:]
    payload = {"completions": rows, "updated_at": time.time()}
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {"ok": True, "path": str(path), "count": len(rows)}


def load_trade_completions(*, limit: int = 50) -> dict[str, Any]:
    path = _completions_path()
    if not path.exists():
        return {"completions": [], "path": str(path)}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        rows = list(raw.get("completions") or [])
    except Exception:  # noqa: BLE001
        rows = []
    if limit:
        rows = rows[-limit:]
    return {"completions": rows, "path": str(path)}


def last_completion_ts() -> float | None:
    data = load_trade_completions(limit=1)
    rows = data.get("completions") or []
    if not rows:
        return None
    ts = rows[-1].get("closed_at")
    try:
        return float(ts) if ts is not None else None
    except (TypeError, ValueError):
        return None
