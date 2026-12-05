"""Fee-aware inventory-skew market maker (practical Avellaneda–Stoikov).

Core ideas (retail spot):
  reservation = mid − inventory_skew
  half_spread ≥ maker_fee + min_edge  (round-trips can clear fees)
  widen when realized vol rises; skew quotes against inventory
  hard inventory / daily-loss / kill handled by RiskManager

Not a guarantee of profit — adverse selection and fees still dominate if
vol spikes or fills are one-sided. Safety caps are mandatory.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass
class MMConfig:
    # Risk aversion / AS intensity (dimensionless-ish for relative vol)
    gamma: float = 0.15
    kappa: float = 1.5
    # Horizon scale for inventory penalty (larger → more skew)
    tau: float = 1.0
    # Fees & edge (fraction of price, not percent)
    maker_fee: float = 0.001  # Binance spot retail ~10 bps
    min_edge: float = 0.0003  # +3 bps per side after fee
    # Vol
    vol_ewma_alpha: float = 0.08
    vol_floor: float = 0.00015  # ~1.5 bps per poll min
    vol_widen_mult: float = 2.5
    # Quote structure
    quote_levels: int = 2
    level_spacing_bps: float = 8.0  # extra space between levels
    order_size: float = 500.0
    size_decay: float = 0.65  # outer levels smaller
    tick_size: float = 0.00001
    # Requote control
    requote_threshold_bps: float = 4.0
    # Inventory
    max_inventory: float = 2500.0
    skew_cap_bps: float = 25.0


@dataclass
class MMState:
    last_mid: float | None = None
    sigma: float = 0.0005  # relative vol per poll (EWMA)
    last_bid: float | None = None
    last_ask: float | None = None
    last_quotes: list[dict[str, Any]] = field(default_factory=list)
    round_trips: int = 0
    maker_fills: int = 0
    last_skip: str = ""


def _round_tick(price: float, tick: float, *, side: str) -> float:
    if tick <= 0:
        return price
    n = price / tick
    if side == "buy":
        return math.floor(n + 1e-12) * tick
    return math.ceil(n - 1e-12) * tick


def update_vol(state: MMState, mid: float, cfg: MMConfig) -> float:
    if mid <= 0:
        return state.sigma
    if state.last_mid and state.last_mid > 0:
        ret = abs(math.log(mid / state.last_mid))
        a = cfg.vol_ewma_alpha
        state.sigma = max(cfg.vol_floor, (1 - a) * state.sigma + a * ret)
    state.last_mid = mid
    return state.sigma


def compute_quotes(
    *,
    mid: float,
    inventory: float,
    cfg: MMConfig,
    state: MMState,
) -> list[dict[str, Any]]:
    """Return list of {side, price, amount, level_index} maker quotes."""
    if mid <= 0 or cfg.order_size <= 0:
        state.last_skip = "invalid mid/size"
        return []

    sigma = max(state.sigma, cfg.vol_floor)
    inv_frac = 0.0
    if cfg.max_inventory > 0:
        inv_frac = max(-1.0, min(1.0, inventory / cfg.max_inventory))

    # Reservation skew in price terms (AS-style with relative vol)
    skew_price = inv_frac * cfg.gamma * (sigma**2) * cfg.tau * mid
    max_skew = mid * (cfg.skew_cap_bps / 10_000.0)
    skew_price = max(-max_skew, min(max_skew, skew_price))
    reservation = mid - skew_price

    # Fee floor (per side) — without this, retail MM loses to fees on XPL-like books
    fee_floor = mid * (cfg.maker_fee + cfg.min_edge)

    # AS optimal half-spread (price units) + vol widen + inventory widen
    as_term = cfg.gamma * (sigma**2) * cfg.tau * mid
    try:
        as_term += (2.0 / max(cfg.gamma, 1e-6)) * math.log(1.0 + cfg.gamma / max(cfg.kappa, 1e-6)) * mid * 0.01
    except (ValueError, ZeroDivisionError):
        pass
    vol_widen = mid * sigma * cfg.vol_widen_mult
    inv_widen = mid * abs(inv_frac) * (cfg.skew_cap_bps / 10_000.0) * 0.5
    half = max(fee_floor, as_term * 0.5 + vol_widen * 0.5, fee_floor + inv_widen)

    quotes: list[dict[str, Any]] = []
    spacing = mid * (cfg.level_spacing_bps / 10_000.0)

    for i in range(max(1, cfg.quote_levels)):
        offset = half + i * spacing
        size = cfg.order_size * (cfg.size_decay**i)
        if size <= 0:
            continue

        bid_px = _round_tick(reservation - offset, cfg.tick_size, side="buy")
        ask_px = _round_tick(reservation + offset, cfg.tick_size, side="sell")

        # Never cross the book
        bid_px = min(bid_px, mid - cfg.tick_size)
        ask_px = max(ask_px, mid + cfg.tick_size)

        # Soft-size: shrink side that worsens inventory near caps
        buy_size = size * max(0.15, 1.0 - max(0.0, inv_frac))
        sell_size = size * max(0.15, 1.0 + min(0.0, inv_frac))
        sell_size = min(sell_size, max(0.0, inventory))

        can_buy = inventory + buy_size <= cfg.max_inventory + 1e-12
        # Spot: sell only what we hold (partial OK)
        can_sell = sell_size > 0

        # Truncate sizes to 1 decimal (typical Binance alt LOT_SIZE step 0.1)
        buy_size = math.floor(buy_size * 10 + 1e-12) / 10
        sell_size = math.floor(sell_size * 10 + 1e-12) / 10
        can_sell = sell_size >= 0.1

        if can_buy and bid_px > 0 and buy_size >= 0.1 and buy_size * bid_px >= 5.0:
            quotes.append(
                {
                    "side": "buy",
                    "price": round(bid_px, 8),
                    "amount": buy_size,
                    "level_index": i,
                }
            )
        if can_sell and ask_px > 0 and sell_size * ask_px >= 5.0:
            quotes.append(
                {
                    "side": "sell",
                    "price": round(ask_px, 8),
                    "amount": sell_size,
                    "level_index": i,
                }
            )
            inventory -= sell_size  # don't double-spend inventory across levels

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
    """True if we should cancel/replace resting quotes."""
    if not open_orders or not new_quotes or mid <= 0:
        return True
    open_bids = [float(o.price) for o in open_orders if str(o.side).lower() == "buy"]
    open_asks = [float(o.price) for o in open_orders if str(o.side).lower() == "sell"]
    new_bids = [q["price"] for q in new_quotes if q["side"] == "buy"]
    new_asks = [q["price"] for q in new_quotes if q["side"] == "sell"]
    thr = mid * (cfg.requote_threshold_bps / 10_000.0)
    if bool(open_bids) != bool(new_bids) or bool(open_asks) != bool(new_asks):
        return True
    if len(open_bids) != len(new_bids) or len(open_asks) != len(new_asks):
        return True
    if open_bids and new_bids and abs(max(open_bids) - max(new_bids)) > thr:
        return True
    if open_asks and new_asks and abs(min(open_asks) - min(new_asks)) > thr:
        return True
    return False


def mm_status_dict(cfg: MMConfig, state: MMState, inventory: float, mid: float) -> dict[str, Any]:
    half_floor_bps = (cfg.maker_fee + cfg.min_edge) * 10_000
    return {
        "enabled": True,
        "style": "avellaneda_stoikov_fee_aware",
        "mid": mid,
        "sigma": state.sigma,
        "inventory": inventory,
        "max_inventory": cfg.max_inventory,
        "inv_frac": (inventory / cfg.max_inventory) if cfg.max_inventory else 0.0,
        "best_bid": state.last_bid,
        "best_ask": state.last_ask,
        "half_spread_floor_bps": half_floor_bps,
        "maker_fee_bps": cfg.maker_fee * 10_000,
        "min_edge_bps": cfg.min_edge * 10_000,
        "quote_levels": cfg.quote_levels,
        "order_size": cfg.order_size,
        "maker_fills": state.maker_fills,
        "last_skip": state.last_skip,
        "quotes": state.last_quotes,
        "note": (
            "Quotes reservation-skewed by inventory; half-spread floored at "
            "maker_fee+min_edge so completed round-trips can clear fees. "
            "Widen on vol; kill/max-loss/inventory caps apply."
        ),
    }
