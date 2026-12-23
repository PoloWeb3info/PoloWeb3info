"""Lower-timeframe candle confirmation for a VWAP cross.

A long needs a bullish pattern on the latest closed candles of 1m, 2m, 3m, or 5m.
A short needs the bearish mirror. 2m, 3m, and 5m are built from closed 1m candles.
The still-forming 1m candle is ignored.
"""

from __future__ import annotations


def _body(bar: dict) -> float:
    return abs(float(bar["close"]) - float(bar["open"]))


def _range(bar: dict) -> float:
    return max(float(bar["high"]) - float(bar["low"]), 1e-12)


def _bull(bar: dict) -> bool:
    return float(bar["close"]) > float(bar["open"])


def _bear(bar: dict) -> bool:
    return float(bar["close"]) < float(bar["open"])


def closed_1m(bars: list[dict]) -> list[dict]:
    """Drop the forming minute. Binance leaves that candle last."""
    if len(bars) < 2:
        return []
    return bars[:-1]


def resample(bars_1m: list[dict], minutes: int) -> list[dict]:
    """Build a higher minute chart from closed 1m candles. Incomplete buckets are dropped."""
    if minutes <= 1:
        return list(bars_1m)
    span = minutes * 60
    buckets: dict[int, list[dict]] = {}
    order: list[int] = []
    for bar in bars_1m:
        key = int(bar["time"]) // span * span
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(bar)
    out = []
    for key in order:
        group = buckets[key]
        if len(group) < minutes:
            continue
        out.append({
            "time": key,
            "open": float(group[0]["open"]),
            "high": max(float(b["high"]) for b in group),
            "low": min(float(b["low"]) for b in group),
            "close": float(group[-1]["close"]),
            "volume": sum(float(b.get("volume") or 0) for b in group),
        })
    return out


def bullish_pattern(bars: list[dict]) -> str | None:
    if len(bars) < 2:
        return None
    a = bars[-1]
    b = bars[-2]
    rng = _range(a)
    body = _body(a)
    lower = min(float(a["open"]), float(a["close"])) - float(a["low"])
    upper = float(a["high"]) - max(float(a["open"]), float(a["close"]))
    if lower / rng >= 0.55 and body / rng <= 0.35 and upper / rng <= 0.20:
        return "Hammer"
    if (
        _bear(b)
        and _bull(a)
        and float(a["open"]) <= float(b["close"])
        and float(a["close"]) >= float(b["open"])
        and body > _body(b)
    ):
        return "Bullish Engulfing"
    if len(bars) < 3:
        return None
    c = bars[-3]
    if (
        _bear(c)
        and _body(b) / _range(b) <= 0.35
        and _bull(a)
        and float(a["close"]) > (float(c["open"]) + float(c["close"])) / 2
    ):
        return "Morning Star"
    if (
        _bull(c) and _bull(b) and _bull(a)
        and float(b["close"]) > float(c["close"])
        and float(a["close"]) > float(b["close"])
        and float(c["open"]) <= float(b["open"]) <= float(c["close"])
        and float(b["open"]) <= float(a["open"]) <= float(b["close"])
    ):
        return "Three White Soldiers"
    return None


def bearish_pattern(bars: list[dict]) -> str | None:
    if len(bars) < 2:
        return None
    a = bars[-1]
    b = bars[-2]
    rng = _range(a)
    body = _body(a)
    lower = min(float(a["open"]), float(a["close"])) - float(a["low"])
    upper = float(a["high"]) - max(float(a["open"]), float(a["close"]))
    if upper / rng >= 0.55 and body / rng <= 0.35 and lower / rng <= 0.20:
        return "Shooting Star"
    if (
        _bull(b)
        and _bear(a)
        and float(a["open"]) >= float(b["close"])
        and float(a["close"]) <= float(b["open"])
        and body > _body(b)
    ):
        return "Bearish Engulfing"
    if len(bars) < 3:
        return None
    c = bars[-3]
    if (
        _bull(c)
        and _body(b) / _range(b) <= 0.35
        and _bear(a)
        and float(a["close"]) < (float(c["open"]) + float(c["close"])) / 2
    ):
        return "Evening Star"
    if (
        _bear(c) and _bear(b) and _bear(a)
        and float(b["close"]) < float(c["close"])
        and float(a["close"]) < float(b["close"])
        and float(c["close"]) <= float(b["open"]) <= float(c["open"])
        and float(b["close"]) <= float(a["open"]) <= float(b["open"])
    ):
        return "Three Black Crows"
    return None


def pattern_confirm(side: str, bars_1m: list[dict]) -> tuple[bool, str]:
    """True when any of 1m, 2m, 3m, or 5m shows the matching closed-candle pattern."""
    closed = closed_1m(bars_1m)
    if len(closed) < 6:
        return False, "Not enough closed 1m candles for a pattern check"
    finder = bullish_pattern if side == "LONG" else bearish_pattern if side == "SHORT" else None
    if finder is None:
        return False, "No side to confirm"
    for minutes in (1, 2, 3, 5):
        name = finder(resample(closed, minutes)[-3:])
        if name:
            return True, f"{minutes}m {name}"
    want = "bullish" if side == "LONG" else "bearish"
    return False, f"VWAP cross is waiting for a {want} pattern on 1m, 2m, 3m, or 5m"
