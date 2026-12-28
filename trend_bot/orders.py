"""Order size checks. No signal rules and no orders."""

from __future__ import annotations

MIN_QUOTE = 10_000_000
HARD_NOTIONAL = 30.0
# Leave room so a normal worse fill still lands near $30.
ORDER_NOTIONAL = 29.70
# A real sizing error, not ordinary slippage.
FILL_HARD_NOTIONAL = 31.50


def size_quantity(price: float, step: float, min_qty: float, min_notional: float) -> float:
    """Size a little under $30. Skip when the exchange minimum is above the $30 cap."""
    if price <= 0 or step <= 0:
        return 0.0
    if min_notional > HARD_NOTIONAL or min_qty * price > HARD_NOTIONAL:
        return 0.0
    raw = ORDER_NOTIONAL / price
    steps = int(raw / step + 1e-9)
    qty = round(steps * step, 12)
    if qty * price > ORDER_NOTIONAL:
        qty -= step
    if qty < min_qty or qty * price < min_notional or qty <= 0:
        return 0.0
    if qty * price > HARD_NOTIONAL + 1e-9:
        return 0.0
    return qty


def minimum_order_reason(
    price: float,
    step: float,
    min_qty: float,
    min_notional: float,
    cap: float = HARD_NOTIONAL,
) -> str:
    """Empty when a capped order meets the exchange minimum at this price."""
    if price <= 0 or step <= 0 or cap <= 0:
        return "Not traded: exchange filters unavailable"
    steps = int((cap / price) / step + 1e-9)
    qty = round(steps * step, 12)
    if qty * price > cap:
        qty -= step
    need = max(float(min_notional), float(min_qty) * float(price))
    if qty <= 0 or qty + 1e-12 < min_qty or qty * price + 1e-9 < min_notional:
        shown = f"{need:.0f}" if abs(need - round(need)) < 0.05 else f"{need:.2f}"
        order = f"{cap:.0f}" if abs(cap - round(cap)) < 0.05 else f"{cap:.2f}"
        return f"Not traded: Binance minimum is ${shown}, bot order is ${order}"
    return ""
