"""Step 6.2 — Multi-Entry Engine.

Example (pullback ladder):
  E1 @ 100 · 40%
  E2 @ 99  · 35%
  E3 @ 98  · 25%

সব Entry Fill হবে এমন নিশ্চয়তা নেই — প্রতিটি Entry-এর আগে
Remaining Risk পুনরায় হিসাব করতে হবে।
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from ai_futures_pro.risk.position_sizing import (
    DEFAULT_RISK_PER_TRADE_PCT,
    dollar_risk,
)


DEFAULT_ALLOCATIONS = (0.40, 0.35, 0.25)


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


class MultiEntryEngine:
    """Plan and fill scaled entries with per-leg remaining-risk recalculation."""

    name = "multi_entry_engine_v1"

    def __init__(
        self,
        *,
        allocations: tuple[float, ...] | list[float] = DEFAULT_ALLOCATIONS,
    ):
        total = sum(float(a) for a in allocations) or 1.0
        self.allocations = tuple(float(a) / total for a in allocations)

    def build_plan(
        self,
        *,
        side: str,
        symbol: str | None = None,
        entry_prices: list[float] | None = None,
        reference_price: float | None = None,
        stop_loss: float,
        capital: float,
        risk_per_trade_pct: float = DEFAULT_RISK_PER_TRADE_PCT,
        atr: float | None = None,
        risk_size_mult: float = 1.0,
        mode: str = "pullback_ladder",
    ) -> dict[str, Any]:
        """Build E1..En planned prices + initial risk slices (informative only).

        Actual fill size always comes from `size_next_entry` (remaining risk).
        """
        side_u = (side or "LONG").upper()
        sign = 1 if side_u == "LONG" else -1
        stop = _f(stop_loss)
        capital_f = _f(capital)
        mult = max(0.0, min(1.0, _f(risk_size_mult, 1.0)))
        total_risk = dollar_risk(capital_f, risk_per_trade_pct) * mult

        if entry_prices:
            prices = [_f(p) for p in entry_prices]
        else:
            ref = _f(reference_price)
            step = _f(atr, abs(ref) * 0.01) * 0.25
            if mode == "pyramid_scale_in":
                # Image-style: add as price moves with the trend
                prices = [round(ref + sign * step * i, 6) for i in range(len(self.allocations))]
            else:
                # User example: pullback ladder (LONG lower, SHORT higher)
                prices = [round(ref - sign * step * i, 6) for i in range(len(self.allocations))]

        while len(prices) < len(self.allocations):
            prices.append(prices[-1] if prices else _f(reference_price))

        entries = []
        for i, (w, px) in enumerate(zip(self.allocations, prices)):
            dist = abs(px - stop)
            planned_risk = total_risk * w
            planned_qty = (planned_risk / dist) if dist > 0 else 0.0
            entries.append(
                {
                    "label": f"E{i + 1}",
                    "index": i,
                    "price": px,
                    "allocation_pct": round(w * 100, 4),
                    "allocation_weight": w,
                    "planned_risk_usdt": round(planned_risk, 6),
                    "planned_qty": round(planned_qty, 8),
                    "status": "pending",
                    "filled_qty": 0.0,
                    "filled_price": None,
                    "filled_risk_usdt": 0.0,
                }
            )

        return {
            "step": "6.2",
            "engine": self.name,
            "symbol": symbol,
            "side": side_u,
            "mode": mode,
            "stop_loss": stop,
            "capital": capital_f,
            "risk_per_trade_pct": float(risk_per_trade_pct),
            "risk_size_mult": mult,
            "total_risk_budget_usdt": round(total_risk, 6),
            "committed_risk_usdt": 0.0,
            "remaining_risk_usdt": round(total_risk, 6),
            "entries": entries,
            "fills_guaranteed": False,
            "rule": "recalc_remaining_risk_before_each_entry",
            "note": (
                "সব Entry Fill হবে এমন নিশ্চয়তা নেই। "
                "প্রতিটি Entry-এর আগে Remaining Risk পুনরায় হিসাব করতে হবে।"
            ),
            "example": {
                "E1": {"price": 100, "allocation": "40%"},
                "E2": {"price": 99, "allocation": "35%"},
                "E3": {"price": 98, "allocation": "25%"},
            },
        }

    def remaining_risk(self, plan: dict[str, Any]) -> float:
        budget = _f(plan.get("total_risk_budget_usdt"))
        committed = sum(_f(e.get("filled_risk_usdt")) for e in plan.get("entries") or [])
        return max(0.0, budget - committed)

    def size_next_entry(
        self,
        plan: dict[str, Any],
        *,
        mark_price: float | None = None,
        stop_loss: float | None = None,
    ) -> dict[str, Any]:
        """Recalculate remaining risk, then size the next pending entry."""
        plan = deepcopy(plan)
        stop = _f(stop_loss if stop_loss is not None else plan.get("stop_loss"))
        plan["stop_loss"] = stop
        remaining = self.remaining_risk(plan)
        plan["committed_risk_usdt"] = round(
            _f(plan.get("total_risk_budget_usdt")) - remaining, 6
        )
        plan["remaining_risk_usdt"] = round(remaining, 6)

        pending = [e for e in plan["entries"] if e.get("status") == "pending"]
        if not pending:
            return {
                "ok": False,
                "error": "no_pending_entries",
                "plan": plan,
                "remaining_risk_usdt": round(remaining, 6),
            }
        if remaining <= 0:
            return {
                "ok": False,
                "error": "no_remaining_risk",
                "plan": plan,
                "remaining_risk_usdt": 0.0,
            }

        nxt = pending[0]
        # Redistribute remaining risk across still-pending weights
        rem_w = sum(_f(e.get("allocation_weight")) for e in pending) or 1.0
        slice_w = _f(nxt.get("allocation_weight")) / rem_w
        risk_for_leg = remaining * slice_w

        px = _f(mark_price if mark_price is not None else nxt.get("price"))
        dist = abs(px - stop)
        if dist <= 0:
            return {
                "ok": False,
                "error": "bad_stop_distance",
                "plan": plan,
                "entry": nxt,
            }
        qty = risk_for_leg / dist
        notional = qty * px

        return {
            "ok": True,
            "step": "6.2",
            "engine": self.name,
            "label": nxt["label"],
            "index": nxt["index"],
            "price": px,
            "qty": round(qty, 8),
            "notional": round(notional, 4),
            "risk_usdt": round(risk_for_leg, 6),
            "remaining_risk_before": round(remaining, 6),
            "remaining_weight_share": round(slice_w, 6),
            "pending_count": len(pending),
            "stop_loss": stop,
            "fills_guaranteed": False,
            "rule": "recalc_remaining_risk_before_each_entry",
            "plan": plan,
        }

    def apply_fill(
        self,
        plan: dict[str, Any],
        *,
        label: str | None = None,
        fill_price: float,
        qty: float,
        stop_loss: float | None = None,
    ) -> dict[str, Any]:
        """Record a fill and refresh committed/remaining risk."""
        plan = deepcopy(plan)
        stop = _f(stop_loss if stop_loss is not None else plan.get("stop_loss"))
        plan["stop_loss"] = stop
        target = None
        for e in plan["entries"]:
            if label and e.get("label") == label:
                target = e
                break
            if not label and e.get("status") == "pending":
                target = e
                break
        if target is None:
            return {"ok": False, "error": "entry_not_found", "plan": plan}

        fill_px = _f(fill_price)
        fill_qty = _f(qty)
        fill_risk = fill_qty * abs(fill_px - stop)
        target["status"] = "filled"
        target["filled_price"] = fill_px
        target["filled_qty"] = fill_qty
        target["filled_risk_usdt"] = round(fill_risk, 6)
        target["filled_notional"] = round(fill_qty * fill_px, 4)

        remaining = self.remaining_risk(plan)
        plan["committed_risk_usdt"] = round(
            _f(plan.get("total_risk_budget_usdt")) - remaining, 6
        )
        plan["remaining_risk_usdt"] = round(remaining, 6)
        plan["average_entry"] = self._avg_entry(plan)
        plan["total_filled_qty"] = round(
            sum(_f(e.get("filled_qty")) for e in plan["entries"]), 8
        )
        return {"ok": True, "filled": target, "plan": plan}

    def _avg_entry(self, plan: dict[str, Any]) -> float | None:
        qty = 0.0
        notional = 0.0
        for e in plan.get("entries") or []:
            if e.get("status") != "filled":
                continue
            q = _f(e.get("filled_qty"))
            p = _f(e.get("filled_price"))
            qty += q
            notional += q * p
        if qty <= 0:
            return None
        return round(notional / qty, 6)

    def from_scaled_plan(
        self,
        scaled: dict[str, Any],
        *,
        capital: float,
        risk_per_trade_pct: float = DEFAULT_RISK_PER_TRADE_PCT,
        risk_size_mult: float = 1.0,
        symbol: str | None = None,
    ) -> dict[str, Any]:
        """Adapt existing ScaledPlan dict into a multi-entry risk plan."""
        entries = scaled.get("entries") or []
        prices = [_f(e.get("price")) for e in entries] or None
        return self.build_plan(
            side=str(scaled.get("side") or "LONG"),
            symbol=symbol,
            entry_prices=prices,
            stop_loss=_f(scaled.get("stop_loss")),
            capital=capital,
            risk_per_trade_pct=risk_per_trade_pct,
            risk_size_mult=risk_size_mult,
            mode="pullback_ladder",
        )
