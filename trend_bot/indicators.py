"""EMA, ATR, Supertrend — the indicators most retail futures traders already know."""

from __future__ import annotations


def ema(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if period < 1 or len(values) < period:
        return out
    k = 2.0 / (period + 1)
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1.0 - k)
        out[i] = prev
    return out


def atr(high: list[float], low: list[float], close: list[float], period: int = 14) -> list[float | None]:
    n = len(close)
    out: list[float | None] = [None] * n
    if n < period + 1:
        return out
    trs = [high[0] - low[0]]
    for i in range(1, n):
        trs.append(max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1])))
    seed = sum(trs[1 : period + 1]) / period
    out[period] = seed
    prev = seed
    for i in range(period + 1, n):
        prev = (prev * (period - 1) + trs[i]) / period
        out[i] = prev
    return out


def sma(values: list[float | None], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if period < 1:
        return out
    for i in range(period - 1, len(values)):
        window = values[i - period + 1 : i + 1]
        if any(v is None for v in window):
            continue
        out[i] = sum(float(v) for v in window) / period
    return out


def stochastic(
    high: list[float],
    low: list[float],
    close: list[float],
    length: int = 15,
    k_smooth: int = 4,
    d_smooth: int = 4,
) -> tuple[list[float | None], list[float | None]]:
    """TradingView Stochastic: SMA-smoothed %K and %D."""
    raw: list[float | None] = [None] * len(close)
    for i in range(length - 1, len(close)):
        highest = max(high[i - length + 1 : i + 1])
        lowest = min(low[i - length + 1 : i + 1])
        span = highest - lowest
        raw[i] = 0.0 if span <= 0 else 100.0 * (close[i] - lowest) / span
    k = sma(raw, k_smooth)
    d = sma(k, d_smooth)
    return k, d


def supertrend(
    high: list[float],
    low: list[float],
    close: list[float],
    period: int = 10,
    multiplier: float = 3.0,
) -> tuple[list[float | None], list[int]]:
    """Return (line, direction). direction: 1 = uptrend, -1 = downtrend, 0 = warmup."""
    n = len(close)
    line: list[float | None] = [None] * n
    direction = [0] * n
    atrs = atr(high, low, close, period)
    final_upper = [0.0] * n
    final_lower = [0.0] * n
    started = False
    for i in range(n):
        if atrs[i] is None:
            continue
        hl2 = (high[i] + low[i]) / 2.0
        basic_upper = hl2 + multiplier * float(atrs[i])
        basic_lower = hl2 - multiplier * float(atrs[i])
        if not started:
            final_upper[i] = basic_upper
            final_lower[i] = basic_lower
            direction[i] = 1 if close[i] >= hl2 else -1
            line[i] = final_lower[i] if direction[i] == 1 else final_upper[i]
            started = True
            continue
        prev_u, prev_l = final_upper[i - 1], final_lower[i - 1]
        final_upper[i] = basic_upper if basic_upper < prev_u or close[i - 1] > prev_u else prev_u
        final_lower[i] = basic_lower if basic_lower > prev_l or close[i - 1] < prev_l else prev_l
        prev_dir = direction[i - 1] or 1
        if prev_dir == 1:
            direction[i] = -1 if close[i] < final_lower[i] else 1
        else:
            direction[i] = 1 if close[i] > final_upper[i] else -1
        line[i] = final_lower[i] if direction[i] == 1 else final_upper[i]
    return line, direction
