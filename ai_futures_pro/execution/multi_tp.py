"""Step 6.3 — Multi-TP Engine.

Target	Exit Quantity
TP1	30%
TP2	30%
TP3	25%
TP4	15%

TP1 Hit হলে:
- Partial Position Close
- Realized PnL Update
- Remaining Position Risk Recalculate
- প্রয়োজন অনুযায়ী Stop Loss Adjust
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any


DEFAULT_TP_WEIGHTS = (0.30, 0.30, 0.25, 0.15)


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


class MultiTPEngine:
    """Scale-out take-profits with partial closes and SL trail after hits."""

    name = "multi_tp_engine_v1"

    def __init__(
        self,
        *,
        exit_weights: tuple[float, ...] | list[float] = DEFAULT_TP_WEIGHTS,
        move_sl_to_breakeven_after_tp1: bool = True,
        trail_sl_to_prior_tp: bool = True,
    ):
        total = sum(float(w) for w in exit_weights) or 1.0
        self.exit_weights = tuple(float(w) / total for w in exit_weights)
        self.move_sl_to_breakeven_after_tp1 = move_sl_to_breakeven_after_tp1
        self.trail_sl_to_prior_tp = trail_sl_to_prior_tp

    def build_plan(
        self,
        *,
        side: str,
        entry: float,
        stop_loss: float,
        quantity: float,
        take_profits: list[dict[str, Any]] | None = None,
        symbol: str | None = None,
    ) -> dict[str, Any]:
        side_u = (side or "LONG").upper()
        entry_f = _f(entry)
        stop = _f(stop_loss)
        qty = max(0.0, _f(quantity))
        initial_risk = qty * abs(entry_f - stop)

        prices: list[float] = []
        if take_profits:
            for tp in take_profits:
                prices.append(_f(tp.get("price")))
        while len(prices) < len(self.exit_weights):
            # Fallback ladder from entry if prices missing
            sign = 1 if side_u == "LONG" else -1
            step = abs(entry_f - stop) * 0.5 * (len(prices) + 1)
            prices.append(round(entry_f + sign * step, 6))

        targets = []
        for i, (w, px) in enumerate(zip(self.exit_weights, prices)):
            close_qty = round(qty * w, 8)
            targets.append(
                {
                    "label": f"TP{i + 1}",
                    "index": i,
                    "price": px,
                    "exit_pct": round(w * 100, 4),
                    "exit_weight": w,
                    "planned_qty": close_qty,
                    "status": "pending",
                    "filled_qty": 0.0,
                    "filled_price": None,
                    "realized_pnl": 0.0,
                }
            )

        return {
            "step": "6.3",
            "engine": self.name,
            "symbol": symbol,
            "side": side_u,
            "entry": entry_f,
            "initial_qty": qty,
            "remaining_qty": qty,
            "stop_loss": stop,
            "initial_stop_loss": stop,
            "initial_risk_usdt": round(initial_risk, 6),
            "remaining_risk_usdt": round(initial_risk, 6),
            "realized_pnl": 0.0,
            "targets": targets,
            "closed": False,
            "rule": "partial_close_pnl_recalc_sl_adjust",
            "note": (
                "TP hit → partial close · realized PnL update · "
                "remaining risk recalculate · stop loss adjust as needed"
            ),
            "allocations": {
                "TP1": "30%",
                "TP2": "30%",
                "TP3": "25%",
                "TP4": "15%",
            },
        }

    def from_scaled_plan(
        self,
        scaled: dict[str, Any],
        *,
        quantity: float,
        entry: float | None = None,
        symbol: str | None = None,
    ) -> dict[str, Any]:
        return self.build_plan(
            side=str(scaled.get("side") or "LONG"),
            entry=_f(entry if entry is not None else self._first_entry(scaled)),
            stop_loss=_f(scaled.get("stop_loss")),
            quantity=quantity,
            take_profits=list(scaled.get("take_profits") or []),
            symbol=symbol,
        )

    def _first_entry(self, scaled: dict[str, Any]) -> float:
        entries = scaled.get("entries") or []
        if entries:
            return _f(entries[0].get("price"))
        return 0.0

    def remaining_risk(self, plan: dict[str, Any]) -> float:
        qty = _f(plan.get("remaining_qty"))
        entry = _f(plan.get("entry"))
        stop = _f(plan.get("stop_loss"))
        return max(0.0, qty * abs(entry - stop))

    def next_pending_tp(self, plan: dict[str, Any]) -> dict[str, Any] | None:
        for t in plan.get("targets") or []:
            if t.get("status") == "pending":
                return t
        return None

    def suggested_stop(
        self,
        plan: dict[str, Any],
        *,
        hit_label: str,
    ) -> float:
        """SL adjust policy after a TP hit.

        TP1 → breakeven (entry) when enabled
        TP2+ → trail to prior TP price when enabled
        Never widen risk vs current stop for the side.
        """
        side = (plan.get("side") or "LONG").upper()
        entry = _f(plan.get("entry"))
        current = _f(plan.get("stop_loss"))
        targets = plan.get("targets") or []
        by_label = {t.get("label"): t for t in targets}
        hit = by_label.get(hit_label) or {}
        idx = int(hit.get("index") or 0)
        candidate = current

        if idx == 0 and self.move_sl_to_breakeven_after_tp1:
            candidate = entry
        elif idx >= 1 and self.trail_sl_to_prior_tp:
            prior = by_label.get(f"TP{idx}")  # TP1 when idx=1 (TP2 hit)
            if prior and prior.get("price") is not None:
                candidate = _f(prior.get("price"))

        # Never worsen stop
        if side == "LONG":
            return max(current, candidate)
        return min(current, candidate)

    def apply_tp_hit(
        self,
        plan: dict[str, Any],
        *,
        label: str | None = None,
        fill_price: float | None = None,
        mark_price: float | None = None,
    ) -> dict[str, Any]:
        """Partial close on TP hit: PnL + remaining risk + optional SL adjust."""
        plan = deepcopy(plan)
        side = (plan.get("side") or "LONG").upper()
        sign = 1 if side == "LONG" else -1
        entry = _f(plan.get("entry"))
        remaining = _f(plan.get("remaining_qty"))

        target = None
        if label:
            for t in plan["targets"]:
                if t.get("label") == label and t.get("status") == "pending":
                    target = t
                    break
        else:
            target = self.next_pending_tp(plan)

        if target is None:
            return {"ok": False, "error": "tp_not_found_or_already_hit", "plan": plan}
        if remaining <= 0:
            return {"ok": False, "error": "no_remaining_qty", "plan": plan}

        # Close planned slice, but never more than remaining
        close_qty = min(_f(target.get("planned_qty")), remaining)
        # Last pending TP takes leftover dust so sum reaches 100%
        pending_after = [
            t
            for t in plan["targets"]
            if t.get("status") == "pending" and t is not target
        ]
        if not pending_after:
            close_qty = remaining

        px = _f(
            fill_price
            if fill_price is not None
            else (mark_price if mark_price is not None else target.get("price"))
        )
        pnl = (px - entry) * close_qty * sign
        new_remaining = max(0.0, remaining - close_qty)

        target["status"] = "hit"
        target["filled_qty"] = round(close_qty, 8)
        target["filled_price"] = px
        target["realized_pnl"] = round(pnl, 6)

        plan["remaining_qty"] = round(new_remaining, 8)
        plan["realized_pnl"] = round(_f(plan.get("realized_pnl")) + pnl, 6)

        old_stop = _f(plan.get("stop_loss"))
        new_stop = self.suggested_stop(plan, hit_label=str(target.get("label")))
        plan["stop_loss"] = new_stop
        plan["stop_adjusted"] = abs(new_stop - old_stop) > 1e-12
        plan["previous_stop_loss"] = old_stop

        plan["remaining_risk_usdt"] = round(self.remaining_risk(plan), 6)
        plan["closed"] = new_remaining <= 1e-12
        if plan["closed"]:
            plan["remaining_qty"] = 0.0
            plan["remaining_risk_usdt"] = 0.0

        return {
            "ok": True,
            "step": "6.3",
            "engine": self.name,
            "event": "partial_take_profit" if not plan["closed"] else "take_profit_complete",
            "label": target["label"],
            "closed_qty": round(close_qty, 8),
            "fill_price": px,
            "realized_pnl_delta": round(pnl, 6),
            "realized_pnl": plan["realized_pnl"],
            "remaining_qty": plan["remaining_qty"],
            "remaining_risk_usdt": plan["remaining_risk_usdt"],
            "stop_loss": plan["stop_loss"],
            "stop_adjusted": plan["stop_adjusted"],
            "closed": plan["closed"],
            "actions": [
                "partial_position_close",
                "realized_pnl_update",
                "remaining_position_risk_recalculate",
                "stop_loss_adjust",
            ],
            "plan": plan,
        }

    def check_mark(
        self,
        plan: dict[str, Any],
        mark: float,
    ) -> dict[str, Any] | None:
        """If mark hits next pending TP (or would), return apply_tp_hit result."""
        nxt = self.next_pending_tp(plan)
        if not nxt:
            return None
        side = (plan.get("side") or "LONG").upper()
        tp_px = _f(nxt.get("price"))
        hit = (mark >= tp_px) if side == "LONG" else (mark <= tp_px)
        if not hit:
            return None
        return self.apply_tp_hit(plan, label=str(nxt.get("label")), fill_price=mark)
