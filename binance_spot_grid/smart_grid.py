"""Fee-aware spot smart grid (research-aligned).

Google/exchange grid guides converge on:
  - step must clear ~2–3× round-trip fees or the bot fee-churns
  - liquid pairs only; avoid coarse tick sizes (1 tick ≫ fees)
  - few levels (5–12), not densespam
  - range/stop discipline; don't IOC-scalp noise

This module plans resting post-only grid quotes around mid.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

Side = Literal["buy", "sell"]


@dataclass
class SmartGridConfig:
    taker_fee: float = 0.001
    maker_fee: float = 0.001
    fee_mult: float = 3.0  # step >= fee_mult × round-trip
    min_step_bps: float = 60.0
    levels: int = 6  # total quotes preference (buys+sells)
    quote_frac: float = 0.85  # deploy fraction of free quote across bids
    max_tick_bps: float = 10.0  # reject BANK-like 100bps ticks
    range_stop_bps: float = 180.0  # flatten if mid breaks below lowest buy by this
    requote_bps: float = 25.0  # rebuild if mid drifts this far from grid center
    min_notional: float = 5.0


@dataclass
class SmartGridState:
    center: float = 0.0
    step_bps: float = 0.0
    lower: float = 0.0
    upper: float = 0.0
    last_reason: str = ""
    tick_bps: float = 0.0
    rejected_symbol: str = ""


def round_trip_fee_bps(cfg: SmartGridConfig) -> float:
    # Conservative: assume taker on at least one side in thin books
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


def plan_grid(
    *,
    mid: float,
    inventory: float,
    quote_free: float,
    equity: float,
    tick_size: float,
    cfg: SmartGridConfig,
    state: SmartGridState,
) -> list[dict[str, Any]]:
    """Return desired resting orders [{side, price, amount, level}]."""
    state.tick_bps = tick_bps(tick_size, mid)
    ok, why = symbol_tradeable(mid, tick_size, cfg)
    if not ok:
        state.last_reason = why
        state.rejected_symbol = why
        return []

    step = grid_step_bps(cfg)
    state.step_bps = step
    half = max(2, int(cfg.levels // 2))

    # Rebuild center if empty or mid drifted
    if state.center <= 0 or abs(mid - state.center) / state.center * 10_000 >= cfg.requote_bps:
        state.center = mid
    center = state.center
    state.lower = center * (1 - half * step / 10_000)
    state.upper = center * (1 + half * step / 10_000)

    inv_notional = inventory * mid
    long = inv_notional >= cfg.min_notional

    # Range stop: dump if price collapses through grid
    if long and mid <= state.lower * (1 - cfg.range_stop_bps / 10_000):
        state.last_reason = f"range_stop_{((mid - state.lower) / state.lower) * 10_000:.0f}bps"
        return [{"side": "sell", "price": mid * 0.999, "amount": inventory, "level": -1, "taker": True}]

    orders: list[dict[str, Any]] = []
    bid_budget = min(quote_free * cfg.quote_frac, equity * 0.9)
    per_bid = bid_budget / half if half else 0.0

    for i in range(1, half + 1):
        buy_px = center * (1 - i * step / 10_000)
        buy_px = max(tick_size, round(buy_px / tick_size) * tick_size)
        if per_bid >= cfg.min_notional and buy_px > 0:
            amt = per_bid / buy_px
            orders.append({"side": "buy", "price": buy_px, "amount": amt, "level": -i, "taker": False})

    if long:
        # Ladder asks from cost-ish center upward (sell into strength)
        sell_amt = inventory / half
        for i in range(1, half + 1):
            sell_px = center * (1 + i * step / 10_000)
            sell_px = max(tick_size, round(sell_px / tick_size) * tick_size)
            if sell_amt * sell_px >= cfg.min_notional:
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
        f"grid_step_{step:.0f}bps_center_{center:.6g}_bids_{sum(1 for o in orders if o['side']=='buy')}"
        f"_asks_{sum(1 for o in orders if o['side']=='sell')}"
    )
    return orders


def smart_grid_status(state: SmartGridState, cfg: SmartGridConfig, mid: float, inventory: float) -> dict[str, Any]:
    return {
        "enabled": True,
        "style": "fee_aware_smart_grid",
        "center": state.center,
        "step_bps": state.step_bps or grid_step_bps(cfg),
        "lower": state.lower,
        "upper": state.upper,
        "tick_bps": state.tick_bps,
        "last_reason": state.last_reason,
        "inventory": inventory,
        "mid": mid,
        "min_step_bps": cfg.min_step_bps,
        "fee_mult": cfg.fee_mult,
        "note": (
            "Smart grid: spacing ≥3× fees, fine-tick liquid pairs only, post-only ladder. "
            "No IOC noise scalp. Profit not guaranteed."
        ),
    }
