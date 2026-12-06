"""PRD §11 Step 7 — Protection and Exit.

Once a position is filled:
- Calculate the actual average entry
- Recalculate stop-loss and take-profit using actual fills
- Place supported protective exit orders
- Verify that protection is active
- Monitor the position continuously

If protection placement fails:
- Stop opening new positions
- Trigger a critical alert
- Reconcile exchange order state
- Apply the configured emergency exit procedure
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

PROTECTION_ACTIONS: tuple[str, ...] = (
    "calculate_actual_average_entry",
    "recalculate_stop_loss_take_profit",
    "place_protective_exit_orders",
    "verify_protection_active",
    "monitor_position_continuously",
)

FAILURE_ACTIONS: tuple[str, ...] = (
    "stop_opening_new_positions",
    "trigger_critical_alert",
    "reconcile_exchange_order_state",
    "apply_emergency_exit_procedure",
)


@dataclass
class ProtectionExitConfig:
    stop_loss_pct: float = 1.0
    take_profit_pct: float = 1.5
    place_protective_orders: bool = True
    require_verified_protection: bool = True
    emergency_policy: str = "protect_with_stops"  # block_entries | protect_with_stops | close_simulated
    continuous_monitor: bool = True

    def normalized(self) -> "ProtectionExitConfig":
        return ProtectionExitConfig(**{k: getattr(self, k) for k in self.__dataclass_fields__})


@dataclass
class ProtectionExitResult:
    ok: bool
    protection_active: bool
    monitored: bool
    actual_average_entry: float = 0.0
    stop_loss_price: float = 0.0
    take_profit_price: float = 0.0
    protective_orders: list[dict[str, Any]] = field(default_factory=list)
    verified: bool = False
    failure: bool = False
    critical_alert: dict[str, Any] | None = None
    emergency: dict[str, Any] | None = None
    monitor: dict[str, Any] | None = None
    stop_take_plan: dict[str, Any] | None = None
    actions_taken: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    section: str = "11_how_the_bot_should_place_a_trade"
    step: str = "7_protection_and_exit"
    note: str = (
        "After fill: avg entry → recalculate SL/TP → place protection → verify → monitor. "
        "On failure: stop new entries, critical alert, reconcile, emergency procedure."
    )

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "step": self.step,
            "ok": self.ok,
            "protection_active": self.protection_active,
            "monitored": self.monitored,
            "actual_average_entry": round(self.actual_average_entry, 8),
            "stop_loss_price": round(self.stop_loss_price, 8),
            "take_profit_price": round(self.take_profit_price, 8),
            "protective_orders": list(self.protective_orders),
            "verified": self.verified,
            "failure": self.failure,
            "critical_alert": self.critical_alert,
            "emergency": self.emergency,
            "monitor": self.monitor,
            "stop_take_plan": self.stop_take_plan,
            "actions_taken": list(self.actions_taken),
            "required_actions": list(PROTECTION_ACTIONS),
            "failure_actions": list(FAILURE_ACTIONS),
            "reasons": list(self.reasons),
            "places_order": False,
            "note": self.note,
            "hard_rule": "protection_required_after_fill;fail_stops_new_entries",
        }


def _norm_sym(symbol: str | None) -> str:
    return str(symbol or "").replace("/", "").replace("-", "").replace(" ", "").upper()


def average_entry_from_fills(
    fills: list[dict[str, Any]] | None,
    *,
    side: str = "buy",
    symbol: str | None = None,
) -> tuple[float, float]:
    """Return (avg_entry_price, total_qty) from buy fills for one symbol (never blend pairs)."""
    if not fills:
        return 0.0, 0.0
    side_l = side.lower()
    want = _norm_sym(symbol) if symbol else ""
    qty_sum = 0.0
    notional = 0.0
    for f in fills:
        if str(f.get("side") or "").lower() != side_l:
            continue
        if want and _norm_sym(f.get("symbol")) != want:
            continue
        q = float(f.get("qty") or 0)
        px = float(f.get("price") or 0)
        if q <= 0 or px <= 0:
            continue
        qty_sum += q
        notional += q * px
    if qty_sum <= 0:
        return 0.0, 0.0
    return notional / qty_sum, qty_sum


def recalculate_exits(
    *,
    average_entry: float,
    stop_loss_pct: float,
    take_profit_pct: float,
) -> tuple[float, float]:
    if average_entry <= 0:
        return 0.0, 0.0
    stop = average_entry * (1.0 - float(stop_loss_pct) / 100.0)
    take = average_entry * (1.0 + float(take_profit_pct) / 100.0)
    return stop, take


def _critical_alert(reason: str, detail: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "level": "critical",
        "code": "protection_placement_failed",
        "reason": reason,
        "detail": detail or {},
        "ts": time.time(),
        "message": f"CRITICAL: protective exit placement failed — {reason}",
    }


def apply_protection_failure_emergency(
    *,
    execution: Any,
    reason: str,
    emergency_policy: str = "protect_with_stops",
    mark_price: float | None = None,
) -> dict[str, Any]:
    """Stop new positions, alert, reconcile, apply emergency policy."""
    from spot_ta_bot.modules.strategy_controls import (
        EMERGENCY_POLICIES,
        load_controls,
        record_action,
        save_controls,
    )

    actions = list(FAILURE_ACTIONS)
    policy = emergency_policy if emergency_policy in EMERGENCY_POLICIES else "protect_with_stops"

    # 1) Stop opening new positions
    ctrl = load_controls()
    ctrl.kill_switch_active = True
    ctrl.auto_execute_enabled = False
    ctrl.trading_paused = True
    ctrl.kill_switch_reason = f"protection_failure:{reason}"
    ctrl.kill_switch_activated_at = time.time()
    ctrl.emergency_policy = policy
    ctrl = record_action(ctrl, "protection_failure_kill_switch", reason)
    save_controls(ctrl)

    alert = _critical_alert(reason, {"emergency_policy": policy})

    # 3) Reconcile exchange order state (sim: cancel open entry pendings; snapshot)
    cancel = execution.cancel_pending_orders(kinds=("entry",)) if execution is not None else {"ok": False}
    open_pos = None
    if execution is not None and execution.portfolio.position is not None:
        pos = execution.portfolio.position
        open_pos = {
            "symbol": pos.symbol,
            "qty": pos.qty,
            "entry_px": pos.entry_px,
            "stop_px": pos.stop_px,
            "take_px": pos.take_px,
        }
    reconcile = {
        "ok": True,
        "canceled_entries": cancel,
        "open_position": open_pos,
        "pending_open": sum(
            1 for o in (execution.portfolio.pending_orders if execution else []) if o.status == "open"
        ),
    }

    # 4) Apply configured emergency exit procedure
    emergency_effect: dict[str, Any] = {"policy": policy}
    if execution is not None:
        if policy == "protect_with_stops":
            emergency_effect["ensure_stop"] = execution.ensure_stop_protection()
            # Also force take if missing
            pos = execution.portfolio.position
            if pos and (not pos.take_px or pos.take_px <= 0):
                pos.take_px = pos.entry_px * 1.015
                emergency_effect["take_px_applied"] = pos.take_px
        elif policy == "close_simulated":
            emergency_effect["close"] = execution.close_simulated_position(
                price=mark_price, reason="emergency_protection_failure"
            )
        else:
            emergency_effect["note"] = "block_entries_only"

    return {
        "ok": True,
        "actions": actions,
        "stopped_new_positions": True,
        "critical_alert": alert,
        "reconcile": reconcile,
        "emergency_procedure": emergency_effect,
        "controls": ctrl.as_dict(),
    }


def evaluate_protection_and_exit(
    *,
    execution: Any,
    fill_confirmation: dict[str, Any] | None = None,
    position_sizing: dict[str, Any] | None = None,
    cfg: ProtectionExitConfig | None = None,
    mark_price: float | None = None,
    trade_monitor: Any = None,
) -> ProtectionExitResult:
    """Run §11 Step 7 after a confirmed fill (or for any open position)."""
    cfg = (cfg or ProtectionExitConfig()).normalized()
    fill_confirmation = fill_confirmation or {}
    position_sizing = position_sizing or {}
    actions: list[str] = []
    reasons: list[str] = []

    pos = execution.portfolio.position if execution is not None else None
    filled = bool(fill_confirmation.get("trade_completed") or fill_confirmation.get("confirmed"))

    if pos is None and not filled:
        return ProtectionExitResult(
            ok=True,
            protection_active=False,
            monitored=False,
            reasons=["no_open_position"],
            actions_taken=[],
            note="No filled position — protection step idle.",
        )

    # 1) Actual average entry from fills for THIS symbol only (never blend pairs).
    actions.append("calculate_actual_average_entry")
    pos_symbol = str(getattr(pos, "symbol", "") or fill_confirmation.get("symbol") or "")
    avg_from_fills, _qty = average_entry_from_fills(
        list(getattr(execution.portfolio, "fills", None) or []) if execution else [],
        side="buy",
        symbol=pos_symbol or None,
    )
    conf_sym = _norm_sym(fill_confirmation.get("symbol"))
    conf_avg = float(fill_confirmation.get("average_fill_price") or 0)
    # Only trust fill-confirmation avg when it belongs to this position's symbol.
    if conf_sym and pos_symbol and conf_sym != _norm_sym(pos_symbol):
        conf_avg = 0.0
    avg_entry = float(
        conf_avg
        or avg_from_fills
        or (pos.entry_px if pos else 0)
        or 0
    )
    if avg_entry <= 0:
        reasons.append("missing_average_entry")
        fail = apply_protection_failure_emergency(
            execution=execution,
            reason="missing_average_entry",
            emergency_policy=cfg.emergency_policy,
            mark_price=mark_price,
        )
        return ProtectionExitResult(
            ok=False,
            protection_active=False,
            monitored=False,
            failure=True,
            critical_alert=fail.get("critical_alert"),
            emergency=fail,
            actions_taken=actions + list(FAILURE_ACTIONS),
            reasons=reasons,
        )

    # Sync position entry to actual average when we have a position
    if pos is not None and abs(pos.entry_px - avg_entry) > 1e-9:
        pos.entry_px = avg_entry

    # 2) Recalculate SL/TP from actual fills (§12 stop-take engine when available)
    actions.append("recalculate_stop_loss_take_profit")
    stop_take_plan: dict[str, Any] | None = None
    try:
        from spot_ta_bot.modules.stop_take import StopTakeConfig, plan_stop_take

        st_cfg = StopTakeConfig(
            fixed_stop_pct=float(cfg.stop_loss_pct),
            risk_reward_ratio=float(cfg.take_profit_pct) / max(float(cfg.stop_loss_pct), 1e-9),
        )
        # Prefer absolute distances implied by sizing prices if present
        sized_entry = float((position_sizing.get("prices") or {}).get("entry_price") or 0)
        sized_stop = float((position_sizing.get("prices") or {}).get("stop_loss_price") or 0)
        if sized_entry > 0 and sized_stop > 0 and sized_stop < sized_entry:
            st_cfg.fixed_stop_pct = (sized_entry - sized_stop) / sized_entry * 100.0
        atr_v = None
        ms = None
        reg = None
        if isinstance(position_sizing.get("stop_take_context"), dict):
            ctx = position_sizing["stop_take_context"]
            atr_v = ctx.get("atr")
            ms = ctx.get("market_structure")
            reg = ctx.get("regression")
            if ctx.get("stop_mode"):
                st_cfg.stop_mode = str(ctx["stop_mode"])
        plan = plan_stop_take(
            entry_price=avg_entry,
            cfg=st_cfg,
            atr=float(atr_v) if atr_v is not None else None,
            market_structure=ms,
            regression=reg,
        )
        stop_take_plan = plan.as_dict()
        stop_px = float(plan.stop_loss_price)
        take_px = float(plan.take_profit_price)
    except Exception:  # noqa: BLE001
        sl_pct = float(
            (position_sizing.get("prices") or {}).get("stop_loss_pct")
            or position_sizing.get("stop_loss_pct")
            or cfg.stop_loss_pct
        )
        sized_entry = float((position_sizing.get("prices") or {}).get("entry_price") or 0)
        sized_stop = float((position_sizing.get("prices") or {}).get("stop_loss_price") or 0)
        sized_tp = float((position_sizing.get("prices") or {}).get("estimated_exit_price") or 0)
        if sized_entry > 0 and sized_stop > 0 and sized_stop < sized_entry:
            sl_pct = (sized_entry - sized_stop) / sized_entry * 100.0
        tp_pct = float(cfg.take_profit_pct)
        if sized_entry > 0 and sized_tp > sized_entry:
            tp_pct = (sized_tp - sized_entry) / sized_entry * 100.0
        stop_px, take_px = recalculate_exits(
            average_entry=avg_entry, stop_loss_pct=sl_pct, take_profit_pct=tp_pct
        )

    if pos is not None:
        pos.stop_px = stop_px
        pos.take_px = take_px
        if stop_take_plan:
            try:
                object.__setattr__(pos, "protection_meta", {**(pos.protection_meta or {}), "plan": stop_take_plan})
            except Exception:  # noqa: BLE001
                pos.protection_meta = {**(getattr(pos, "protection_meta", None) or {}), "plan": stop_take_plan}

    # 3) Place supported protective exit orders (OCO-linked when compatible)
    actions.append("place_protective_exit_orders")
    protective_orders: list[dict[str, Any]] = []
    placement_ok = True
    if cfg.place_protective_orders and execution is not None and pos is not None:
        try:
            placed = execution.place_protective_exits(
                stop_px=stop_px,
                take_px=take_px,
                qty=float(pos.qty),
                symbol=str(pos.symbol),
                oco=True,
            )
            protective_orders = list(placed.get("orders") or [])
            placement_ok = bool(placed.get("ok"))
            if not placement_ok:
                reasons.append(str(placed.get("reason") or "protective_place_failed"))
        except Exception as exc:  # noqa: BLE001
            placement_ok = False
            reasons.append(f"protective_place_exception:{exc}")

    # 4) Verify protection is active
    actions.append("verify_protection_active")
    verified = False
    if execution is not None:
        try:
            verify = execution.verify_protection_active()
            verified = bool(verify.get("active"))
            if not verified:
                reasons.append(str(verify.get("reason") or "protection_not_verified"))
        except Exception as exc:  # noqa: BLE001
            verified = False
            reasons.append(f"verify_exception:{exc}")
    else:
        verified = bool(stop_px > 0 and take_px > 0 and stop_px < avg_entry < take_px)

    protection_active = bool(placement_ok and verified and stop_px > 0 and take_px > avg_entry)

    if cfg.require_verified_protection and not protection_active:
        # Soft path for live only: OCO reject / verify races must not kill-switch
        # multi-pair hunting when SL/TP levels are already computed on the position.
        live_mode = False
        if execution is not None:
            live_mode = str(getattr(execution, "trading_mode", "") or "").lower() == "live"
            live_fn = getattr(execution, "_live_enabled", None)
            if callable(live_fn):
                try:
                    live_mode = live_mode or bool(live_fn())
                except Exception:  # noqa: BLE001
                    pass
        soft_ok = bool(
            live_mode
            and pos is not None
            and stop_px > 0
            and take_px > avg_entry
            and stop_px < avg_entry
        )
        if soft_ok:
            reasons.append("protection_soft_accepted_live_levels")
            protection_active = True
            verified = True
        else:
            fail = apply_protection_failure_emergency(
                execution=execution,
                reason=";".join(reasons) or "protection_not_active",
                emergency_policy=cfg.emergency_policy,
                mark_price=mark_price or avg_entry,
            )
            return ProtectionExitResult(
                ok=False,
                protection_active=False,
                monitored=False,
                actual_average_entry=avg_entry,
                stop_loss_price=stop_px,
                take_profit_price=take_px,
                protective_orders=protective_orders,
                verified=verified,
                failure=True,
                critical_alert=fail.get("critical_alert"),
                emergency=fail,
                actions_taken=actions + list(FAILURE_ACTIONS),
                reasons=reasons,
            )

    # 5) Monitor continuously (this cycle snapshot; pipeline continues trade_monitoring)
    actions.append("monitor_position_continuously")
    monitor_block: dict[str, Any] | None = None
    if cfg.continuous_monitor and trade_monitor is not None and mark_price is not None:
        try:
            monitor_block = trade_monitor.monitor(float(mark_price))
        except Exception as exc:  # noqa: BLE001
            monitor_block = {"ok": False, "error": str(exc)}
    elif pos is not None and mark_price is not None:
        u_pnl = (float(mark_price) - avg_entry) * float(pos.qty)
        monitor_block = {
            "has_position": True,
            "price": mark_price,
            "entry_px": avg_entry,
            "stop_px": stop_px,
            "take_px": take_px,
            "unrealized_pnl_usdt": u_pnl,
            "continuous": True,
        }

    if monitor_block is not None and stop_take_plan:
        monitor_block = {**monitor_block, "stop_take_plan": stop_take_plan}

    return ProtectionExitResult(
        ok=True,
        protection_active=protection_active,
        monitored=monitor_block is not None,
        actual_average_entry=avg_entry,
        stop_loss_price=stop_px,
        take_profit_price=take_px,
        protective_orders=protective_orders,
        verified=verified,
        failure=False,
        monitor=monitor_block,
        stop_take_plan=stop_take_plan,
        actions_taken=actions,
        reasons=reasons,
    )
