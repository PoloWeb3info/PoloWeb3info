"""Fee-aware spot smart grid + multi-pair capital slots.

Research / product patterns (Gate, Bitget, Liquid Edge multi-pair):
  - step ≥ ~3× round-trip fees
  - fine-tick liquid pairs only
  - shared capital pool → rank-weighted slots (e.g. 20 / 10 / 6 USDT)
  - few levels per pair (3–5), not densespam
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

Side = Literal["buy", "sell"]


@dataclass
class SmartGridConfig:
    taker_fee: float = 0.001
    maker_fee: float = 0.001
    fee_mult: float = 3.0
    min_step_bps: float = 60.0
    levels: int = 6
    quote_frac: float = 0.85
    # Grid spacing is ≥60bps; ticks up to ~50bps are OK (IOC −50bps stops were the bug)
    max_tick_bps: float = 50.0
    range_stop_bps: float = 180.0
    requote_bps: float = 25.0
    min_notional: float = 10.0  # user floor: every place/exit ≥ $10
    # Deeper first bid → fewer noise fills / less fee churn
    first_bid_bps: float = 45.0  # deeper bids → less hot chase
    multi_enabled: bool = True
    max_active_pairs: int = 2  # focus: 2 concurrent hot grids
    # 2 pairs × ~$25 × 2 levels (clears Binance min notional cleanly)
    pair_budgets_usdt: tuple[float, ...] = (25.0, 25.0)
    pair_levels: tuple[int, ...] = (2, 2)
    reserve_frac: float = 0.20
    # --- Exit: stop only + breakeven floor after arm ---
    pause_buys_when_long: bool = True
    use_maker_tp: bool = False
    take_profit_bps: float = 35.0
    trail_sl_bps: float = 25.0  # 0.25% from peak once armed
    trail_arm_bps: float = 70.0  # need +0.70% before tight trail
    hard_sl_bps: float = 100.0  # pre-arm dump stop −1.0%
    stop_loss_bps: float = 100.0
    # Once armed, never trail-sell below entry + fee buffer (breakeven-aware)
    breakeven_bps: float = 25.0
    giveback_bps: float = 25.0
    max_hold_sec: float = 0.0
    max_inv_frac: float = 0.50
    exit_cooloff_sec: float = 180.0
    max_round_trips_day: int = 8  # fewer RTs / day (fee protection)


@dataclass
class SmartGridState:
    center: float = 0.0
    step_bps: float = 0.0
    lower: float = 0.0
    upper: float = 0.0
    last_reason: str = ""
    tick_bps: float = 0.0
    rejected_symbol: str = ""
    budget_usdt: float = 0.0
    levels: int = 0
    symbol: str = ""
    entry_px: float = 0.0
    entry_ts: float = 0.0
    entry_is_seed: bool = False  # unknown cost → flatten IOC, don't bag-hold
    peak_bps: float = 0.0
    peak_px: float = 0.0  # highest mid since entry (trail anchor)
    trail_sl_px: float = 0.0  # ratchet-up stop price
    trail_armed: bool = False  # True after peak ≥ entry + trail_arm_bps
    inv_guard_reason: str = ""
    last_exit_ts: float = 0.0  # cooloff clock after stop sell


@dataclass
class MultiGridBook:
    """Per-symbol grid states for concurrent hot pairs."""

    pairs: dict[str, SmartGridState] = field(default_factory=dict)
    last_reason: str = ""
    day_key: str = ""
    round_trips_today: int = 0


@dataclass
class PairSlot:
    symbol: str
    rank: int
    budget_usdt: float
    levels: int
    score: float = 0.0
    change_15m_bps: float = 0.0
    vol_ratio_30m: float = 0.0


def round_trip_fee_bps(cfg: SmartGridConfig) -> float:
    return (cfg.maker_fee + cfg.taker_fee) * 10_000


def grid_step_bps(cfg: SmartGridConfig) -> float:
    return max(cfg.min_step_bps, cfg.fee_mult * round_trip_fee_bps(cfg))


def tick_bps(tick_size: float, mid: float) -> float:
    if mid <= 0 or tick_size <= 0:
        return 9999.0
    return tick_size / mid * 10_000


def symbol_tradeable(mid: float, tick_size: float, cfg: SmartGridConfig) -> tuple[bool, str]:
    tb = tick_bps(tick_size, mid)
    if tb > cfg.max_tick_bps:
        return False, f"tick_too_coarse_{tb:.1f}bps"
    if mid <= 0:
        return False, "bad_mid"
    return True, "ok"


def allocate_pair_slots(
    *,
    symbols_meta: list[dict[str, Any]],
    equity: float,
    cfg: SmartGridConfig,
) -> list[PairSlot]:
    """Rank-weighted USDT slots that fit equity after reserve."""
    if not symbols_meta:
        return []
    budgets = list(cfg.pair_budgets_usdt)[: max(1, int(cfg.max_active_pairs))]
    levels = list(cfg.pair_levels)[: len(budgets)]
    while len(levels) < len(budgets):
        levels.append(3)
    deploy = max(0.0, equity * (1.0 - cfg.reserve_frac))
    n = min(len(budgets), len(symbols_meta))
    # Stretch each slot so N grid orders can clear exchange min notional
    sized: list[tuple[float, int]] = []
    for i in range(n):
        lv = max(1, int(levels[i]))
        need = cfg.min_notional * lv * 1.05
        b = max(float(budgets[i]), need)
        sized.append((b, lv))
    want = sum(b for b, _ in sized)
    scale = 1.0 if want <= 0 else min(1.0, deploy / want)
    slots: list[PairSlot] = []
    for i, meta in enumerate(symbols_meta[:n]):
        b, lv = sized[i]
        b = float(b) * scale
        if b < cfg.min_notional:
            continue
        if b < cfg.min_notional * lv:
            lv = max(1, min(lv, int(b // cfg.min_notional)))
        slots.append(
            PairSlot(
                symbol=str(meta["symbol"]),
                rank=i + 1,
                budget_usdt=round(b, 2),
                levels=lv,
                score=float(meta.get("score") or 0),
                change_15m_bps=float(meta.get("change_15m_bps") or 0),
                vol_ratio_30m=float(meta.get("vol_ratio_30m") or 0),
            )
        )
    return slots


def mark_inventory(
    state: SmartGridState,
    *,
    mid: float,
    inventory: float,
    min_notional: float,
    trail_bps: float,
    now: float | None = None,
) -> float:
    """Track entry + peak mid. Returns uPnL bps. SL price set in exit decision."""
    ts = time.time() if now is None else now
    inv_n = inventory * mid
    # Only clear trail state when truly flat (avoid wipe on dust blips / partials)
    if mid <= 0 or inv_n < min_notional * 0.35:
        state.entry_px = 0.0
        state.entry_ts = 0.0
        state.entry_is_seed = False
        state.peak_bps = 0.0
        state.peak_px = 0.0
        state.trail_sl_px = 0.0
        state.trail_armed = False
        state.inv_guard_reason = ""
        return 0.0
    if inv_n < min_notional:
        # Below tradeable size — keep peak/SL memory, no exit math yet
        return 0.0
    if state.entry_px <= 0:
        state.entry_px = mid
        state.entry_ts = ts
        state.entry_is_seed = True  # no fill known yet
        state.peak_bps = 0.0
        state.peak_px = mid
        state.trail_armed = False
        state.trail_sl_px = mid * (1.0 - abs(trail_bps) / 10_000)
    prev_peak = float(state.peak_px or 0.0)
    # Peak mid only moves up with pump
    state.peak_px = max(prev_peak, mid, float(state.entry_px))
    u_bps = (mid - state.entry_px) / state.entry_px * 10_000
    state.peak_bps = max(float(state.peak_bps), u_bps)
    return u_bps


def inventory_exit_decision(
    *,
    mid: float,
    inventory: float,
    tick_size: float,
    cfg: SmartGridConfig,
    state: SmartGridState,
    min_notional: float | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Stop-only exits (no sell-limit TP), fee-aware.

    - Until peak ≥ entry + arm_bps: hard stop = max(entry−hard%, peak−hard%)
      so a ≥1% drop from peak OR from entry both fire (user stop expectation)
    - After arm: trail = peak − 0.25% (ratchet up); mid ≤ trail → IOC sell
    """
    floor_n = float(min_notional if min_notional is not None else cfg.min_notional)
    if inventory * mid < floor_n:
        return None
    ts = time.time() if now is None else now
    trail = float(cfg.trail_sl_bps or 25.0)
    arm = float(getattr(cfg, "trail_arm_bps", 50.0) or 50.0)
    hard = float(getattr(cfg, "hard_sl_bps", None) or cfg.stop_loss_bps or 80.0)
    u_bps = mark_inventory(
        state,
        mid=mid,
        inventory=inventory,
        min_notional=floor_n,
        trail_bps=trail,
        now=ts,
    )
    held = ts - float(state.entry_ts or ts)
    entry = float(state.entry_px or mid)
    peak = float(state.peak_px or entry)
    peak_bps = (peak - entry) / entry * 10_000 if entry > 0 else 0.0

    # Arm tight trail only after pump covers fees + trail cushion
    if peak_bps >= arm:
        state.trail_armed = True
    hard_from_entry = entry * (1.0 - abs(hard) / 10_000)
    # Also stop if price gave back ≥ hard% from peak (even before arm)
    hard_from_peak = peak * (1.0 - abs(hard) / 10_000)
    hard_sl = max(hard_from_entry, hard_from_peak)
    trail_sl = peak * (1.0 - abs(trail) / 10_000)
    be = float(getattr(cfg, "breakeven_bps", 25.0) or 0.0)
    be_floor = entry * (1.0 + abs(be) / 10_000) if be > 0 else 0.0
    if state.trail_armed:
        # Ratchet with peak; never below prior SL; never below breakeven+fee once armed
        sl = max(float(state.trail_sl_px or 0.0), trail_sl, hard_from_entry, be_floor)
    else:
        # Pre-arm: entry hard OR peak giveback hard (whichever is higher = sooner)
        sl = hard_sl
    state.trail_sl_px = sl

    if mid <= sl:
        if state.trail_armed:
            kind = "trail"
            kind_bps = trail
        elif hard_from_peak >= hard_from_entry - 1e-15 and peak > entry * 1.0001:
            kind = "peak_hard"
            kind_bps = hard
        else:
            kind = "hard"
            kind_bps = hard
        state.inv_guard_reason = (
            f"{kind}_sl_{kind_bps:.0f}bps_hit"
            f"_mid{mid:.6g}_sl{sl:.6g}_peak{peak:.6g}_u{u_bps:.0f}"
            f"_armed{int(state.trail_armed)}"
        )
        state.last_exit_ts = ts
        return {
            "side": "sell",
            "price": mid * 0.9985,  # bot widens further on IOC retry
            "amount": inventory,
            "level": -1,
            "taker": True,
            "reason": state.inv_guard_reason,
        }

    # Optional max-hold (off by default)
    if float(cfg.max_hold_sec) > 0 and held >= float(cfg.max_hold_sec):
        state.inv_guard_reason = f"max_hold_{held:.0f}s_u{u_bps:.0f}"
        state.last_exit_ts = ts
        return {
            "side": "sell",
            "price": mid * 0.9985,
            "amount": inventory,
            "level": -1,
            "taker": True,
            "reason": state.inv_guard_reason,
        }

    # Hold — no resting TP
    if not cfg.use_maker_tp:
        state.inv_guard_reason = (
            f"hold_{'trail' if state.trail_armed else 'prearm'}"
            f"_sl{sl:.6g}_peak{peak:.6g}_u{u_bps:.0f}"
        )
        return None

    # 4) Maker TP — limit above mid/entry so pump fills early (lower fee)
    tp = max(float(cfg.take_profit_bps), round_trip_fee_bps(cfg) * 1.15, trail)
    base_tp = entry * (1.0 + tp / 10_000)
    chase_tp = mid * (1.0 + max(8.0, min(trail, 20.0)) / 10_000)
    sell_px = max(base_tp, chase_tp, mid * 1.0002)
    sell_px = min(sell_px, mid * (1.0 + max(trail * 2, tp) / 10_000))
    sell_px = max(tick_size, round(sell_px / tick_size) * tick_size)
    # Must stay above mid or LIMIT_MAKER rejects / becomes taker
    if sell_px <= mid:
        sell_px = max(tick_size, round((mid * 1.0003) / tick_size) * tick_size)
    state.inv_guard_reason = (
        f"maker_tp_sl{sl:.6g}_peak{float(state.peak_px):.6g}_u{u_bps:.0f}"
    )
    return {
        "side": "sell",
        "price": sell_px,
        "amount": inventory,
        "level": 1,
        "taker": False,
        "reason": state.inv_guard_reason,
        "trail_sl_px": sl,
        "peak_px": float(state.peak_px),
    }


def plan_grid(
    *,
    mid: float,
    inventory: float,
    quote_free: float,
    equity: float,
    tick_size: float,
    cfg: SmartGridConfig,
    state: SmartGridState,
    budget_usdt: float | None = None,
    levels_override: int | None = None,
    min_notional: float | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Return desired resting orders [{side, price, amount, level, taker?}]."""
    state.tick_bps = tick_bps(tick_size, mid)
    ok, why = symbol_tradeable(mid, tick_size, cfg)
    if not ok:
        state.last_reason = why
        state.rejected_symbol = why
        return []

    step = grid_step_bps(cfg)
    state.step_bps = step
    floor_n = float(min_notional if min_notional is not None else cfg.min_notional)
    n_levels = int(levels_override or cfg.levels)
    state.levels = n_levels
    half = max(1, n_levels // 2 if n_levels >= 2 else 1)
    buy_rungs = n_levels

    if state.center <= 0 or abs(mid - state.center) / state.center * 10_000 >= cfg.requote_bps:
        state.center = mid
    center = state.center
    state.lower = center * (1 - buy_rungs * step / 10_000)
    state.upper = center * (1 + max(1, half) * step / 10_000)

    inv_notional = inventory * mid
    long = inv_notional >= floor_n

    # Inventory-first: trailing SL exit (no maker TP by default)
    if long:
        exit_o = inventory_exit_decision(
            mid=mid,
            inventory=inventory,
            tick_size=tick_size,
            cfg=cfg,
            state=state,
            min_notional=floor_n,
            now=now,
        )
        if exit_o and exit_o.get("taker"):
            state.last_reason = str(exit_o.get("reason") or "inv_taker_exit")
            return [exit_o]
        # Pause buys while holding; hold flat until trail SL hits
        if cfg.pause_buys_when_long:
            budget_usdt = 0.0
        if exit_o and not exit_o.get("taker"):
            state.last_reason = str(exit_o.get("reason") or "inv_maker_tp")
            return [exit_o]
        state.last_reason = state.inv_guard_reason or "hold_trail_or_tp"
        return []

    # After a stop exit, cool off — stop fee-churn rebuys on the same name
    cool = float(getattr(cfg, "exit_cooloff_sec", 0.0) or 0.0)
    ts_now = time.time() if now is None else now
    if cool > 0 and float(state.last_exit_ts or 0) > 0:
        left = cool - (ts_now - float(state.last_exit_ts))
        if left > 0:
            state.last_reason = f"exit_cooloff_{left:.0f}s"
            return []

    if budget_usdt is None:
        budget = min(quote_free * cfg.quote_frac, equity * 0.9)
    else:
        budget = max(0.0, float(budget_usdt))
    # Global inventory cap across equity
    if equity > 0 and inv_notional >= equity * cfg.max_inv_frac:
        budget = 0.0
        state.inv_guard_reason = f"max_inv_frac_{inv_notional/equity:.2f}"
    state.budget_usdt = budget
    bid_budget = min(budget, quote_free * 0.95) if budget > 0 else 0.0
    if bid_budget > 0 and buy_rungs > 1 and bid_budget / buy_rungs < floor_n * 1.05:
        buy_rungs = max(1, int(bid_budget // (floor_n * 1.05)))
    per_bid = bid_budget / buy_rungs if buy_rungs else 0.0

    orders: list[dict[str, Any]] = []
    first_bps = max(8.0, min(float(cfg.first_bid_bps), step * 0.5))
    # Anchor bids to live mid (not stale center) so LIMIT_MAKER never crosses ask
    bid_ref = mid if mid > 0 else center
    for i in range(1, buy_rungs + 1):
        if i == 1:
            offset = first_bps
        else:
            offset = first_bps + (i - 1) * step
        buy_px = bid_ref * (1 - offset / 10_000)
        buy_px = max(tick_size, round(buy_px / tick_size) * tick_size)
        # Hard cap: at least 1 tick under mid
        if mid > 0 and buy_px >= mid:
            buy_px = max(tick_size, round((mid - tick_size) / tick_size) * tick_size)
        if per_bid >= floor_n * 1.02 and buy_px > 0 and buy_px < mid:
            amt = per_bid / buy_px
            orders.append({"side": "buy", "price": buy_px, "amount": amt, "level": -i, "taker": False})

    state.last_reason = (
        f"grid_step_{step:.0f}bps_budget_{budget:.1f}_bids_"
        f"{sum(1 for o in orders if o['side']=='buy')}_asks_"
        f"{sum(1 for o in orders if o['side']=='sell')}"
        + (f"_{state.inv_guard_reason}" if state.inv_guard_reason else "")
    )
    return orders


def smart_grid_status(
    state: SmartGridState, cfg: SmartGridConfig, mid: float, inventory: float
) -> dict[str, Any]:
    entry = float(state.entry_px or 0.0)
    sl = float(state.trail_sl_px or 0.0)
    u_bps = ((mid - entry) / entry * 10_000) if entry > 0 and mid > 0 else 0.0
    dist_sl = ((mid - sl) / mid * 10_000) if mid > 0 and sl > 0 else None
    return {
        "enabled": True,
        "style": "fee_aware_multi_smart_grid",
        "symbol": state.symbol or None,
        "center": state.center,
        "step_bps": state.step_bps or grid_step_bps(cfg),
        "lower": state.lower,
        "upper": state.upper,
        "tick_bps": state.tick_bps,
        "budget_usdt": state.budget_usdt,
        "levels": state.levels or cfg.levels,
        "last_reason": state.last_reason,
        "inv_guard": state.inv_guard_reason or None,
        "entry_px": state.entry_px or None,
        "peak_px": state.peak_px or None,
        "trail_sl_px": state.trail_sl_px or None,
        "trail_sl_bps": cfg.trail_sl_bps,
        "hard_sl_bps": getattr(cfg, "hard_sl_bps", cfg.stop_loss_bps),
        "trail_armed": bool(state.trail_armed),
        "unrealized_bps": round(u_bps, 1),
        "dist_to_sl_bps": round(dist_sl, 1) if dist_sl is not None else None,
        "peak_bps": state.peak_bps,
        "inventory": inventory,
        "mid": mid,
        "min_step_bps": cfg.min_step_bps,
        "fee_mult": cfg.fee_mult,
        "max_hold_sec": cfg.max_hold_sec,
        "take_profit_bps": cfg.take_profit_bps,
        "note": (
            "Stop-only: pre-arm hard = max(entry−1%, peak−1%); after +0.60% arm, "
            "trail peak−0.25% + breakeven floor. IOC sell; no maker TP."
        ),
    }


def multi_grid_status(
    book: MultiGridBook,
    cfg: SmartGridConfig,
    pair_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "enabled": True,
        "style": "fee_aware_multi_smart_grid",
        "multi": True,
        "max_active_pairs": cfg.max_active_pairs,
        "pair_budgets_usdt": list(cfg.pair_budgets_usdt),
        "last_reason": book.last_reason,
        "pairs": pair_rows,
        "note": (
            "2-pair focus (~$25×2): stop-only. Pre-arm max(entry−1%, peak−1%); "
            "armed trail peak−0.25% + breakeven. Fast bag checks between hot scans."
        ),
    }
