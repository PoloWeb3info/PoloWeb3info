"""PRD §12 — Stop-Loss and Take-Profit Engine.

Supports fixed %, ATR, swing-low, regression-structure stops;
fixed R:R, partial TP, trailing stop, and break-even stop.
Spot-only: may sell inventory, never open a short.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from spot_ta_bot.modules.stop_take.config import (
    STOP_LOSS_MODES,
    TAKE_PROFIT_FEATURES,
    PaperRiskLimits,
    StopTakeConfig,
)


@dataclass
class StopTakePlan:
    ok: bool
    entry_price: float
    stop_loss_price: float
    take_profit_price: float
    stop_mode: str
    risk_per_unit: float = 0.0
    reward_per_unit: float = 0.0
    risk_reward_ratio: float = 0.0
    partial_take_price: float | None = None
    partial_take_fraction: float = 0.0
    trailing_activate_price: float | None = None
    trailing_distance_pct: float = 0.0
    break_even_activate_price: float | None = None
    break_even_stop_price: float | None = None
    use_oco: bool = True
    reasons: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    section: str = "12_stop_loss_and_take_profit_engine"
    note: str = (
        "Spot-only protective exits. Never opens a short. "
        "Paper limits must be validated before live-mode consideration."
    )

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "ok": self.ok,
            "entry_price": round(self.entry_price, 8),
            "stop_loss_price": round(self.stop_loss_price, 8),
            "take_profit_price": round(self.take_profit_price, 8),
            "stop_mode": self.stop_mode,
            "risk_per_unit": round(self.risk_per_unit, 8),
            "reward_per_unit": round(self.reward_per_unit, 8),
            "risk_reward_ratio": round(self.risk_reward_ratio, 4),
            "partial_take_price": None
            if self.partial_take_price is None
            else round(self.partial_take_price, 8),
            "partial_take_fraction": self.partial_take_fraction,
            "trailing_activate_price": None
            if self.trailing_activate_price is None
            else round(self.trailing_activate_price, 8),
            "trailing_distance_pct": self.trailing_distance_pct,
            "break_even_activate_price": None
            if self.break_even_activate_price is None
            else round(self.break_even_activate_price, 8),
            "break_even_stop_price": None
            if self.break_even_stop_price is None
            else round(self.break_even_stop_price, 8),
            "use_oco": self.use_oco,
            "supported_stop_modes": list(STOP_LOSS_MODES),
            "supported_take_profit_features": list(TAKE_PROFIT_FEATURES),
            "reasons": list(self.reasons),
            "details": self.details,
            "places_order": False,
            "spot_only": True,
            "never_open_short": True,
            "note": self.note,
            "hard_rule": "spot_only_never_short;paper_limits_before_live",
        }


def _latest_swing_low(market_structure: dict[str, Any] | None, lookback: int) -> float | None:
    ms = market_structure or {}
    swings = ms.get("swing_low") or ms.get("pivots") or []
    lows: list[float] = []
    for p in swings:
        if isinstance(p, dict):
            kind = str(p.get("kind") or "")
            if kind and kind != "swing_low":
                continue
            px = float(p.get("price") or p.get("low") or 0)
            if px > 0:
                lows.append(px)
    if lows:
        return min(lows[-max(1, lookback) :])
    return None


def _regression_lower(regression: dict[str, Any] | None) -> float | None:
    reg = regression or {}
    channel = reg.get("channel") or {}
    for key in ("lower", "lower_line", "lower_band", "support"):
        v = channel.get(key) if isinstance(channel, dict) else None
        if v is None and isinstance(reg, dict):
            v = reg.get(key)
        try:
            px = float(v)
            if px > 0:
                return px
        except (TypeError, ValueError):
            continue
    # fallback from nested analysis shape
    for path in (("levels", "lower"), ("values", "lower")):
        cur: Any = reg
        ok = True
        for k in path:
            if not isinstance(cur, dict) or k not in cur:
                ok = False
                break
            cur = cur[k]
        if ok:
            try:
                px = float(cur)
                if px > 0:
                    return px
            except (TypeError, ValueError):
                pass
    return None


def compute_stop_price(
    *,
    entry_price: float,
    cfg: StopTakeConfig,
    atr: float | None = None,
    market_structure: dict[str, Any] | None = None,
    regression: dict[str, Any] | None = None,
) -> tuple[float, dict[str, Any]]:
    """Return (stop_price, detail) for the configured stop mode. Spot long only."""
    cfg = cfg.normalized()
    entry = float(entry_price)
    detail: dict[str, Any] = {"mode": cfg.stop_mode}
    if entry <= 0:
        return 0.0, {**detail, "error": "invalid_entry"}

    if cfg.stop_mode == "atr_based":
        atr_v = float(atr or 0)
        if atr_v <= 0:
            # fallback fixed %
            stop = entry * (1.0 - cfg.fixed_stop_pct / 100.0)
            detail["fallback"] = "fixed_percentage_missing_atr"
            detail["atr"] = atr_v
            return stop, detail
        stop = entry - cfg.atr_multiplier * atr_v
        detail["atr"] = atr_v
        detail["atr_multiplier"] = cfg.atr_multiplier
        return max(0.0, stop), detail

    if cfg.stop_mode == "swing_low_based":
        swing = _latest_swing_low(market_structure, cfg.swing_lookback)
        detail["swing_low"] = swing
        if swing and swing < entry:
            stop = swing * (1.0 - cfg.swing_buffer_pct / 100.0)
            return max(0.0, stop), detail
        stop = entry * (1.0 - cfg.fixed_stop_pct / 100.0)
        detail["fallback"] = "fixed_percentage_no_valid_swing"
        return stop, detail

    if cfg.stop_mode == "regression_structure_based":
        lower = _regression_lower(regression)
        detail["regression_lower"] = lower
        if lower and lower < entry:
            stop = lower * (1.0 - cfg.regression_buffer_pct / 100.0)
            return max(0.0, stop), detail
        stop = entry * (1.0 - cfg.fixed_stop_pct / 100.0)
        detail["fallback"] = "fixed_percentage_no_regression_lower"
        return stop, detail

    # fixed_percentage (default)
    stop = entry * (1.0 - cfg.fixed_stop_pct / 100.0)
    detail["fixed_stop_pct"] = cfg.fixed_stop_pct
    return max(0.0, stop), detail


def plan_stop_take(
    *,
    entry_price: float,
    cfg: StopTakeConfig | None = None,
    atr: float | None = None,
    market_structure: dict[str, Any] | None = None,
    regression: dict[str, Any] | None = None,
) -> StopTakePlan:
    cfg = (cfg or StopTakeConfig()).normalized()
    entry = float(entry_price)
    reasons: list[str] = []
    if entry <= 0:
        return StopTakePlan(
            ok=False,
            entry_price=0.0,
            stop_loss_price=0.0,
            take_profit_price=0.0,
            stop_mode=cfg.stop_mode,
            reasons=["invalid_entry_price"],
            use_oco=cfg.use_oco_protective_orders,
        )

    stop, detail = compute_stop_price(
        entry_price=entry,
        cfg=cfg,
        atr=atr,
        market_structure=market_structure,
        regression=regression,
    )
    if stop <= 0 or stop >= entry:
        reasons.append("invalid_stop_vs_entry")
        stop = entry * (1.0 - cfg.fixed_stop_pct / 100.0)
        detail["repaired"] = "fixed_percentage"

    risk = entry - stop
    take = entry + risk * cfg.risk_reward_ratio
    partial = entry + risk * cfg.partial_rr if cfg.enable_partial_take_profit else None
    trail_act = entry + risk * cfg.trailing_activate_rr if cfg.enable_trailing_stop else None
    be_act = entry + risk * cfg.break_even_activate_rr if cfg.enable_break_even_stop else None
    be_stop = entry * (1.0 + cfg.break_even_offset_pct / 100.0) if cfg.enable_break_even_stop else None

    features = ["fixed_risk_reward_target"]
    if cfg.enable_partial_take_profit:
        features.append("partial_take_profit")
    if cfg.enable_trailing_stop:
        features.append("trailing_stop")
    if cfg.enable_break_even_stop:
        features.append("break_even_stop")

    return StopTakePlan(
        ok=True,
        entry_price=entry,
        stop_loss_price=stop,
        take_profit_price=take,
        stop_mode=cfg.stop_mode,
        risk_per_unit=risk,
        reward_per_unit=take - entry,
        risk_reward_ratio=cfg.risk_reward_ratio,
        partial_take_price=partial,
        partial_take_fraction=cfg.partial_take_fraction if cfg.enable_partial_take_profit else 0.0,
        trailing_activate_price=trail_act,
        trailing_distance_pct=cfg.trailing_distance_pct if cfg.enable_trailing_stop else 0.0,
        break_even_activate_price=be_act,
        break_even_stop_price=be_stop,
        use_oco=cfg.use_oco_protective_orders,
        reasons=reasons,
        details={
            **detail,
            "active_features": features,
            "atr_input": atr,
        },
    )


def evaluate_paper_risk_gates(
    *,
    portfolio: Any,
    limits: PaperRiskLimits | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Enforce §12 initial paper-trading limits (spot long only)."""
    limits = limits or PaperRiskLimits()
    now_ts = float(now if now is not None else time.time())
    equity = float(getattr(portfolio, "equity_usdt", 0) or 0)
    start = float(getattr(portfolio, "starting_capital_usdt", 0) or 0)
    fills = list(getattr(portfolio, "fills", None) or [])
    pos = getattr(portfolio, "position", None)

    dd = 0.0 if start <= 0 else max(0.0, (start - equity) / start * 100.0)
    day_cut = now_ts - 86400.0
    week_cut = now_ts - 7 * 86400.0
    day_pnl = sum(float(f.get("pnl") or 0) for f in fills if f.get("side") == "sell" and float(f.get("ts") or 0) >= day_cut)
    week_pnl = sum(float(f.get("pnl") or 0) for f in fills if f.get("side") == "sell" and float(f.get("ts") or 0) >= week_cut)
    day_ref = start if start > 0 else equity
    day_loss_pct = 0.0 if day_ref <= 0 else max(0.0, -day_pnl / day_ref * 100.0)
    week_loss_pct = 0.0 if day_ref <= 0 else max(0.0, -week_pnl / day_ref * 100.0)

    sells = [f for f in fills if f.get("side") == "sell"]
    consecutive = 0
    for f in reversed(sells):
        if float(f.get("pnl") or 0) < 0:
            consecutive += 1
        else:
            break

    try:
        open_positions = int(portfolio.open_position_count())  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        open_positions = 1 if pos is not None else 0
    failed: list[str] = []
    if dd >= limits.max_drawdown_pct:
        failed.append("max_drawdown")
    if day_loss_pct >= limits.max_daily_loss_pct:
        failed.append("max_daily_loss")
    if week_loss_pct >= limits.max_weekly_loss_pct:
        failed.append("max_weekly_loss")
    if open_positions >= limits.max_simultaneous_positions:
        # gate new entries when already at max (caller checks before opening)
        failed.append("max_simultaneous_positions")
    if consecutive >= limits.max_consecutive_losses:
        failed.append("max_consecutive_losses")

    return {
        "ok": len(failed) == 0 or failed == ["max_simultaneous_positions"],
        "allow_new_entry": len(failed) == 0,
        "failed": failed,
        "metrics": {
            "equity_usdt": equity,
            "drawdown_pct": round(dd, 4),
            "daily_loss_pct": round(day_loss_pct, 4),
            "weekly_loss_pct": round(week_loss_pct, 4),
            "open_positions": open_positions,
            "consecutive_losses": consecutive,
            "risk_per_trade_pct": limits.risk_per_trade_pct,
        },
        "limits": limits.as_dict(),
        "validated_for_live": limits.validated_for_live,
        "spot_only": True,
        "never_open_short": True,
        "hard_rule": "paper_limits_must_validate_before_live",
    }


def manage_open_stops(
    *,
    execution: Any,
    plan: dict[str, Any] | StopTakePlan | None,
    mark_price: float,
    cfg: StopTakeConfig | None = None,
) -> dict[str, Any]:
    """Apply trailing stop, break-even, and partial take-profit on an open long. Never shorts."""
    cfg = (cfg or StopTakeConfig()).normalized()
    pos = execution.portfolio.position if execution is not None else None
    if pos is None:
        return {"ok": True, "adjusted": False, "reason": "no_open_position"}
    if mark_price <= 0:
        return {"ok": False, "adjusted": False, "reason": "invalid_mark"}

    plan_d = plan.as_dict() if isinstance(plan, StopTakePlan) else dict(plan or {})
    entry = float(pos.entry_px)
    risk = entry - float(plan_d.get("stop_loss_price") or pos.stop_px or 0)
    if risk <= 0:
        risk = entry * (cfg.fixed_stop_pct / 100.0)

    actions: list[str] = []
    meta = getattr(pos, "protection_meta", None) or {}
    if not isinstance(meta, dict):
        meta = {}

    # Break-even stop
    be_act = plan_d.get("break_even_activate_price")
    be_stop = plan_d.get("break_even_stop_price")
    if cfg.enable_break_even_stop and be_act and be_stop and mark_price >= float(be_act):
        if not meta.get("break_even_armed"):
            pos.stop_px = max(float(pos.stop_px or 0), float(be_stop))
            meta["break_even_armed"] = True
            actions.append("break_even_stop_armed")

    # Trailing stop
    trail_act = plan_d.get("trailing_activate_price")
    trail_pct = float(plan_d.get("trailing_distance_pct") or cfg.trailing_distance_pct)
    if cfg.enable_trailing_stop and trail_act and mark_price >= float(trail_act):
        trail_stop = mark_price * (1.0 - trail_pct / 100.0)
        if trail_stop > float(pos.stop_px or 0):
            pos.stop_px = trail_stop
            meta["trailing_active"] = True
            meta["trailing_stop_px"] = trail_stop
            actions.append("trailing_stop_updated")

    # Partial take-profit (spot sell only — reduces inventory, never short)
    partial_px = plan_d.get("partial_take_price")
    frac = float(plan_d.get("partial_take_fraction") or 0)
    if (
        cfg.enable_partial_take_profit
        and partial_px
        and frac > 0
        and not meta.get("partial_taken")
        and mark_price >= float(partial_px)
        and float(pos.qty) > 0
    ):
        sell_qty = float(pos.qty) * frac
        if sell_qty > 0 and sell_qty < float(pos.qty):
            partial = execution.partial_close(
                qty=sell_qty, price=mark_price, reason="partial_take_profit"
            )
            meta["partial_taken"] = True
            actions.append("partial_take_profit")
            # Refresh pos after partial
            pos = execution.portfolio.position
            if pos is None:
                return {
                    "ok": True,
                    "adjusted": True,
                    "actions": actions,
                    "partial": partial,
                    "closed_fully": False,
                    "spot_only": True,
                }

    if hasattr(pos, "protection_meta"):
        pos.protection_meta = meta
    else:
        # attach dynamically for dataclass instances
        try:
            object.__setattr__(pos, "protection_meta", meta)
        except Exception:  # noqa: BLE001
            pass

    # Re-sync protective resting orders with updated stop/take
    if pos is not None and cfg.use_oco_protective_orders:
        placed = execution.place_protective_exits(
            stop_px=float(pos.stop_px),
            take_px=float(pos.take_px),
            qty=float(pos.qty),
            symbol=str(pos.symbol),
            oco=True,
        )
        actions.append("protective_orders_refreshed")
    else:
        placed = None

    return {
        "ok": True,
        "adjusted": bool(actions),
        "actions": actions,
        "stop_px": None if pos is None else pos.stop_px,
        "take_px": None if pos is None else pos.take_px,
        "meta": meta,
        "protective": placed,
        "spot_only": True,
        "never_open_short": True,
    }
