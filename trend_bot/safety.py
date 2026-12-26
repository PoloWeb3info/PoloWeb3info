"""Shared live safety helpers. No chart analysis and no orders."""

from __future__ import annotations


def price_in_zone(price: float, zone_low: float, zone_high: float) -> bool:
    return zone_low > 0 and zone_high >= zone_low and zone_low <= price <= zone_high


def levels_from_fill(side: str, fill: float, sl_pct: float, rr: float = 1.0) -> tuple[float, float]:
    """Rebuild the planned stop distance and reward multiple from the actual fill."""
    dist = fill * sl_pct
    reward = dist * (rr if rr and rr > 0 else 1.0)
    if side == "LONG":
        return fill - dist, fill + reward
    return fill + dist, fill - reward


def fill_still_open(side: str, fill: float, stop: float, take: float) -> bool:
    """False when the fill is already through the planned stop or target."""
    if side == "LONG":
        return stop < fill < take
    return take < fill < stop
