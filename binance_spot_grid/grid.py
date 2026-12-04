"""Grid price math and level helpers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Side = Literal["buy", "sell"]


@dataclass(frozen=True)
class GridLevel:
    index: int
    price: float


def compute_grid_prices(
    lower: float,
    upper: float,
    levels: int,
    geometric: bool = False,
) -> list[float]:
    """Return `levels` prices inclusive of lower and upper bounds.

    Arithmetic: equal absolute spacing.
    Geometric: equal ratio spacing (useful for wide ranges).
    """
    if levels < 2:
        raise ValueError("levels must be >= 2")
    if upper <= lower:
        raise ValueError("upper must be > lower")
    if lower <= 0 or upper <= 0:
        raise ValueError("prices must be positive")

    if not geometric:
        step = (upper - lower) / (levels - 1)
        return [round(lower + i * step, 8) for i in range(levels)]

    ratio = (upper / lower) ** (1 / (levels - 1))
    prices = [round(lower * (ratio**i), 8) for i in range(levels)]
    prices[-1] = round(upper, 8)
    return prices


def build_levels(
    lower: float,
    upper: float,
    levels: int,
    geometric: bool = False,
) -> list[GridLevel]:
    prices = compute_grid_prices(lower, upper, levels, geometric=geometric)
    return [GridLevel(index=i, price=p) for i, p in enumerate(prices)]


def nearest_level_index(price: float, levels: list[GridLevel]) -> int:
    """Index of the grid level closest to `price`."""
    if not levels:
        raise ValueError("levels must not be empty")
    return min(range(len(levels)), key=lambda i: abs(levels[i].price - price))


def initial_orders(
    mid_price: float,
    levels: list[GridLevel],
    amount: float,
) -> list[dict]:
    """Place buys below market and sells above market.

    Returns a list of order specs: {side, price, amount, level_index}.
    Skips the level nearest to mid_price (no order at the spot).
    """
    if amount <= 0:
        raise ValueError("amount must be positive")
    skip = nearest_level_index(mid_price, levels)
    orders: list[dict] = []
    for level in levels:
        if level.index == skip:
            continue
        side: Side = "buy" if level.price < mid_price else "sell"
        orders.append(
            {
                "side": side,
                "price": level.price,
                "amount": amount,
                "level_index": level.index,
            }
        )
    return orders


def paired_order_after_fill(
    filled_side: Side,
    filled_level_index: int,
    levels: list[GridLevel],
    amount: float,
) -> dict | None:
    """After a fill, place the opposite side on the adjacent level.

    Buy fill at level i -> sell at level i+1 (if exists).
    Sell fill at level i -> buy at level i-1 (if exists).
    """
    if filled_side == "buy":
        target = filled_level_index + 1
        if target >= len(levels):
            return None
        return {
            "side": "sell",
            "price": levels[target].price,
            "amount": amount,
            "level_index": target,
        }

    target = filled_level_index - 1
    if target < 0:
        return None
    return {
        "side": "buy",
        "price": levels[target].price,
        "amount": amount,
        "level_index": target,
    }


def grid_spacing(levels: list[GridLevel]) -> float:
    """Average absolute spacing between consecutive levels."""
    if len(levels) < 2:
        return 0.0
    gaps = [
        levels[i + 1].price - levels[i].price for i in range(len(levels) - 1)
    ]
    return sum(gaps) / len(gaps)
