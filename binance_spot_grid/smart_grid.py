"""Fee-aware spot smart grid + multi-pair capital slots.

Research / product patterns (Gate, Bitget, Liquid Edge multi-pair):
  - step ≥ ~3× round-trip fees
  - fine-tick liquid pairs only
  - shared capital pool → rank-weighted slots (e.g. 20 / 10 / 6 USDT)
  - few levels per pair (3–5), not densespam
"""

from __future__ import annotations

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
    min_notional: float = 5.0
    # First buy closer to mid so hot dips fill (deeper rungs keep full step for fee edge)
    first_bid_bps: float = 18.0
    # Multi-pair: rank budgets (USDT) and grid counts — user: 6 / 10 / 20 style
    multi_enabled: bool = True
    max_active_pairs: int = 3
    pair_budgets_usdt: tuple[float, ...] = (20.0, 10.0, 6.0)
    pair_levels: tuple[int, ...] = (5, 4, 3)
    reserve_frac: float = 0.25  # keep cash buffer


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


@dataclass
class MultiGridBook:
    """Per-symbol grid states for concurrent hot pairs."""

    pairs: dict[str, SmartGridState] = field(default_factory=dict)
    last_reason: str = ""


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
    want = sum(budgets[: len(symbols_meta)])
    scale = 1.0 if want <= 0 else min(1.0, deploy / want)
    slots: list[PairSlot] = []
    for i, meta in enumerate(symbols_meta[: len(budgets)]):
        b = float(budgets[i]) * scale
        lv = int(levels[i])
        # Ensure each level can clear exchange min notional when possible
        if b < cfg.min_notional:
            continue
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
    # Prefer more bids on first move; half of levels as buy rungs
    half = max(1, n_levels // 2 if n_levels >= 2 else 1)
    buy_rungs = max(1, n_levels - (half if inventory * mid >= cfg.min_notional else 0))
    if n_levels <= 3:
        buy_rungs = n_levels if inventory * mid < cfg.min_notional else max(1, n_levels - 1)

    if state.center <= 0 or abs(mid - state.center) / state.center * 10_000 >= cfg.requote_bps:
        state.center = mid
    center = state.center
    state.lower = center * (1 - buy_rungs * step / 10_000)
    state.upper = center * (1 + max(1, half) * step / 10_000)

    inv_notional = inventory * mid
    long = inv_notional >= floor_n

    if long and mid <= state.lower * (1 - cfg.range_stop_bps / 10_000):
        state.last_reason = f"range_stop_{((mid - state.lower) / state.lower) * 10_000:.0f}bps"
        return [{"side": "sell", "price": mid * 0.999, "amount": inventory, "level": -1, "taker": True}]

    if budget_usdt is None:
        budget = min(quote_free * cfg.quote_frac, equity * 0.9)
    else:
        budget = max(0.0, float(budget_usdt))
    state.budget_usdt = budget
    # Don't overspend locked quote across multi-pair
    bid_budget = min(budget, quote_free * 0.95) if budget > 0 else 0.0
    # Collapse rungs if each would fall under exchange min notional
    if bid_budget > 0 and buy_rungs > 1 and bid_budget / buy_rungs < floor_n * 1.05:
        buy_rungs = max(1, int(bid_budget // (floor_n * 1.05)))
    per_bid = bid_budget / buy_rungs if buy_rungs else 0.0

    orders: list[dict[str, Any]] = []
    first_bps = max(8.0, min(float(cfg.first_bid_bps), step * 0.5))
    for i in range(1, buy_rungs + 1):
        # Rung 1: near-touch; deeper rungs: full fee-aware step
        if i == 1:
            offset = first_bps
        else:
            offset = first_bps + (i - 1) * step
        buy_px = center * (1 - offset / 10_000)
        buy_px = max(tick_size, round(buy_px / tick_size) * tick_size)
        if per_bid >= floor_n * 1.02 and buy_px > 0:
            amt = per_bid / buy_px
            orders.append({"side": "buy", "price": buy_px, "amount": amt, "level": -i, "taker": False})

    if long:
        sell_rungs = max(1, half)
        sell_amt = inventory / sell_rungs
        for i in range(1, sell_rungs + 1):
            sell_px = center * (1 + i * step / 10_000)
            sell_px = max(tick_size, round(sell_px / tick_size) * tick_size)
            if sell_amt * sell_px >= floor_n:
                orders.append(
                    {
                        "side": "sell",
                        "price": sell_px,
                        "amount": sell_amt,
                        "level": i,
                        "taker": False,
                    }
                )

    state.last_reason = (
        f"grid_step_{step:.0f}bps_budget_{budget:.1f}_bids_"
        f"{sum(1 for o in orders if o['side']=='buy')}_asks_"
        f"{sum(1 for o in orders if o['side']=='sell')}"
    )
    return orders


def smart_grid_status(
    state: SmartGridState, cfg: SmartGridConfig, mid: float, inventory: float
) -> dict[str, Any]:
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
        "inventory": inventory,
        "mid": mid,
        "min_step_bps": cfg.min_step_bps,
        "fee_mult": cfg.fee_mult,
        "note": (
            "Multi-pair hot grid: 20/10/6 USDT slots, step ≥3× fees, fine-tick only. "
            "Profit not guaranteed."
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
            "Concurrent hot grids: rank budgets ~20/10/6 USDT with 3–5 rungs each. "
            "Hot = +50% vol (30m/1h) + ~2% gain (5–15m)."
        ),
    }
