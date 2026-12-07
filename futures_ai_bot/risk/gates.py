"""Entry risk gates — Cross-aware capital protection.

Blocks new entries when size/caps/pauses/kill-switch/liquidation buffer fail.
Does not place orders (Step 6+).
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.risk.sizing import PositionSizePlan, plan_position_size
from futures_ai_bot.risk.state import AccountRiskState
from futures_ai_bot.security.arming import evaluate_arming


@dataclass(frozen=True)
class RiskGateResult:
    ok: bool
    reason: str
    rejects: tuple[str, ...] = ()
    sizing: dict[str, Any] = field(default_factory=dict)
    state: dict[str, Any] = field(default_factory=dict)
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def evaluate_entry_risk(
    *,
    settings: FuturesSettings | None = None,
    state: AccountRiskState | None = None,
    mark_price: float | None = None,
    min_notional: float = 5.0,
    now_ts: float | None = None,
    kill_switch_path: str | Path | None = None,
    # Refuse if projected liquidation distance fraction is below this (Cross buffer).
    min_liq_distance_frac: float = 0.05,
    live: bool = False,
) -> RiskGateResult:
    """Return whether a new entry is allowed under capital-protection rules."""
    settings = settings or load_settings()
    state = state or AccountRiskState()
    now = float(time.time() if now_ts is None else now_ts)
    rejects: list[str] = []
    notes: list[str] = []

    arming = evaluate_arming(settings, kill_switch_path=kill_switch_path)
    if live:
        if not arming.live_orders_allowed:
            rejects.extend(arming.reasons or ("live_not_armed",))
            return _fail("live_not_armed", rejects, state=state)
    else:
        if not arming.paper_orders_allowed:
            rejects.extend(arming.reasons or ("paper_blocked",))
            return _fail("paper_blocked", rejects, state=state)

    if arming.kill_switch:
        return _fail("kill_switch_engaged", ["kill_switch_engaged"], state=state)

    # Concurrent positions
    if int(state.open_positions) >= int(settings.max_simultaneous_positions):
        return _fail(
            "max_positions",
            [f"max_positions:{settings.max_simultaneous_positions}"],
            state=state,
        )

    # Daily / weekly loss pauses
    if state.daily_loss_pct() >= float(settings.max_daily_loss_pct):
        return _fail(
            "daily_loss_pause",
            [f"daily_loss_pct>={settings.max_daily_loss_pct}"],
            state=state,
        )
    if state.weekly_loss_pct() >= float(settings.max_weekly_loss_pct):
        return _fail(
            "weekly_loss_pause",
            [f"weekly_loss_pct>={settings.max_weekly_loss_pct}"],
            state=state,
        )

    # Max drawdown pause
    if state.drawdown_pct() >= float(settings.max_drawdown_pct):
        return _fail(
            "max_drawdown_pause",
            [f"drawdown_pct>={settings.max_drawdown_pct}"],
            state=state,
        )

    # Consecutive-loss cooldown
    if int(state.consecutive_losses) >= int(settings.max_consecutive_losses):
        until = state.cooldown_until_ts
        if until is None or now < float(until):
            return _fail(
                "consecutive_loss_cooldown",
                [f"consecutive_losses>={settings.max_consecutive_losses}"],
                state=state,
            )
        notes.append("cooldown_expired")

    if state.cooldown_until_ts is not None and now < float(state.cooldown_until_ts):
        return _fail("cooldown_active", ["cooldown_active"], state=state)

    # Sizing under locked $3×10x caps
    sizing: PositionSizePlan = plan_position_size(
        settings, mark_price=mark_price, min_notional=min_notional
    )
    if not sizing.ok:
        return _fail(
            "sizing_rejected",
            [sizing.reason],
            state=state,
            sizing=sizing.as_dict(),
        )

    if sizing.leverage > int(settings.max_leverage):
        return _fail("leverage_cap", ["leverage_exceeds_max"], state=state, sizing=sizing.as_dict())

    if sizing.notional_usdt > float(settings.max_position_notional_usdt) + 1e-9:
        return _fail("notional_cap", ["notional_exceeds_cap"], state=state, sizing=sizing.as_dict())

    # Available balance must cover margin (Cross wallet check)
    if float(state.available_balance_usdt) + 1e-9 < float(sizing.margin_usdt):
        return _fail(
            "insufficient_margin",
            ["insufficient_available_balance"],
            state=state,
            sizing=sizing.as_dict(),
        )

    # Aggregate Cross exposure caution: open margin + new margin vs wallet
    projected_margin = float(state.open_margin_usdt) + float(sizing.margin_usdt)
    if projected_margin > float(state.wallet_balance_usdt) + 1e-9:
        return _fail(
            "cross_margin_overcommit",
            ["projected_margin_exceeds_wallet"],
            state=state,
            sizing=sizing.as_dict(),
        )

    # Liquidation buffer (when known)
    liq = state.min_liq_distance_frac
    if liq is not None and float(liq) < float(min_liq_distance_frac):
        return _fail(
            "liquidation_buffer",
            [f"liq_distance_frac<{min_liq_distance_frac}"],
            state=state,
            sizing=sizing.as_dict(),
        )

    # Risk-per-trade soft note (full ATR risk sizing in later steps)
    risk_budget = float(state.equity_usdt) * (float(settings.risk_per_trade_pct) / 100.0)
    if float(sizing.margin_usdt) > risk_budget * 20:  # coarse sanity only at $3 scale
        notes.append("margin_vs_risk_budget_unusual")

    return RiskGateResult(
        ok=True,
        reason="risk_ok",
        rejects=(),
        sizing=sizing.as_dict(),
        state=state.as_dict(),
        notes=tuple(dict.fromkeys(notes)),
    )


def _fail(
    reason: str,
    rejects: list[str],
    *,
    state: AccountRiskState,
    sizing: dict[str, Any] | None = None,
) -> RiskGateResult:
    return RiskGateResult(
        ok=False,
        reason=reason,
        rejects=tuple(dict.fromkeys(rejects)),
        sizing=sizing or {},
        state=state.as_dict(),
        notes=(),
    )


def apply_loss_streak(
    state: AccountRiskState,
    *,
    settings: FuturesSettings,
    lost: bool,
    now_ts: float | None = None,
    cooldown_sec: float = 3600.0,
) -> AccountRiskState:
    """Update consecutive-loss counter and optional cooldown timestamp."""
    now = float(time.time() if now_ts is None else now_ts)
    if lost:
        state.consecutive_losses = int(state.consecutive_losses) + 1
        if state.consecutive_losses >= int(settings.max_consecutive_losses):
            state.cooldown_until_ts = now + float(cooldown_sec)
    else:
        state.consecutive_losses = 0
        state.cooldown_until_ts = None
    return state
