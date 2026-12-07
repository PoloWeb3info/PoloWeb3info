"""Arming and kill-switch stubs for Step 1.

Live Futures orders require:
1. trading_mode == live
2. FUTURES_LIVE_ENABLED
3. PAPER_LIMITS_VALIDATED_FOR_LIVE
4. kill switch not engaged
5. spot orders remain blocked
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from futures_ai_bot.config.settings import FuturesSettings


@dataclass(frozen=True)
class ArmingState:
    trading_mode: str
    futures_live_enabled: bool
    paper_validated: bool
    kill_switch: bool
    block_spot_orders: bool
    allow_withdraw: bool
    live_armed: bool
    paper_orders_allowed: bool
    live_orders_allowed: bool
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def kill_switch_engaged(path: str | Path | None = None) -> bool:
    """True when a kill-switch marker file exists."""
    candidate = Path(path or os.getenv("FUTURES_KILLSWITCH_PATH") or "data/KILLSWITCH")
    return candidate.is_file()


def evaluate_arming(
    settings: FuturesSettings,
    *,
    kill_switch_path: str | Path | None = None,
) -> ArmingState:
    ks = kill_switch_engaged(kill_switch_path)
    reasons: list[str] = []

    if not settings.block_spot_orders:
        reasons.append("spot_orders_must_stay_blocked")
    if settings.allow_withdraw:
        reasons.append("withdraw_must_stay_disabled")
    if ks:
        reasons.append("kill_switch_engaged")

    paper_ok = settings.trading_mode in {"paper", "simulation", "backtest"} and not ks
    if settings.trading_mode in {"paper", "simulation", "backtest"} and ks:
        paper_ok = False

    live_ok = (
        settings.trading_mode == "live"
        and settings.futures_live_enabled
        and settings.paper_limits_validated_for_live
        and settings.block_spot_orders
        and not settings.allow_withdraw
        and not ks
    )
    if settings.trading_mode == "live" and not settings.futures_live_enabled:
        reasons.append("futures_live_not_enabled")
    if settings.trading_mode == "live" and not settings.paper_limits_validated_for_live:
        reasons.append("paper_limits_not_validated")
    if settings.trading_mode != "live":
        reasons.append("mode_not_live")

    # Deduplicate while preserving order
    seen: set[str] = set()
    uniq: list[str] = []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            uniq.append(r)

    return ArmingState(
        trading_mode=settings.trading_mode,
        futures_live_enabled=settings.futures_live_enabled,
        paper_validated=settings.paper_limits_validated_for_live,
        kill_switch=ks,
        block_spot_orders=settings.block_spot_orders,
        allow_withdraw=settings.allow_withdraw,
        live_armed=live_ok,
        paper_orders_allowed=paper_ok,
        live_orders_allowed=live_ok,
        reasons=tuple(uniq),
    )


def assert_orders_allowed(
    settings: FuturesSettings,
    *,
    live: bool = False,
    kill_switch_path: str | Path | None = None,
) -> ArmingState:
    """Raise PermissionError if the requested order class is not allowed."""
    state = evaluate_arming(settings, kill_switch_path=kill_switch_path)
    if live:
        if not state.live_orders_allowed:
            detail = ",".join(state.reasons) or "not_armed"
            raise PermissionError(f"live futures orders blocked: {detail}")
    else:
        if not state.paper_orders_allowed:
            detail = ",".join(state.reasons) or "not_allowed"
            raise PermissionError(f"paper/sim orders blocked: {detail}")
    return state
