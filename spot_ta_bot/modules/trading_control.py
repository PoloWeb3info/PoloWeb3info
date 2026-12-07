"""Admin §3.2 Trading Control Center actions."""

from __future__ import annotations

import time
from typing import Any  # noqa: F401 — used by helpers

from spot_ta_bot.modules.strategy_controls import (
    EMERGENCY_POLICIES,
    StrategyControls,
    load_controls,
    record_action,
    save_controls,
)
from spot_ta_bot.runtime_registry import get_bot


ACTIONS = (
    "start_scanner",
    "stop_scanner",
    "enable_strategies",
    "disable_strategies",
    "enable_signal_generation",
    "disable_signal_generation",
    "enable_paper_trading",
    "disable_paper_trading",
    "enable_auto_execute",
    "disable_auto_execute",
    "enable_live_strategy",
    "disable_live_strategy",
    "pause_trading",
    "resume_trading",
    "cancel_pending_orders",
    "close_simulated_positions",
    "emergency_kill_switch",
    "clear_kill_switch",
    "set_emergency_policy",
)


def control_state() -> dict[str, Any]:
    ctrl = load_controls()
    bot = get_bot()
    pending = 0
    open_pos = None
    mode = None
    if bot is not None:
        mode = bot.execution.trading_mode
        pending = sum(1 for o in bot.execution.portfolio.pending_orders if o.status == "open")
        pos = bot.execution.portfolio.position
        if pos:
            open_pos = {
                "symbol": pos.symbol,
                "qty": pos.qty,
                "entry_px": pos.entry_px,
                "stop_px": pos.stop_px,
                "take_px": pos.take_px,
            }
    from spot_ta_bot.security import security_state

    sec = security_state()
    import os as _os

    market_type = (_os.getenv("MARKET_TYPE") or _os.getenv("TRADE_MARKET") or "futures").strip().lower()
    return {
        "controls": ctrl.as_dict(),
        "market_type": market_type,
        "futures_mode": market_type in {"futures", "usdtm", "perp", "perpetual", "fapi"},
        "execution_mode": mode,
        "pending_orders_open": pending,
        "open_position": open_pos,
        "bot_attached": bot is not None,
        "emergency_policies": list(EMERGENCY_POLICIES),
        "actions": list(ACTIONS),
        "live_gate": {
            "live_orders_allowed": bool(sec.live_orders_allowed),
            "reason": sec.reason,
            "env_trading_mode": mode,
        },
    }


def apply_action(action: str, *, policy: str | None = None, reason: str = "") -> dict[str, Any]:
    action = str(action or "").strip().lower()
    if action not in ACTIONS:
        return {"ok": False, "error": f"unknown_action:{action}", "actions": list(ACTIONS)}

    ctrl = load_controls()
    bot = get_bot()
    effects: dict[str, Any] = {}

    if action == "start_scanner":
        ctrl.scanner_enabled = True
    elif action == "stop_scanner":
        ctrl.scanner_enabled = False
    elif action == "enable_strategies":
        ctrl.master_enabled = True
    elif action == "disable_strategies":
        ctrl.master_enabled = False
    elif action == "enable_signal_generation":
        ctrl.signal_strategy_enabled = True
    elif action == "disable_signal_generation":
        ctrl.signal_strategy_enabled = False
    elif action == "enable_paper_trading":
        ctrl.paper_trading_enabled = True
        ctrl.trading_paused = False
    elif action == "disable_paper_trading":
        ctrl.paper_trading_enabled = False
    elif action == "enable_auto_execute":
        if ctrl.kill_switch_active:
            return {
                "ok": False,
                "error": "kill_switch_active_clear_first",
                "controls": ctrl.as_dict(),
            }
        ctrl.auto_execute_enabled = True
        ctrl.trading_paused = False
    elif action == "disable_auto_execute":
        ctrl.auto_execute_enabled = False
    elif action == "enable_live_strategy":
        # Soft flag only — security.py / LIVE_TRADING_ENABLED still hard-gate Binance orders.
        from spot_ta_bot.security import security_state

        sec = security_state()
        if not sec.live_orders_allowed:
            return {
                "ok": False,
                "error": f"live_locked:{sec.reason}",
                "controls": ctrl.as_dict(),
                "security": {"live_orders_allowed": False, "reason": sec.reason},
            }
        ctrl.live_strategy_enabled = True
        ctrl.paper_trading_enabled = False
    elif action == "disable_live_strategy":
        ctrl.live_strategy_enabled = False
        ctrl.paper_trading_enabled = True
    elif action == "pause_trading":
        ctrl.trading_paused = True
        ctrl.auto_execute_enabled = False
    elif action == "resume_trading":
        if ctrl.kill_switch_active:
            return {
                "ok": False,
                "error": "kill_switch_active_clear_first",
                "controls": ctrl.as_dict(),
            }
        ctrl.trading_paused = False
        ctrl.auto_execute_enabled = True
        ctrl.paper_trading_enabled = True
    elif action == "cancel_pending_orders":
        if bot is None:
            effects["cancel"] = {"ok": False, "reason": "bot_not_attached"}
        else:
            effects["cancel"] = bot.execution.cancel_pending_orders()
    elif action == "close_simulated_positions":
        effects["close"] = _close_sim(bot)
    elif action == "set_emergency_policy":
        chosen = str(policy or ctrl.emergency_policy)
        if chosen not in EMERGENCY_POLICIES:
            return {"ok": False, "error": f"invalid_policy:{chosen}", "policies": list(EMERGENCY_POLICIES)}
        ctrl.emergency_policy = chosen
    elif action == "clear_kill_switch":
        ctrl.kill_switch_active = False
        ctrl.kill_switch_reason = ""
        ctrl.kill_switch_activated_at = None
    elif action == "emergency_kill_switch":
        effects.update(_activate_kill_switch(ctrl, bot, reason=reason or "admin_kill_switch", policy=policy))

    record_action(ctrl, action, detail=reason or str(effects)[:200])
    save_controls(ctrl)
    return {"ok": True, "action": action, "effects": effects, "state": control_state()}


def _close_sim(bot: Any) -> dict[str, Any]:
    if bot is None:
        return {"ok": False, "reason": "bot_not_attached"}
    mode = bot.execution.trading_mode
    if mode == "live":
        return {
            "ok": False,
            "executed": False,
            "reason": "refused_live_auto_liquidation_check_execution_state",
            "mode": mode,
        }
    return bot.execution.close_simulated_position(reason="admin_close_simulated")


def _activate_kill_switch(
    ctrl: StrategyControls,
    bot: Any,
    *,
    reason: str,
    policy: str | None,
) -> dict[str, Any]:
    """Kill Switch: disable new entries, cancel eligible pending entry orders,
    then run configured position-safety procedure — not blind liquidation.
    """
    chosen = str(policy or ctrl.emergency_policy or "block_entries")
    if chosen not in EMERGENCY_POLICIES:
        chosen = "block_entries"
    ctrl.emergency_policy = chosen
    ctrl.kill_switch_active = True
    ctrl.kill_switch_reason = reason
    ctrl.kill_switch_activated_at = time.time()
    # Immediately disable new entries
    ctrl.trading_paused = True
    ctrl.auto_execute_enabled = False
    ctrl.master_enabled = False
    ctrl.signal_strategy_enabled = False

    effects: dict[str, Any] = {
        "new_entries_disabled": True,
        "policy": chosen,
        "execution_mode": None if bot is None else bot.execution.trading_mode,
    }

    # Cancel eligible pending *entry* orders only
    if bot is not None:
        effects["cancel_pending_entries"] = bot.execution.cancel_pending_orders(kinds=("entry", "limit"))
        mode = bot.execution.trading_mode
        if chosen == "protect_with_stops":
            effects["position_safety"] = bot.execution.ensure_stop_protection()
        elif chosen == "close_simulated":
            if mode == "live":
                effects["position_safety"] = {
                    "ok": False,
                    "executed": False,
                    "reason": "live_mode_no_auto_liquidate_without_live_policy_path",
                    "note": "kill_switch_blocked_entries_only",
                }
                # fall back to protective stops instead of liquidating live
                effects["position_safety_fallback"] = bot.execution.ensure_stop_protection()
            else:
                effects["position_safety"] = bot.execution.close_simulated_position(reason="kill_switch_close_simulated")
        else:
            # block_entries default — do not liquidate
            effects["position_safety"] = {
                "ok": True,
                "executed": False,
                "reason": "policy_block_entries_positions_retained",
                "open_position": bot.execution.portfolio.position is not None,
            }
    else:
        effects["cancel_pending_entries"] = {"ok": False, "reason": "bot_not_attached"}
        effects["position_safety"] = {"ok": False, "reason": "bot_not_attached"}

    return effects
