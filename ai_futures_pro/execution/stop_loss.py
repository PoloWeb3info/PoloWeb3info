"""Step 6.4 — Stop Loss Management.

Multi-SL = multiple stop *management rules*, not multiple simultaneous
stop *orders* that can close the same quantity twice.

Rules:
1. Initial Structural SL
2. ATR-based SL Validation
3. Exchange-side Protective Stop
4. Break-even Adjustment
5. Trailing Stop
6. Emergency Exit

Order Synchronization বাধ্যতামূলক — একই Quantity দুইবার Close হবে না।
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any
import threading
import uuid


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


class OrderSyncRegistry:
    """Serialize close claims so multi-rule stops cannot double-close qty."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # position_id -> {reserved_qty, closed_qty, active_stop_order_id, claims[]}
        self._state: dict[str, dict[str, Any]] = {}

    def register_position(
        self,
        position_id: str,
        *,
        quantity: float,
        stop_order_id: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            st = {
                "position_id": position_id,
                "initial_qty": _f(quantity),
                "open_qty": _f(quantity),
                "closed_qty": 0.0,
                "active_stop_order_id": stop_order_id or f"sl-{uuid.uuid4().hex[:10]}",
                "claims": [],
                "closed": False,
            }
            self._state[position_id] = st
            return dict(st)

    def sync_stop_order(
        self,
        position_id: str,
        *,
        stop_price: float,
        quantity: float,
        reason: str,
    ) -> dict[str, Any]:
        """Replace the single protective stop — never stack duplicate qty."""
        with self._lock:
            st = self._state.setdefault(
                position_id,
                {
                    "position_id": position_id,
                    "initial_qty": _f(quantity),
                    "open_qty": _f(quantity),
                    "closed_qty": 0.0,
                    "active_stop_order_id": None,
                    "claims": [],
                    "closed": False,
                },
            )
            if st.get("closed"):
                return {
                    "ok": False,
                    "error": "position_already_closed",
                    "sync": dict(st),
                }
            # Cancel prior logical stop, issue one new protective order
            prev = st.get("active_stop_order_id")
            new_id = f"sl-{uuid.uuid4().hex[:10]}"
            st["active_stop_order_id"] = new_id
            st["open_qty"] = min(_f(quantity), _f(st.get("open_qty"), quantity))
            st["protective_stop"] = {
                "order_id": new_id,
                "replaces": prev,
                "price": _f(stop_price),
                "quantity": _f(st["open_qty"]),
                "reason": reason,
                "status": "working",
            }
            return {
                "ok": True,
                "cancelled_order_id": prev,
                "order": dict(st["protective_stop"]),
                "sync": dict(st),
                "note": "single_protective_stop_synced",
            }

    def claim_close(
        self,
        position_id: str,
        *,
        qty: float,
        rule: str,
        order_id: str | None = None,
    ) -> dict[str, Any]:
        """Atomically claim close qty. Second claim for same qty is rejected."""
        with self._lock:
            st = self._state.get(position_id)
            if st is None:
                return {"ok": False, "error": "unknown_position", "claimed_qty": 0.0}
            if st.get("closed") or _f(st.get("open_qty")) <= 0:
                return {
                    "ok": False,
                    "error": "already_fully_closed",
                    "claimed_qty": 0.0,
                    "sync": dict(st),
                }
            open_qty = _f(st.get("open_qty"))
            want = min(max(0.0, _f(qty)), open_qty)
            if want <= 0:
                return {"ok": False, "error": "zero_claim", "claimed_qty": 0.0}

            # If a specific stop order is stale (already replaced), reject
            active = st.get("active_stop_order_id")
            if order_id and active and order_id != active:
                return {
                    "ok": False,
                    "error": "stale_stop_order_rejected",
                    "claimed_qty": 0.0,
                    "active_stop_order_id": active,
                    "submitted_order_id": order_id,
                    "sync": dict(st),
                }

            st["open_qty"] = round(open_qty - want, 8)
            st["closed_qty"] = round(_f(st.get("closed_qty")) + want, 8)
            claim = {
                "rule": rule,
                "qty": want,
                "order_id": order_id or active,
                "remaining_open_qty": st["open_qty"],
            }
            st["claims"].append(claim)
            if st["open_qty"] <= 1e-12:
                st["open_qty"] = 0.0
                st["closed"] = True
                if st.get("protective_stop"):
                    st["protective_stop"]["status"] = "filled_or_cancelled"
                    st["protective_stop"]["quantity"] = 0.0

            return {
                "ok": True,
                "claimed_qty": want,
                "claim": claim,
                "sync": dict(st),
                "fully_closed": bool(st["closed"]),
            }

    def set_open_qty(self, position_id: str, open_qty: float) -> dict[str, Any]:
        """Update remaining open qty after a non-stop partial (e.g. TP) without a stop claim."""
        with self._lock:
            st = self._state.get(position_id)
            if st is None:
                return {"ok": False, "error": "unknown_position"}
            if st.get("closed"):
                return {"ok": False, "error": "already_fully_closed", "sync": dict(st)}
            qty = max(0.0, _f(open_qty))
            st["open_qty"] = round(qty, 8)
            if st["open_qty"] <= 1e-12:
                st["open_qty"] = 0.0
                st["closed"] = True
                if st.get("protective_stop"):
                    st["protective_stop"]["status"] = "filled_or_cancelled"
                    st["protective_stop"]["quantity"] = 0.0
            elif st.get("protective_stop"):
                st["protective_stop"]["quantity"] = st["open_qty"]
            return {"ok": True, "sync": dict(st)}

    def snapshot(self, position_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            if position_id:
                return dict(self._state.get(position_id) or {})
            return {k: dict(v) for k, v in self._state.items()}


class StopLossManager:
    """Multi-rule stop management with mandatory order synchronization."""

    name = "stop_loss_manager_v1"

    RULES = (
        "initial_structural_sl",
        "atr_based_sl_validation",
        "exchange_side_protective_stop",
        "break_even_adjustment",
        "trailing_stop",
        "emergency_exit",
    )

    def __init__(
        self,
        *,
        atr_min_mult: float = 0.8,
        atr_max_mult: float = 2.0,
        trail_atr_mult: float = 1.0,
        breakeven_r_trigger: float = 1.0,
        emergency_atr_mult: float = 2.5,
        sync: OrderSyncRegistry | None = None,
    ):
        self.atr_min_mult = atr_min_mult
        self.atr_max_mult = atr_max_mult
        self.trail_atr_mult = trail_atr_mult
        self.breakeven_r_trigger = breakeven_r_trigger
        self.emergency_atr_mult = emergency_atr_mult
        self.sync = sync or OrderSyncRegistry()

    def build_plan(
        self,
        *,
        side: str,
        entry: float,
        structural_stop: float,
        atr: float,
        quantity: float,
        symbol: str | None = None,
        position_id: str | None = None,
    ) -> dict[str, Any]:
        side_u = (side or "LONG").upper()
        entry_f = _f(entry)
        structural = _f(structural_stop)
        atr_f = max(_f(atr), abs(entry_f) * 0.001)
        qty = max(0.0, _f(quantity))
        pid = position_id or f"pos-{uuid.uuid4().hex[:8]}"

        validated = self.validate_atr_stop(
            side=side_u, entry=entry_f, structural_stop=structural, atr=atr_f
        )
        effective = _f(validated["validated_stop"])

        sync_reg = self.sync.register_position(pid, quantity=qty)
        protective = self.sync.sync_stop_order(
            pid,
            stop_price=effective,
            quantity=qty,
            reason="initial_structural_sl+atr_validation",
        )

        return {
            "step": "6.4",
            "engine": self.name,
            "symbol": symbol,
            "position_id": pid,
            "side": side_u,
            "entry": entry_f,
            "atr": atr_f,
            "quantity": qty,
            "rules": list(self.RULES),
            "initial_structural_sl": structural,
            "atr_validation": validated,
            "effective_stop": effective,
            "break_even_armed": False,
            "break_even_stop": entry_f,
            "trailing_stop": None,
            "trailing_active": False,
            "emergency_stop": self._emergency_level(side_u, entry_f, atr_f),
            "protective_order": (protective.get("order") or {}),
            "order_sync_required": True,
            "order_sync": sync_reg,
            "highest_favorable": entry_f,
            "closed": False,
            "note": (
                "Multi-SL = stop management rules. "
                "Order synchronization mandatory — no double-close of same qty."
            ),
            "rule": "multi_rule_sl_with_order_sync",
        }

    def validate_atr_stop(
        self,
        *,
        side: str,
        entry: float,
        structural_stop: float,
        atr: float,
    ) -> dict[str, Any]:
        """Clamp structural SL into [atr_min_mult, atr_max_mult] ATR from entry."""
        side_u = (side or "LONG").upper()
        entry_f = _f(entry)
        atr_f = max(_f(atr), abs(entry_f) * 0.001)
        structural = _f(structural_stop)
        sign = 1 if side_u == "LONG" else -1

        # Distance from entry toward stop (positive)
        struct_dist = abs(entry_f - structural)
        min_dist = atr_f * self.atr_min_mult
        max_dist = atr_f * self.atr_max_mult
        clamped_dist = min(max(struct_dist, min_dist), max_dist)
        validated = entry_f - sign * clamped_dist

        # Prefer the more protective (tighter for risk) when structure was too wide;
        # when structure was too tight, widen to min ATR so noise doesn't stop out.
        reason = "structure_within_atr_band"
        if struct_dist < min_dist - 1e-12:
            reason = "widened_to_atr_min"
        elif struct_dist > max_dist + 1e-12:
            reason = "tightened_to_atr_max"

        return {
            "ok": True,
            "rule": "atr_based_sl_validation",
            "structural_stop": structural,
            "structural_distance": round(struct_dist, 8),
            "atr": atr_f,
            "atr_min_mult": self.atr_min_mult,
            "atr_max_mult": self.atr_max_mult,
            "min_distance": round(min_dist, 8),
            "max_distance": round(max_dist, 8),
            "validated_stop": round(validated, 6),
            "reason": reason,
        }

    def _emergency_level(self, side: str, entry: float, atr: float) -> float:
        sign = 1 if side == "LONG" else -1
        return round(entry - sign * atr * self.emergency_atr_mult, 6)

    def _more_protective(self, side: str, a: float, b: float) -> float:
        if (side or "LONG").upper() == "LONG":
            return max(a, b)
        return min(a, b)

    def update_mark(
        self,
        plan: dict[str, Any],
        *,
        mark: float,
        favor_extreme: float | None = None,
    ) -> dict[str, Any]:
        """Refresh BE / trailing / emergency candidates; resync single protective stop."""
        plan = deepcopy(plan)
        side = (plan.get("side") or "LONG").upper()
        entry = _f(plan.get("entry"))
        atr = max(_f(plan.get("atr")), abs(entry) * 0.001)
        mark_f = _f(mark)
        pid = str(plan.get("position_id") or "")
        qty = _f(plan.get("quantity"))

        # Track favorable extreme
        extreme = _f(favor_extreme if favor_extreme is not None else plan.get("highest_favorable"), entry)
        if side == "LONG":
            extreme = max(extreme, mark_f, entry)
        else:
            extreme = min(extreme, mark_f, entry)
        plan["highest_favorable"] = extreme

        structural = _f(plan.get("atr_validation", {}).get("validated_stop") or plan.get("initial_structural_sl"))
        candidates: dict[str, float] = {
            "initial_structural_sl": _f(plan.get("initial_structural_sl")),
            "atr_based_sl_validation": structural,
        }

        # 4) Break-even when unrealized R >= trigger
        init_risk = abs(entry - structural) or atr
        favorable_r = abs(extreme - entry) / init_risk if init_risk else 0.0
        if favorable_r >= self.breakeven_r_trigger:
            plan["break_even_armed"] = True
            candidates["break_even_adjustment"] = entry
        else:
            plan["break_even_armed"] = bool(plan.get("break_even_armed"))
            if plan["break_even_armed"]:
                candidates["break_even_adjustment"] = entry

        # 5) Trailing stop from favorable extreme
        trail = None
        if favorable_r >= self.breakeven_r_trigger:
            sign = 1 if side == "LONG" else -1
            trail = round(extreme - sign * atr * self.trail_atr_mult, 6)
            plan["trailing_active"] = True
            plan["trailing_stop"] = trail
            candidates["trailing_stop"] = trail
        else:
            plan["trailing_active"] = False

        # 6) Emergency level (hard floor/ceiling)
        emergency = self._emergency_level(side, entry, atr)
        plan["emergency_stop"] = emergency
        candidates["emergency_exit"] = emergency

        # Effective stop = most protective among active rules (excluding emergency
        # as working stop — emergency is a separate flatten trigger)
        working = [
            candidates["atr_based_sl_validation"],
        ]
        if "break_even_adjustment" in candidates:
            working.append(candidates["break_even_adjustment"])
        if "trailing_stop" in candidates:
            working.append(candidates["trailing_stop"])

        effective = working[0]
        for c in working[1:]:
            effective = self._more_protective(side, effective, c)

        old = _f(plan.get("effective_stop"))
        plan["effective_stop"] = round(effective, 6)
        plan["candidates"] = {k: round(v, 6) for k, v in candidates.items()}
        plan["stop_adjusted"] = abs(effective - old) > 1e-12

        # 3) Exchange-side protective stop — single synced order
        sync_out = self.sync.sync_stop_order(
            pid,
            stop_price=effective,
            quantity=qty,
            reason="protective_resync",
        )
        plan["protective_order"] = sync_out.get("order") or plan.get("protective_order")
        plan["order_sync"] = sync_out.get("sync") or plan.get("order_sync")

        return {
            "ok": True,
            "step": "6.4",
            "engine": self.name,
            "effective_stop": plan["effective_stop"],
            "break_even_armed": plan["break_even_armed"],
            "trailing_active": plan["trailing_active"],
            "trailing_stop": plan.get("trailing_stop"),
            "emergency_stop": plan["emergency_stop"],
            "candidates": plan["candidates"],
            "protective_order": plan["protective_order"],
            "order_sync_required": True,
            "plan": plan,
        }

    def check_exit(
        self,
        plan: dict[str, Any],
        *,
        mark: float,
    ) -> dict[str, Any] | None:
        """If mark hits effective protective stop or emergency, claim close once."""
        plan = deepcopy(plan)
        if plan.get("closed"):
            return {
                "ok": False,
                "event": "stop_close_rejected_sync",
                "error": "already_fully_closed",
                "plan": plan,
                "note": "order_sync_blocked_double_close",
            }
        side = (plan.get("side") or "LONG").upper()
        mark_f = _f(mark)
        pid = str(plan.get("position_id") or "")
        qty = _f(plan.get("quantity"))
        effective = _f(plan.get("effective_stop"))
        emergency = _f(plan.get("emergency_stop"))
        order = plan.get("protective_order") or {}
        order_id = order.get("order_id")

        hit_rule = None
        # Emergency first (worst adverse) — still one synced claim
        if side == "LONG" and mark_f <= emergency:
            hit_rule = "emergency_exit"
        elif side == "SHORT" and mark_f >= emergency:
            hit_rule = "emergency_exit"
        elif side == "LONG" and mark_f <= effective:
            hit_rule = "exchange_side_protective_stop"
        elif side == "SHORT" and mark_f >= effective:
            hit_rule = "exchange_side_protective_stop"
        else:
            return None

        claim = self.sync.claim_close(
            pid, qty=qty, rule=hit_rule, order_id=order_id if hit_rule != "emergency_exit" else None
        )
        if not claim.get("ok"):
            return {
                "ok": False,
                "event": "stop_close_rejected_sync",
                "rule": hit_rule,
                "error": claim.get("error"),
                "sync": claim.get("sync"),
                "plan": plan,
                "note": "order_sync_blocked_double_close",
            }

        plan["closed"] = True
        plan["quantity"] = 0.0
        plan["close_rule"] = hit_rule
        plan["order_sync"] = claim.get("sync")
        return {
            "ok": True,
            "step": "6.4",
            "engine": self.name,
            "event": hit_rule,
            "rule": hit_rule,
            "mark": mark_f,
            "stop_price": emergency if hit_rule == "emergency_exit" else effective,
            "closed_qty": claim.get("claimed_qty"),
            "order_id": (claim.get("claim") or {}).get("order_id"),
            "order_sync": claim.get("sync"),
            "double_close_prevented": True,
            "actions": [
                "stop_management_rules",
                "order_synchronization",
                "single_qty_close",
            ],
            "plan": plan,
        }

    def from_scaled_plan(
        self,
        scaled: dict[str, Any],
        *,
        entry: float,
        atr: float,
        quantity: float,
        symbol: str | None = None,
        position_id: str | None = None,
    ) -> dict[str, Any]:
        return self.build_plan(
            side=str(scaled.get("side") or "LONG"),
            entry=entry,
            structural_stop=_f(scaled.get("stop_loss")),
            atr=atr,
            quantity=quantity,
            symbol=symbol,
            position_id=position_id,
        )
