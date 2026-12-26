"""Confirmed N-bar pivots — no future leakage / no repaint after confirmation."""

from __future__ import annotations

from futures_ai_bot.structure.types import Candle, SwingPoint


def find_confirmed_pivots(candles: list[Candle], *, n: int = 3) -> list[SwingPoint]:
    """Return swing highs/lows confirmed with ``n`` bars on each side.

    A pivot at index ``i`` is only emitted once bars ``i+1..i+n`` exist, so the
    series never uses future data relative to the confirmation bar.
    """
    if n < 1:
        raise ValueError("pivot n must be >= 1")
    if len(candles) < (2 * n + 1):
        return []

    swings: list[SwingPoint] = []
    last_i = len(candles) - n  # exclusive upper bound for candidate i: i <= len-1-n
    for i in range(n, last_i):
        c = candles[i]
        left = candles[i - n : i]
        right = candles[i + 1 : i + n + 1]
        is_high = all(c.high > x.high for x in left) and all(c.high > x.high for x in right)
        is_low = all(c.low < x.low for x in left) and all(c.low < x.low for x in right)
        # Prefer the more extreme if both (rare on synthetic noise); skip dual labels.
        if is_high and is_low:
            continue
        if is_high:
            swings.append(
                SwingPoint(index=i, kind="high", price=float(c.high), open_time=int(c.open_time))
            )
        elif is_low:
            swings.append(
                SwingPoint(index=i, kind="low", price=float(c.low), open_time=int(c.open_time))
            )
    return swings


def label_swings(swings: list[SwingPoint]) -> list[SwingPoint]:
    """Attach HH/HL/LH/LL relative to the prior swing of the same kind."""
    last_high: SwingPoint | None = None
    last_low: SwingPoint | None = None
    out: list[SwingPoint] = []
    for s in swings:
        label = None
        if s.kind == "high":
            if last_high is not None:
                label = "HH" if s.price > last_high.price else "LH"
            last_high = s
        else:
            if last_low is not None:
                label = "HL" if s.price > last_low.price else "LL"
            last_low = s
        out.append(
            SwingPoint(
                index=s.index,
                kind=s.kind,
                price=s.price,
                open_time=s.open_time,
                label=label,  # type: ignore[arg-type]
            )
        )
    return out
