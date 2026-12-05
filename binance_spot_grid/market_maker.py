"""Advanced fee-aware inventory-skew market maker (practical Avellaneda–Stoikov).

Retail Spot realities (e.g. XPL):
  - Touch spread often << 2× maker fee → pure touch round-trips lose to fees.
  - Profit comes from: (1) oscillation through fee-floored levels,
    (2) inventory target so both sides can work, (3) cost-basis asks that
    lock round-trip edge after fees, (4) microprice skew vs adverse selection.

Core:
  fair = microprice(mid, imbalance) or mid
  reservation = fair − skew(inventory − target)
  half ≥ maker_fee + adaptive_edge; widen on vol
  asks floored by avg_cost×(1+2×fee+edge) when holding inventory
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass
class MMConfig:
    gamma: float = 0.15
    kappa: float = 1.5
    tau: float = 1.0
    maker_fee: float = 0.001
    min_edge: float = 0.0003
    # Adaptive edge band (fraction): tighten toward min when starved of fills
    edge_tight: float = 0.0001  # 1 bp
    edge_wide: float = 0.0006  # 6 bp
    vol_ewma_alpha: float = 0.08
    vol_floor: float = 0.00015
    vol_widen_mult: float = 2.5
    quote_levels: int = 3
    level_spacing_bps: float = 5.0
    order_size: float = 500.0
    size_decay: float = 0.7
    tick_size: float = 0.00001
    requote_threshold_bps: float = 6.0  # preserve queue priority
    max_inventory: float = 2500.0
    skew_cap_bps: float = 35.0
    # Hold ~45% of max inventory so asks can work (two-sided MM)
    target_inventory_frac: float = 0.45
    # Microprice weight on book imbalance ∈ [0,1]
    imbalance_weight: float = 0.65
    # Cycles without fill before tightening edge
    starve_cycles: int = 24


@dataclass
class MMState:
    last_mid: float | None = None
    sigma: float = 0.0005
    last_bid: float | None = None
    last_ask: float | None = None
    last_quotes: list[dict[str, Any]] = field(default_factory=list)
    round_trips: int = 0
    maker_fills: int = 0
    last_skip: str = ""
    avg_cost: float = 0.0  # inventory VWAP (quote per base)
    inv_base: float = 0.0
    cycles_since_fill: int = 0
    last_imbalance: float = 0.0
    last_fair: float | None = None
    adaptive_edge: float = 0.0003


def _round_tick(price: float, tick: float, *, side: str) -> float:
    if tick <= 0:
        return price
    n = price / tick
    if side == "buy":
        return math.floor(n + 1e-12) * tick
    return math.ceil(n - 1e-12) * tick


def book_imbalance(bids: list[Any] | None, asks: list[Any] | None, *, depth: int = 5) -> float:
    """+1 = bid-heavy (buy pressure), −1 = ask-heavy. Uses top `depth` notionals."""
    def _notional(levels: list[Any], n: int) -> float:
        total = 0.0
        for lvl in (levels or [])[:n]:
            if isinstance(lvl, (list, tuple)) and len(lvl) >= 2:
                total += float(lvl[0]) * float(lvl[1])
            elif isinstance(lvl, dict):
                qty = float(lvl.get("qty") or lvl.get("amount") or 0)
                total += float(lvl.get("price") or 0) * qty
        return total

    b = _notional(bids, depth)
    a = _notional(asks, depth)
    if b + a <= 0:
        return 0.0
    return max(-1.0, min(1.0, (b - a) / (b + a)))


def microprice(mid: float, imbalance: float, best_bid: float | None, best_ask: float | None, weight: float) -> float:
    if mid <= 0:
        return mid
    if best_bid and best_ask and best_ask > best_bid:
        # Standard microprice blend toward heavier side
        mp = best_bid * (1 + imbalance) / 2 + best_ask * (1 - imbalance) / 2
        # Also push fair with imbalance through half-spread
        half = 0.5 * (best_ask - best_bid)
        mp2 = mid + imbalance * half
        fair = 0.5 * (mp + mp2)
    else:
        fair = mid
    w = max(0.0, min(1.0, weight))
    return (1 - w) * mid + w * fair


def update_vol(state: MMState, mid: float, cfg: MMConfig) -> float:
    if mid <= 0:
        return state.sigma
    if state.last_mid and state.last_mid > 0:
        ret = abs(math.log(mid / state.last_mid))
        a = cfg.vol_ewma_alpha
        state.sigma = max(cfg.vol_floor, (1 - a) * state.sigma + a * ret)
    state.last_mid = mid
    return state.sigma


def note_fill(state: MMState, *, side: str, price: float, amount: float) -> None:
    """Update inventory VWAP / round-trip counters after a maker fill."""
    state.maker_fills += 1
    state.cycles_since_fill = 0
    px = float(price)
    amt = float(amount)
    if amt <= 0 or px <= 0:
        return
    side_l = side.lower()
    if side_l == "buy":
        new_inv = state.inv_base + amt
        if new_inv > 0:
            state.avg_cost = (state.avg_cost * state.inv_base + px * amt) / new_inv
        state.inv_base = new_inv
    elif side_l == "sell":
        if state.inv_base > 0 and px > state.avg_cost * (1 + 1e-12):
            state.round_trips += 1
        state.inv_base = max(0.0, state.inv_base - amt)
        if state.inv_base <= 1e-12:
            state.inv_base = 0.0
            state.avg_cost = 0.0


def _adaptive_edge(state: MMState, cfg: MMConfig, inv_error: float) -> float:
    """Tighten when starved; widen when inventory is stressed."""
    edge = cfg.min_edge
    if state.cycles_since_fill >= cfg.starve_cycles:
        edge = cfg.edge_tight
    if abs(inv_error) > 0.55:
        edge = max(edge, cfg.edge_wide)
    state.adaptive_edge = edge
    return edge


def compute_quotes(
    *,
    mid: float,
    inventory: float,
    cfg: MMConfig,
    state: MMState,
    imbalance: float = 0.0,
    best_bid: float | None = None,
    best_ask: float | None = None,
) -> list[dict[str, Any]]:
    """Return list of {side, price, amount, level_index} maker quotes."""
    if mid <= 0 or cfg.order_size <= 0:
        state.last_skip = "invalid mid/size"
        return []

    state.last_imbalance = imbalance
    # Keep inv tracker roughly in sync if bot restarts mid-session
    if abs(state.inv_base - inventory) > max(1.0, 0.05 * max(inventory, 1.0)):
        state.inv_base = inventory
        if inventory <= 0:
            state.avg_cost = 0.0

    sigma = max(state.sigma, cfg.vol_floor)
    target = cfg.max_inventory * max(0.0, min(1.0, cfg.target_inventory_frac))
    inv_error = 0.0
    if cfg.max_inventory > 0:
        inv_error = max(-1.0, min(1.0, (inventory - target) / cfg.max_inventory))

    fair = microprice(mid, imbalance, best_bid, best_ask, cfg.imbalance_weight)
    state.last_fair = fair

    # Skew reservation against inventory error (want to return to target)
    skew_price = inv_error * cfg.gamma * max(sigma, 0.0004) * cfg.tau * fair * 8.0
    # Extra microprice chase: lean with flow a little when flat-ish
    skew_price -= imbalance * fair * (cfg.skew_cap_bps / 10_000.0) * 0.35
    max_skew = fair * (cfg.skew_cap_bps / 10_000.0)
    skew_price = max(-max_skew, min(max_skew, skew_price))
    reservation = fair - skew_price

    edge = _adaptive_edge(state, cfg, inv_error)
    fee_floor = fair * (cfg.maker_fee + edge)

    as_term = cfg.gamma * (sigma**2) * cfg.tau * fair
    try:
        as_term += (
            (2.0 / max(cfg.gamma, 1e-6))
            * math.log(1.0 + cfg.gamma / max(cfg.kappa, 1e-6))
            * fair
            * 0.01
        )
    except (ValueError, ZeroDivisionError):
        pass
    vol_widen = fair * sigma * cfg.vol_widen_mult
    inv_widen = fair * abs(inv_error) * (cfg.skew_cap_bps / 10_000.0) * 0.45
    half = max(fee_floor, as_term * 0.5 + vol_widen * 0.5, fee_floor + inv_widen)

    # Cost-basis ask floor: lock fee+edge round-trip when we hold inventory
    cost_ask_floor = 0.0
    if inventory > 0 and state.avg_cost > 0:
        cost_ask_floor = state.avg_cost * (1.0 + 2.0 * cfg.maker_fee + edge)

    quotes: list[dict[str, Any]] = []
    spacing = fair * (cfg.level_spacing_bps / 10_000.0)
    inv_left = inventory

    # Size tilt: below target → bigger bids; above → bigger asks
    buy_tilt = max(0.2, 1.0 - max(0.0, inv_error) * 1.4)
    sell_tilt = max(0.2, 1.0 + min(0.0, inv_error) * 1.4)
    if inv_error < -0.15:  # need to accumulate
        buy_tilt = min(1.35, buy_tilt + 0.35)
        sell_tilt = max(0.15, sell_tilt * 0.5)
    elif inv_error > 0.15:  # overweight
        sell_tilt = min(1.35, sell_tilt + 0.35)
        buy_tilt = max(0.15, buy_tilt * 0.5)

    for i in range(max(1, cfg.quote_levels)):
        # Near-touch aggression on the inventory-correcting side (still ≥ fee floor)
        side_half_bid = half * (0.85 if inv_error < -0.1 else 1.0)
        side_half_ask = half * (0.85 if inv_error > 0.1 else 1.0)
        offset_bid = side_half_bid + i * spacing
        offset_ask = side_half_ask + i * spacing
        size = cfg.order_size * (cfg.size_decay**i)
        if size <= 0:
            continue

        bid_px = _round_tick(reservation - offset_bid, cfg.tick_size, side="buy")
        ask_px = _round_tick(reservation + offset_ask, cfg.tick_size, side="sell")

        # Never cross the book / fair
        bid_px = min(bid_px, fair - cfg.tick_size, mid - cfg.tick_size)
        ask_px = max(ask_px, fair + cfg.tick_size, mid + cfg.tick_size)
        if cost_ask_floor > 0:
            ask_px = max(ask_px, _round_tick(cost_ask_floor, cfg.tick_size, side="sell"))

        buy_size = size * buy_tilt
        sell_size = min(size * sell_tilt, max(0.0, inv_left))
        # Always keep a min-notional ask once we hold enough base (else no RTs)
        if ask_px > 0 and inv_left * ask_px >= 5.0:
            min_sell = math.ceil((5.0 / ask_px) * 10 - 1e-12) / 10
            sell_size = max(sell_size, min(inv_left, min_sell))
            # Below ~half target: only first level ask (preserve inventory build)
            if inv_error < -0.2 and i > 0:
                sell_size = 0.0

        can_buy = inventory + buy_size <= cfg.max_inventory + 1e-12
        buy_size = math.floor(buy_size * 10 + 1e-12) / 10
        sell_size = math.floor(sell_size * 10 + 1e-12) / 10

        if can_buy and bid_px > 0 and buy_size >= 0.1 and buy_size * bid_px >= 5.0:
            quotes.append(
                {
                    "side": "buy",
                    "price": round(bid_px, 8),
                    "amount": buy_size,
                    "level_index": i,
                }
            )
        if sell_size >= 0.1 and ask_px > 0 and sell_size * ask_px >= 5.0:
            quotes.append(
                {
                    "side": "sell",
                    "price": round(ask_px, 8),
                    "amount": sell_size,
                    "level_index": i,
                }
            )
            inv_left -= sell_size

    state.last_skip = "" if quotes else "no quotable sides"
    state.last_quotes = quotes
    if quotes:
        buys = [q["price"] for q in quotes if q["side"] == "buy"]
        sells = [q["price"] for q in quotes if q["side"] == "sell"]
        state.last_bid = max(buys) if buys else None
        state.last_ask = min(sells) if sells else None
    return quotes


def should_requote(
    *,
    mid: float,
    new_quotes: list[dict[str, Any]],
    open_orders: list[Any],
    cfg: MMConfig,
) -> bool:
    """True if we should cancel/replace resting quotes. Biased to hold queue."""
    if not open_orders or not new_quotes or mid <= 0:
        return True
    open_bids = [float(o.price) for o in open_orders if str(o.side).lower() == "buy"]
    open_asks = [float(o.price) for o in open_orders if str(o.side).lower() == "sell"]
    new_bids = [q["price"] for q in new_quotes if q["side"] == "buy"]
    new_asks = [q["price"] for q in new_quotes if q["side"] == "sell"]
    thr = mid * (cfg.requote_threshold_bps / 10_000.0)
    # Must requote if a side appears/disappears (e.g. inventory enables asks)
    if bool(open_bids) != bool(new_bids) or bool(open_asks) != bool(new_asks):
        return True
    if abs(len(open_bids) - len(new_bids)) > 1 or abs(len(open_asks) - len(new_asks)) > 1:
        return True
    if open_bids and new_bids and abs(max(open_bids) - max(new_bids)) > thr:
        return True
    if open_asks and new_asks and abs(min(open_asks) - min(new_asks)) > thr:
        return True
    return False


def mm_status_dict(cfg: MMConfig, state: MMState, inventory: float, mid: float) -> dict[str, Any]:
    target = cfg.max_inventory * cfg.target_inventory_frac
    return {
        "enabled": True,
        "style": "as_fee_aware_target_inv_microprice",
        "mid": mid,
        "fair": state.last_fair,
        "sigma": state.sigma,
        "imbalance": state.last_imbalance,
        "inventory": inventory,
        "target_inventory": target,
        "avg_cost": state.avg_cost,
        "max_inventory": cfg.max_inventory,
        "inv_frac": (inventory / cfg.max_inventory) if cfg.max_inventory else 0.0,
        "best_bid": state.last_bid,
        "best_ask": state.last_ask,
        "half_spread_floor_bps": (cfg.maker_fee + state.adaptive_edge) * 10_000,
        "adaptive_edge_bps": state.adaptive_edge * 10_000,
        "maker_fee_bps": cfg.maker_fee * 10_000,
        "min_edge_bps": cfg.min_edge * 10_000,
        "quote_levels": cfg.quote_levels,
        "order_size": cfg.order_size,
        "maker_fills": state.maker_fills,
        "round_trips": state.round_trips,
        "cycles_since_fill": state.cycles_since_fill,
        "last_skip": state.last_skip,
        "quotes": state.last_quotes,
        "note": (
            "Target-inventory AS MM: microprice skew, adaptive edge, cost-basis "
            "ask floor (avg_cost×(1+2×fee+edge)), vol widen, queue-preserving requotes."
        ),
    }
