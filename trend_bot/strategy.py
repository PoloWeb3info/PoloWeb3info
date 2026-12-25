"""Chart analysis only. No indicators.

Closed 15m candles set the swing structure, support, resistance, confusion zone, and direction.
A closed 5m or 15m candle may confirm the entry. A forming candle does not create or close a signal.
A new entry is skipped when that confirmation close is already outside the 0.25% level band.
A trade level is a clear swing that price left by at least 0.5% and has not closed through. A nearby noise high or low is not a level.
Resistance must still be above the last closed 15m close. Support must still be below it. If that close is already through the nearest swing, use the next held swing, or skip when that level is unclear.
A new entry is skipped when the chart stop is inside normal 15m noise, or when live price has already moved back through the level after the confirmation close.
A hammer or other bullish reversal is not a long if the last closed candle is below support, or support has already been closed through. A long needs a close back at or above support.
A shooting star or other bearish reversal is not a short if the last closed candle is above resistance, or resistance has already been closed through. A short needs a close back at or below resistance.
A new entry follows the chart plan in order: closed 15m structure, a clear held level, whether that level is held, broken, or reclaimed, rejection at the level, entry location, the stop, then room to the next structure. A candle pattern may confirm only after those steps pass. A hammer, shooting star, or a bullish or bearish candle never creates a signal by itself.
"""

from __future__ import annotations

from dataclasses import dataclass

RR = 1.0
WING = 2
NEAR = 0.0025
ZONE_BARS = 6
ZONE_BAR_SEC = 300
BUFFER = 0.0004
MAX_SL = 0.0125
MIN_SL = 0.0015
MIN_CLOSED = 40
MIN_RANGE = 0.005


@dataclass
class Signal:
    symbol: str
    side: str  # LONG | SHORT | WAIT
    reason: str
    entry: float
    stop: float
    take: float
    sl_pct: float
    rr: float
    trend_15m: str
    trend_1h: str
    supertrend: float
    ema21: float
    ema50: float
    ema200: float
    atr: float
    vwap: float = 0.0
    size_scale: float = 1.0
    support: float = 0.0
    resistance: float = 0.0
    support_note: str = ""
    resistance_note: str = ""
    pattern: str = ""
    pattern_tf: str = "15m"
    pattern_time: int = 0
    close_side: str = "WAIT"
    entry_ok: bool = True
    plan_steps: list | None = None

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "reason": self.reason,
            "entry": round(self.entry, 8),
            "stop": round(self.stop, 8),
            "take": round(self.take, 8),
            "sl_pct": round(self.sl_pct * 100, 3),
            "size_scale": round(self.size_scale, 4),
            "rr": self.rr,
            "trend_15m": self.trend_15m,
            "trend_1h": self.trend_1h,
            "supertrend": round(self.supertrend, 8),
            "ema21": round(self.ema21, 8),
            "ema50": round(self.ema50, 8),
            "ema200": round(self.ema200, 8),
            "atr": round(self.atr, 8),
            "vwap": round(self.vwap, 8),
            "support": round(self.support, 8),
            "resistance": round(self.resistance, 8),
            "support_note": self.support_note,
            "resistance_note": self.resistance_note,
            "pattern": self.pattern,
            "pattern_tf": self.pattern_tf,
            "pattern_time": self.pattern_time,
            "close_side": self.close_side,
            "entry_ok": self.entry_ok,
            "plan_steps": list(self.plan_steps or []),
        }


def levels_from_fill(side: str, fill: float, sl_pct: float, rr: float = 1.0) -> tuple[float, float]:
    """Rebuild the planned stop distance and reward multiple from the actual fill."""
    dist = fill * sl_pct
    reward = dist * (rr if rr and rr > 0 else 1.0)
    if side == "LONG":
        return fill - dist, fill + reward
    return fill + dist, fill - reward


def entry_zone(side: str, support: float, resistance: float, confirm_open: float, confirm_close: float) -> tuple[float, float] | None:
    """LONG zone is held support up to the confirmation body low, capped at 0.25%. SHORT is the mirror."""
    if side == "LONG":
        level = float(support or 0)
        if level <= 0:
            return None
        body_low = min(float(confirm_open), float(confirm_close))
        zone_high = min(level * (1 + NEAR), body_low) if body_low >= level else level
        if zone_high < level:
            zone_high = level
        return level, zone_high
    if side == "SHORT":
        level = float(resistance or 0)
        if level <= 0:
            return None
        body_high = max(float(confirm_open), float(confirm_close))
        zone_low = max(level * (1 - NEAR), body_high) if body_high <= level else level
        if zone_low > level:
            zone_low = level
        return zone_low, level
    return None


def price_in_zone(price: float, zone_low: float, zone_high: float) -> bool:
    return zone_low > 0 and zone_high >= zone_low and zone_low <= price <= zone_high


def zone_confirm_close(pattern_time: int, pattern_tf: str) -> int:
    step = ZONE_BAR_SEC if pattern_tf == "5m" else 900
    return int(pattern_time or 0) + step


def zone_expires_at(pattern_time: int, pattern_tf: str) -> int:
    return zone_confirm_close(pattern_time, pattern_tf) + ZONE_BARS * ZONE_BAR_SEC


def fill_still_open(side: str, fill: float, stop: float, take: float) -> bool:
    """False when the fill is already through the planned stop or target."""
    if side == "LONG":
        return stop < fill < take
    return take < fill < stop


def _wait(symbol: str, reason: str, price: float = 0.0, trend: str = "—", support: float = 0.0, resistance: float = 0.0, pattern: str = "") -> Signal:
    return Signal(
        symbol=symbol,
        side="WAIT",
        reason=reason,
        entry=price,
        stop=0.0,
        take=0.0,
        sl_pct=0.0,
        rr=RR,
        trend_15m=trend,
        trend_1h="—",
        supertrend=0.0,
        ema21=0.0,
        ema50=0.0,
        ema200=0.0,
        atr=0.0,
        support=support,
        resistance=resistance,
        pattern=pattern,
        close_side="WAIT",
        entry_ok=False,
    )


def _px(bar: dict, key: str) -> float:
    return float(bar[key])


def _body(bar: dict) -> float:
    return abs(_px(bar, "close") - _px(bar, "open"))


def _span(bar: dict) -> float:
    return max(_px(bar, "high") - _px(bar, "low"), 1e-12)


def _bull(bar: dict) -> bool:
    return _px(bar, "close") > _px(bar, "open")


def _bear(bar: dict) -> bool:
    return _px(bar, "close") < _px(bar, "open")


def _swings(bars: list[dict]) -> tuple[list[dict], list[dict]]:
    highs: list[dict] = []
    lows: list[dict] = []
    for i in range(WING, len(bars) - WING):
        hi = _px(bars[i], "high")
        lo = _px(bars[i], "low")
        left_h = [_px(bars[i - j], "high") for j in range(1, WING + 1)]
        right_h = [_px(bars[i + j], "high") for j in range(1, WING + 1)]
        left_l = [_px(bars[i - j], "low") for j in range(1, WING + 1)]
        right_l = [_px(bars[i + j], "low") for j in range(1, WING + 1)]
        if hi > max(left_h) and hi > max(right_h):
            highs.append({"time": int(bars[i]["time"]), "price": hi, "index": i, "kind": "high"})
        if lo < min(left_l) and lo < min(right_l):
            lows.append({"time": int(bars[i]["time"]), "price": lo, "index": i, "kind": "low"})
    return highs, lows


def _trend(highs: list[dict], lows: list[dict], close: float | None = None) -> str:
    if len(highs) < 2 or len(lows) < 2:
        return "—"
    higher_high = highs[-1]["price"] > highs[-2]["price"]
    higher_low = lows[-1]["price"] > lows[-2]["price"]
    lower_high = highs[-1]["price"] < highs[-2]["price"]
    lower_low = lows[-1]["price"] < lows[-2]["price"]
    if higher_high and higher_low:
        trend = "UP"
    elif lower_high and lower_low:
        trend = "DOWN"
    else:
        trend = "RANGE"
    # A close through the last swing ends that trend. The old label must not stay.
    if close:
        if trend == "UP" and close < lows[-1]["price"]:
            return "RANGE"
        if trend == "DOWN" and close > highs[-1]["price"]:
            return "RANGE"
    return trend


def _day_levels(bars: list[dict]) -> tuple[float, float]:
    if not bars:
        return 0.0, 0.0
    day = int(bars[-1]["time"]) - (int(bars[-1]["time"]) % 86400)
    todays = [b for b in bars if int(b["time"]) >= day] or bars[-1:]
    return max(_px(b, "high") for b in todays), min(_px(b, "low") for b in todays)


def _prev_day_levels(bars: list[dict]) -> tuple[float, float]:
    if not bars:
        return 0.0, 0.0
    day = int(bars[-1]["time"]) - (int(bars[-1]["time"]) % 86400)
    prev = [b for b in bars if day - 86400 <= int(b["time"]) < day]
    if not prev:
        return 0.0, 0.0
    return max(_px(b, "high") for b in prev), min(_px(b, "low") for b in prev)


def _structure_event(closed: list[dict], highs: list[dict], lows: list[dict], trend: str) -> str:
    if not closed or not highs or not lows:
        return ""
    close = _px(closed[-1], "close")
    last_i = len(closed) - 1
    swing_high = highs[-1] if highs[-1]["index"] < last_i else (highs[-2] if len(highs) > 1 else None)
    swing_low = lows[-1] if lows[-1]["index"] < last_i else (lows[-2] if len(lows) > 1 else None)
    if swing_high and close > swing_high["price"]:
        return "BOS up" if trend == "UP" else "CHoCH up"
    if swing_low and close < swing_low["price"]:
        return "BOS down" if trend == "DOWN" else "CHoCH down"
    return ""


def _sweep(bar: dict, support: float, resistance: float) -> str:
    if support and _px(bar, "low") < support and _px(bar, "close") > support:
        return "bullish liquidity sweep"
    if resistance and _px(bar, "high") > resistance and _px(bar, "close") < resistance:
        return "bearish liquidity sweep"
    return ""


def _double_bottom(lows: list[dict], highs: list[dict]) -> bool:
    if len(lows) < 2 or lows[-1]["price"] <= 0:
        return False
    first, second = lows[-2], lows[-1]
    if second["index"] - first["index"] < 4:
        return False
    if abs(second["price"] - first["price"]) / second["price"] > 0.0035:
        return False
    return any(first["index"] < high["index"] < second["index"] for high in highs)


def _double_top(highs: list[dict], lows: list[dict]) -> bool:
    if len(highs) < 2 or highs[-1]["price"] <= 0:
        return False
    first, second = highs[-2], highs[-1]
    if second["index"] - first["index"] < 4:
        return False
    if abs(second["price"] - first["price"]) / second["price"] > 0.0035:
        return False
    return any(first["index"] < low["index"] < second["index"] for low in lows)


def _between(swings: list[dict], start: int, end: int) -> list[dict]:
    return [swing for swing in swings if start < swing["index"] < end]


def _just_crossed_up(closed: list[dict], level: float) -> bool:
    if len(closed) < 2 or level <= 0:
        return False
    return _px(closed[-2], "close") <= level and _px(closed[-1], "close") > level


def _just_crossed_down(closed: list[dict], level: float) -> bool:
    if len(closed) < 2 or level <= 0:
        return False
    return _px(closed[-2], "close") >= level and _px(closed[-1], "close") < level


def _confirmed_double_bottom(closed: list[dict], lows: list[dict], highs: list[dict]) -> tuple[str, float]:
    """A double bottom trades only after the close crosses the neckline between the two lows."""
    if not _double_bottom(lows, highs) or len(closed) < 2:
        return "", 0.0
    first, second = lows[-2], lows[-1]
    mids = _between(highs, first["index"], second["index"])
    if not mids or len(closed) - 1 - second["index"] > 8:
        return "", 0.0
    neck = max(float(high["price"]) for high in mids)
    if not _just_crossed_up(closed, neck):
        return "", 0.0
    return "double bottom", min(float(first["price"]), float(second["price"]))


def _confirmed_double_top(closed: list[dict], highs: list[dict], lows: list[dict]) -> tuple[str, float]:
    """A double top trades only after the close crosses the neckline between the two highs."""
    if not _double_top(highs, lows) or len(closed) < 2:
        return "", 0.0
    first, second = highs[-2], highs[-1]
    mids = _between(lows, first["index"], second["index"])
    if not mids or len(closed) - 1 - second["index"] > 8:
        return "", 0.0
    neck = min(float(low["price"]) for low in mids)
    if not _just_crossed_down(closed, neck):
        return "", 0.0
    return "double top", max(float(first["price"]), float(second["price"]))


def _head_shoulders_bottom(closed: list[dict], lows: list[dict], highs: list[dict]) -> tuple[str, float]:
    """Inverse head and shoulders. The long waits for a close above the neckline."""
    if len(lows) < 3 or len(closed) < 2:
        return "", 0.0
    left, head, right = lows[-3], lows[-2], lows[-1]
    if not (head["price"] < left["price"] and head["price"] < right["price"]):
        return "", 0.0
    if right["price"] <= 0 or abs(right["price"] - left["price"]) / right["price"] > 0.006:
        return "", 0.0
    if (left["price"] - head["price"]) / left["price"] < 0.0015:
        return "", 0.0
    if right["index"] - left["index"] < 8 or len(closed) - 1 - right["index"] > 8:
        return "", 0.0
    mids = _between(highs, left["index"], right["index"])
    if len(mids) < 2:
        return "", 0.0
    neck = max(float(high["price"]) for high in mids)
    if not _just_crossed_up(closed, neck):
        return "", 0.0
    return "head and shoulders bottom", float(head["price"])


def _head_shoulders_top(closed: list[dict], highs: list[dict], lows: list[dict]) -> tuple[str, float]:
    """Head and shoulders top. The short waits for a close below the neckline."""
    if len(highs) < 3 or len(closed) < 2:
        return "", 0.0
    left, head, right = highs[-3], highs[-2], highs[-1]
    if not (head["price"] > left["price"] and head["price"] > right["price"]):
        return "", 0.0
    if right["price"] <= 0 or abs(right["price"] - left["price"]) / right["price"] > 0.006:
        return "", 0.0
    if (head["price"] - left["price"]) / left["price"] < 0.0015:
        return "", 0.0
    if right["index"] - left["index"] < 8 or len(closed) - 1 - right["index"] > 8:
        return "", 0.0
    mids = _between(lows, left["index"], right["index"])
    if len(mids) < 2:
        return "", 0.0
    neck = min(float(low["price"]) for low in mids)
    if not _just_crossed_down(closed, neck):
        return "", 0.0
    return "head and shoulders top", float(head["price"])


def _structure_signal(closed: list[dict], highs: list[dict], lows: list[dict], side: str) -> tuple[str, float]:
    if side == "LONG":
        name, extreme = _head_shoulders_bottom(closed, lows, highs)
        if name:
            return name, extreme
        return _confirmed_double_bottom(closed, lows, highs)
    name, extreme = _head_shoulders_top(closed, highs, lows)
    if name:
        return name, extreme
    return _confirmed_double_top(closed, highs, lows)


def _retest_level(closed: list[dict], swings: list[dict], side: str) -> float:
    """Return the broken swing that the latest closed candle is retesting, or 0."""
    if len(closed) < 6 or not swings:
        return 0.0
    last = closed[-1]
    last_i = len(closed) - 1
    for swing in reversed(swings):
        index = int(swing["index"])
        level = float(swing["price"])
        if level <= 0 or index >= last_i - 1:
            continue
        after = closed[index + 1 : last_i]
        if side == "LONG":
            broke_at = next((i for i, bar in enumerate(after) if _px(bar, "close") > level), None)
            if broke_at is None:
                continue
            if any(_px(bar, "close") < level for bar in after[broke_at + 1 :]):
                continue
            if _px(last, "low") <= level * (1 + NEAR) and _px(last, "close") > level:
                return level
        else:
            broke_at = next((i for i, bar in enumerate(after) if _px(bar, "close") < level), None)
            if broke_at is None:
                continue
            if any(_px(bar, "close") > level for bar in after[broke_at + 1 :]):
                continue
            if _px(last, "high") >= level * (1 - NEAR) and _px(last, "close") < level:
                return level
    return 0.0


def _normal_15m_noise(closed: list[dict]) -> float:
    """Half the median high-low range of the last 8 closed 15m candles."""
    recent = closed[-8:]
    ranges = []
    for bar in recent:
        close = _px(bar, "close")
        if close > 0:
            ranges.append((_px(bar, "high") - _px(bar, "low")) / close)
    if len(ranges) < 8:
        return 0.0
    ranges.sort()
    median = (ranges[3] + ranges[4]) / 2
    return median / 2


def _swing_held(closed: list[dict], swing: dict, kind: str) -> bool:
    """A level is respected only after price left the swing and no later close broke it."""
    index = int(swing.get("index") or 0)
    level = float(swing.get("price") or 0)
    after = closed[index + 1 :]
    if level <= 0 or not after:
        return False
    if kind == "low":
        if any(_px(bar, "close") < level * (1 - NEAR) for bar in after):
            return False
        return any(_px(bar, "high") >= level * (1 + MIN_RANGE) for bar in after)
    if any(_px(bar, "close") > level * (1 + NEAR) for bar in after):
        return False
    return any(_px(bar, "low") <= level * (1 - MIN_RANGE) for bar in after)


def _active_levels(
    close: float,
    highs: list[dict],
    lows: list[dict],
    closed: list[dict],
) -> tuple[float, float, str, str]:
    """Nearest clear swing still in front of the last closed 15m close. A noise pivot is not the level.

    A resistance the last closed candle already closed above is not used. The next higher held swing is used when it is clear.
    A support the last closed candle already closed below is not used. The next lower held swing is used when it is clear.
    """
    supports = [
        float(low["price"])
        for low in lows
        if float(low["price"]) < close and _swing_held(closed, low, "low")
    ]
    resistances = [
        float(high["price"])
        for high in highs
        if float(high["price"]) > close and _swing_held(closed, high, "high")
    ]
    support = max(supports) if supports else 0.0
    resistance = min(resistances) if resistances else 0.0
    if support and resistance and support >= resistance:
        if abs(close - support) <= abs(resistance - close):
            resistance = 0.0
        else:
            support = 0.0
    support_note = "swing low held" if support else "not a clear swing"
    resistance_note = "swing high held" if resistance else "not a clear swing"
    return support, resistance, support_note, resistance_note


def _trendline(points: list[dict], last_time: int) -> list[dict]:
    if len(points) < 2 or last_time <= points[-1]["time"]:
        return []
    a, b = points[-2], points[-1]
    span = b["time"] - a["time"]
    if span <= 0:
        return []
    slope = (b["price"] - a["price"]) / span
    end = b["price"] + slope * (last_time - b["time"])
    return [
        {"time": int(a["time"]), "value": round(float(a["price"]), 8)},
        {"time": int(b["time"]), "value": round(float(b["price"]), 8)},
        {"time": int(last_time), "value": round(float(end), 8)},
    ]


def _range_too_close(support: float, resistance: float, price: float) -> bool:
    return bool(support and resistance and price and (resistance - support) / price < MIN_RANGE)


def _chart_side(closed: list[dict], trend: str) -> str:
    """UP or DOWN from the 15m structure, or from the latest closed move when structure is a range."""
    if trend in {"UP", "DOWN"}:
        return trend
    if len(closed) < 8:
        return "RANGE"
    start = _px(closed[-8], "close")
    end = _px(closed[-1], "close")
    if start <= 0:
        return "RANGE"
    change = (end - start) / start
    if change <= -0.004:
        return "DOWN"
    if change >= 0.004:
        return "UP"
    return "RANGE"


def _structure_problem(closed: list[dict], highs: list[dict], lows: list[dict], support: float, resistance: float, price: float) -> str:
    """Empty when the 15m chart has a readable swing structure. Otherwise the reason to stay out."""
    if len(highs) < 2 or len(lows) < 2:
        return "No trade. Chart structure is not clear."
    if not support or not resistance:
        missing = "Support" if not support else "Resistance"
        if not support and not resistance:
            missing = "Support and resistance"
        return f"No trade. Level is unclear. {missing} is not a clear swing that price has respected."
    if _range_too_close(support, resistance, price):
        return "No trade. Support and resistance are too close."
    window = closed[-12:] if len(closed) >= 12 else closed
    if len(window) >= 8:
        span = max(_px(bar, "high") for bar in window) - min(_px(bar, "low") for bar in window)
        net = abs(_px(window[-1], "close") - _px(window[0], "close"))
        overlaps = 0
        for prev, cur in zip(window, window[1:]):
            if _px(cur, "high") <= _px(prev, "high") and _px(cur, "low") >= _px(prev, "low"):
                overlaps += 1
            elif min(_px(cur, "high"), _px(prev, "high")) - max(_px(cur, "low"), _px(prev, "low")) > 0.7 * min(_span(cur), _span(prev)):
                overlaps += 1
        if span > 0 and net / span < 0.22 and overlaps >= 6:
            return "No trade. Chart structure is messy."
    return ""


def _where(live: float, support: float, resistance: float) -> str:
    hold = 0.004
    if support and support * (1 - NEAR) <= live <= support * (1 + hold):
        return "support"
    if resistance and resistance * (1 - hold) <= live <= resistance * (1 + NEAR):
        return "resistance"
    if support and live < support:
        return "below support"
    if resistance and live > resistance:
        return "above resistance"
    return "between levels"


def _hammer(bar: dict) -> bool:
    span = _span(bar)
    body = _body(bar)
    lower = min(_px(bar, "open"), _px(bar, "close")) - _px(bar, "low")
    upper = _px(bar, "high") - max(_px(bar, "open"), _px(bar, "close"))
    return lower >= max(body * 2, span * 0.55) and upper <= max(body, span * 0.25) and _px(bar, "close") >= _px(bar, "low") + span * 0.6


def _star(bar: dict) -> bool:
    span = _span(bar)
    body = _body(bar)
    upper = _px(bar, "high") - max(_px(bar, "open"), _px(bar, "close"))
    lower = min(_px(bar, "open"), _px(bar, "close")) - _px(bar, "low")
    return upper >= max(body * 2, span * 0.55) and lower <= max(body, span * 0.25) and _px(bar, "close") <= _px(bar, "high") - span * 0.6


def _bull_engulf(prev: dict, cur: dict) -> bool:
    return _bear(prev) and _bull(cur) and _px(cur, "open") <= _px(prev, "close") and _px(cur, "close") >= _px(prev, "open") and _body(cur) > _body(prev)


def _bear_engulf(prev: dict, cur: dict) -> bool:
    return _bull(prev) and _bear(cur) and _px(cur, "open") >= _px(prev, "close") and _px(cur, "close") <= _px(prev, "open") and _body(cur) > _body(prev)


def _doji(bar: dict) -> bool:
    return _body(bar) <= _span(bar) * 0.1


def _morning(a: dict, b: dict, c: dict) -> bool:
    mid = (_px(a, "open") + _px(a, "close")) / 2
    return _bear(a) and _body(a) >= _span(a) * 0.45 and _body(b) <= _body(a) * 0.45 and _bull(c) and _px(c, "close") > mid


def _evening(a: dict, b: dict, c: dict) -> bool:
    mid = (_px(a, "open") + _px(a, "close")) / 2
    return _bull(a) and _body(a) >= _span(a) * 0.45 and _body(b) <= _body(a) * 0.45 and _bear(c) and _px(c, "close") < mid


def _morning_doji(a: dict, b: dict, c: dict) -> bool:
    return _doji(b) and _morning(a, b, c)


def _evening_doji(a: dict, b: dict, c: dict) -> bool:
    return _doji(b) and _evening(a, b, c)


def _three_outside_up(a: dict, b: dict, c: dict) -> bool:
    return _bull_engulf(a, b) and _bull(c) and _px(c, "close") > _px(b, "close")


def _three_outside_down(a: dict, b: dict, c: dict) -> bool:
    return _bear_engulf(a, b) and _bear(c) and _px(c, "close") < _px(b, "close")


def _near_high(bar: dict) -> bool:
    return _px(bar, "close") >= _px(bar, "high") - _span(bar) * 0.3 and _body(bar) >= _span(bar) * 0.5


def _near_low(bar: dict) -> bool:
    return _px(bar, "close") <= _px(bar, "low") + _span(bar) * 0.3 and _body(bar) >= _span(bar) * 0.5


def _opens_inside(prev: dict, cur: dict) -> bool:
    low = min(_px(prev, "open"), _px(prev, "close"))
    high = max(_px(prev, "open"), _px(prev, "close"))
    return low <= _px(cur, "open") <= high


def _three_white_soldiers(a: dict, b: dict, c: dict) -> bool:
    if not (_bull(a) and _bull(b) and _bull(c)):
        return False
    if not (_px(b, "close") > _px(a, "close") and _px(c, "close") > _px(b, "close")):
        return False
    return _opens_inside(a, b) and _opens_inside(b, c) and _near_high(a) and _near_high(b) and _near_high(c)


def _three_black_crows(a: dict, b: dict, c: dict) -> bool:
    if not (_bear(a) and _bear(b) and _bear(c)):
        return False
    if not (_px(b, "close") < _px(a, "close") and _px(c, "close") < _px(b, "close")):
        return False
    return _opens_inside(a, b) and _opens_inside(b, c) and _near_low(a) and _near_low(b) and _near_low(c)


def _inside_break_up(mother: dict, inside: dict, brk: dict) -> bool:
    inside_bar = _px(inside, "high") < _px(mother, "high") and _px(inside, "low") > _px(mother, "low")
    return inside_bar and _px(brk, "close") > _px(mother, "high")


def _inside_break_down(mother: dict, inside: dict, brk: dict) -> bool:
    inside_bar = _px(inside, "high") < _px(mother, "high") and _px(inside, "low") > _px(mother, "low")
    return inside_bar and _px(brk, "close") < _px(mother, "low")


def _strong_bull(prev: dict, cur: dict) -> bool:
    span = _span(cur)
    return _bull(cur) and _body(cur) / span >= 0.6 and _px(cur, "close") >= _px(cur, "high") - span * 0.25 and (_bear(prev) or _px(cur, "close") > _px(prev, "high"))


def _strong_bear(prev: dict, cur: dict) -> bool:
    span = _span(cur)
    return _bear(cur) and _body(cur) / span >= 0.6 and _px(cur, "close") <= _px(cur, "low") + span * 0.25 and (_bull(prev) or _px(cur, "close") < _px(prev, "low"))


_BULL_READ = {
    "bullish engulfing",
    "hammer",
    "morning star",
    "morning doji star",
    "three outside up",
    "three white soldiers",
    "inside bar break up",
    "strong bullish candle",
    "double bottom",
    "head and shoulders bottom",
}
_BEAR_READ = {
    "bearish engulfing",
    "shooting star",
    "evening star",
    "evening doji star",
    "three outside down",
    "three black crows",
    "inside bar break down",
    "strong bearish candle",
    "double top",
    "head and shoulders top",
}
_LONG_REVERSAL = {
    "bullish engulfing",
    "hammer",
    "morning star",
    "morning doji star",
    "three outside up",
    "three white soldiers",
}
_SHORT_REVERSAL = {
    "bearish engulfing",
    "shooting star",
    "evening star",
    "evening doji star",
    "three outside down",
    "three black crows",
}
_THREE_BAR = {
    "morning star",
    "evening star",
    "morning doji star",
    "evening doji star",
    "three outside up",
    "three outside down",
    "three white soldiers",
    "three black crows",
}
_STRUCTURE_ENTRY = {
    "double bottom",
    "double top",
    "head and shoulders bottom",
    "head and shoulders top",
}


def _candle_read(closed: list[dict], sweep: str = "") -> tuple[str, str]:
    """Bullish and bearish reads of the latest closed candle. A sweep is not a signal."""
    bull = _pattern(closed, "LONG")
    bear = _pattern(closed, "SHORT")
    if not bull and len(closed) >= 2 and _strong_bull(closed[-2], closed[-1]):
        bull = "strong bullish candle"
    if not bear and len(closed) >= 2 and _strong_bear(closed[-2], closed[-1]):
        bear = "strong bearish candle"
    return bull, bear


def _pattern(closed: list[dict], side: str) -> str:
    if len(closed) < 3:
        return ""
    cur, prev, older = closed[-1], closed[-2], closed[-3]
    if side == "LONG":
        if _three_white_soldiers(older, prev, cur):
            return "three white soldiers"
        if _three_outside_up(older, prev, cur):
            return "three outside up"
        if _morning_doji(older, prev, cur):
            return "morning doji star"
        if _morning(older, prev, cur):
            return "morning star"
        if _bull_engulf(prev, cur):
            return "bullish engulfing"
        if _hammer(cur):
            return "hammer"
        if _inside_break_up(older, prev, cur):
            return "inside bar break up"
        return ""
    if _three_black_crows(older, prev, cur):
        return "three black crows"
    if _three_outside_down(older, prev, cur):
        return "three outside down"
    if _evening_doji(older, prev, cur):
        return "evening doji star"
    if _evening(older, prev, cur):
        return "evening star"
    if _bear_engulf(prev, cur):
        return "bearish engulfing"
    if _star(cur):
        return "shooting star"
    if _inside_break_down(older, prev, cur):
        return "inside bar break down"
    return ""


def _pattern_span(pattern: str) -> int:
    """Three-candle patterns finish on the third candle. Other reversals finish on the signal candle."""
    return 3 if pattern in _THREE_BAR else 1


def _turned_at_high(closed: list[dict], span: int = 1) -> bool:
    """A short reversal is valid only while the pattern itself is the high of the rise."""
    if len(closed) < 8 or span < 1 or span > 3:
        return False
    window = closed[-8:]
    recent = window[-span:]
    before = window[:-span]
    if not before:
        return False
    peak = max(_px(bar, "high") for bar in window)
    recent_peak = max(_px(bar, "high") for bar in recent)
    if recent_peak < peak * (1 - NEAR):
        return False
    floor = min(_px(bar, "low") for bar in before)
    return floor <= recent_peak * (1 - NEAR)


def _turned_at_low(closed: list[dict], span: int = 1) -> bool:
    """A long reversal is valid only while the pattern itself is the low of the drop."""
    if len(closed) < 8 or span < 1 or span > 3:
        return False
    window = closed[-8:]
    recent = window[-span:]
    before = window[:-span]
    if not before:
        return False
    floor = min(_px(bar, "low") for bar in window)
    recent_floor = min(_px(bar, "low") for bar in recent)
    if recent_floor > floor * (1 + NEAR):
        return False
    peak = max(_px(bar, "high") for bar in before)
    return peak >= recent_floor * (1 + NEAR)


def _tagged_support(bar: dict, support: float) -> bool:
    """The wick may reach support. The close must finish back at or above it."""
    return _px(bar, "low") <= support * (1 + NEAR) and _px(bar, "close") >= support


def _tagged_resistance(bar: dict, resistance: float) -> bool:
    """The wick may reach resistance. The close must finish back at or below it."""
    return _px(bar, "high") >= resistance * (1 - NEAR) and _px(bar, "close") <= resistance


def _support_broken(closed: list[dict], support: float, live: float = 0.0) -> bool:
    """Support is broken while the last close is still below it. A later close back above reclaims it."""
    if not closed or support <= 0:
        return False
    if _px(closed[-1], "close") < support:
        return True
    return bool(live and live < support)


def _resistance_broken(closed: list[dict], resistance: float, live: float = 0.0) -> bool:
    """Resistance is broken while the last close is still above it. A later close back below reclaims it."""
    if not closed or resistance <= 0:
        return False
    if _px(closed[-1], "close") > resistance:
        return True
    return bool(live and live > resistance)


def _plan_step(number: int, name: str, state: str, detail: str) -> dict:
    return {"n": number, "name": name, "state": state, "detail": detail}


def _plan_text(steps: list[dict]) -> str:
    return "Plan: " + " · ".join(f"{step['n']} {step['name']} {step['state']}" for step in steps)


def _with_plan(sig: Signal, steps: list[dict]) -> Signal:
    sig.plan_steps = steps
    text = _plan_text(steps)
    if text not in sig.reason:
        sig.reason = f"{sig.reason} · {text}" if sig.reason else text
    return sig


def _level_state(closed: list[dict], level: float, side: str, live: float) -> str:
    """held, reclaimed, or broken. A close back on the correct side reclaims a level that was closed through."""
    if not closed or level <= 0:
        return "unclear"
    last = _px(closed[-1], "close")
    if side == "LONG":
        if last < level or (live and live < level):
            return "broken"
        earlier = any(_px(bar, "close") < level for bar in closed[-7:-1])
        return "reclaimed" if earlier else "held"
    if last > level or (live and live > level):
        return "broken"
    earlier = any(_px(bar, "close") > level for bar in closed[-7:-1])
    return "reclaimed" if earlier else "held"


def _rejected_level(bar: dict, side: str, support: float, resistance: float) -> bool:
    if side == "LONG":
        return bool(support) and _tagged_support(bar, support)
    return bool(resistance) and _tagged_resistance(bar, resistance)


def _confirm_candle(
    closed: list[dict],
    chart_side: str,
    support: float,
    resistance: float,
    broke_low: bool,
    broke_high: bool,
) -> tuple[str, str]:
    """Return the reversal pattern on the latest closed candle, or empty if it is not at the level and the turn."""
    if len(closed) < 8:
        return "", ""
    last = closed[-1]
    long_ok = chart_side == "DOWN" and bool(support) and not broke_low and _tagged_support(last, support) and not _support_broken(closed, support)
    short_ok = chart_side == "UP" and bool(resistance) and not broke_high and _tagged_resistance(last, resistance) and not _resistance_broken(closed, resistance)
    long_pat = _pattern(closed, "LONG") if long_ok else ""
    short_pat = _pattern(closed, "SHORT") if short_ok else ""
    if long_pat in {"inside bar break up", "inside bar break down"}:
        long_pat = ""
    if short_pat in {"inside bar break up", "inside bar break down"}:
        short_pat = ""
    bull_read, bear_read = _candle_read(closed)
    if long_pat and bear_read in _BEAR_READ and bull_read not in _BULL_READ:
        long_pat = ""
    if short_pat and bull_read in _BULL_READ and bear_read not in _BEAR_READ:
        short_pat = ""
    if long_pat in _LONG_REVERSAL and not _turned_at_low(closed, _pattern_span(long_pat)):
        long_pat = ""
    if short_pat in _SHORT_REVERSAL and not _turned_at_high(closed, _pattern_span(short_pat)):
        short_pat = ""
    if long_pat and short_pat:
        if _bull(last) and support and _px(last, "close") >= support:
            short_pat = ""
        elif _bear(last) and resistance and _px(last, "close") <= resistance:
            long_pat = ""
        else:
            return "", ""
    if long_pat:
        return "LONG", long_pat
    if short_pat:
        return "SHORT", short_pat
    return "", ""


def _next_target(side: str, entry: float, stop: float, highs: list[dict], lows: list[dict], day_high: float, day_low: float) -> float | None:
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    if side == "LONG":
        levels = [h["price"] for h in highs if h["price"] > entry]
        if day_high > entry:
            levels.append(day_high)
        levels = sorted(set(round(x, 8) for x in levels))
        for level in levels:
            if (level - entry) >= risk:
                return level
        return None
    levels = [lv["price"] for lv in lows if lv["price"] < entry]
    if 0 < day_low < entry:
        levels.append(day_low)
    levels = sorted(set(round(x, 8) for x in levels), reverse=True)
    for level in levels:
        if (entry - level) >= risk:
            return level
    return None


def _read(bars: list[dict]) -> dict:
    closed = bars[:-1] if bars else []
    highs, lows = _swings(closed)
    close = _px(closed[-1], "close") if closed else 0.0
    trend = _trend(highs, lows, close or None)
    day_high, day_low = _day_levels(bars)
    prev_high, prev_low = _prev_day_levels(bars)
    support, resistance, support_note, resistance_note = _active_levels(close, highs, lows, closed)
    event = _structure_event(closed, highs, lows, trend)
    sweep = _sweep(closed[-1], support, resistance) if closed else ""
    broke_low = bool(lows and close and close < lows[-1]["price"])
    broke_high = bool(highs and close and close > highs[-1]["price"])
    at_support = bool(support and close and _tagged_support(closed[-1], support))
    at_resistance = bool(resistance and close and _tagged_resistance(closed[-1], resistance))
    return {
        "closed": closed,
        "highs": highs,
        "lows": lows,
        "trend": trend,
        "support": support,
        "resistance": resistance,
        "support_note": support_note,
        "resistance_note": resistance_note,
        "day_high": day_high,
        "day_low": day_low,
        "prev_high": prev_high,
        "prev_low": prev_low,
        "event": event,
        "sweep": sweep,
        "broke_low": broke_low,
        "broke_high": broke_high,
        "double_bottom": at_support and _double_bottom(lows, highs),
        "double_top": at_resistance and _double_top(highs, lows),
    }


def analyze(
    symbol: str,
    bars_15m: list[dict],
    current_price: float | None = None,
    bars_1h: list[dict] | None = None,
    bars_filter_15m: list[dict] | None = None,
    bars_5m: list[dict] | None = None,
) -> Signal:
    """Read the closed 15m chart plan. A 5m or 15m closed candle may confirm only after that plan passes."""
    sig = _analyze_chart(symbol, bars_15m, current_price, bars_1h, bars_filter_15m, bars_5m)
    if len(bars_15m) >= MIN_CLOSED + 1:
        view = _read(bars_15m)
        sig.support_note = str(view.get("support_note") or "")
        sig.resistance_note = str(view.get("resistance_note") or "")
    return sig


def _analyze_chart(
    symbol: str,
    bars_15m: list[dict],
    current_price: float | None = None,
    bars_1h: list[dict] | None = None,
    bars_filter_15m: list[dict] | None = None,
    bars_5m: list[dict] | None = None,
) -> Signal:
    """Read the closed 15m chart plan first. A closed 5m or 15m pattern may confirm only after the plan passes."""
    steps: list[dict] = []

    def done(sig: Signal) -> Signal:
        return _with_plan(sig, steps)

    if len(bars_15m) < MIN_CLOSED + 1:
        steps.append(_plan_step(1, "structure", "fail", "not enough closed 15m candles"))
        return done(_wait(symbol, "Not enough candles yet"))

    forming = bars_15m[-1]
    live = float(current_price) if current_price and current_price > 0 else _px(forming, "close")
    view = _read(bars_15m)
    closed = view["closed"]
    trend = view["trend"]
    support = view["support"]
    resistance = view["resistance"]
    if trend == "—" or len(closed) < MIN_CLOSED or (not support and not resistance):
        steps.append(_plan_step(1, "structure", "fail", "swing structure is not ready"))
        return done(_wait(symbol, "No trade. Waiting for swing structure.", live, trend, support, resistance))
    problem = _structure_problem(closed, view["highs"], view["lows"], support, resistance, live)
    if problem:
        step_no = 2 if "Level is unclear" in problem else 1
        steps.append(_plan_step(step_no, "level" if step_no == 2 else "structure", "fail", problem))
        return done(_wait(symbol, problem, live, trend, support, resistance))

    last = closed[-1]
    trend_1h = "—"
    if bars_1h and len(bars_1h) >= 12:
        trend_1h = _read(bars_1h)["trend"]
    chart_side = _chart_side(closed, trend)
    where = _where(_px(last, "close"), support, resistance)

    # Close uses the closed 15m pattern only. Entry still waits for the chart plan.
    structure_pat, structure_extreme = ("", 0.0)
    prior_side = _chart_side(closed[:-1], trend) if len(closed) > 8 else chart_side
    if prior_side == "DOWN":
        structure_pat, structure_extreme = _structure_signal(closed, view["highs"], view["lows"], "LONG")
    elif prior_side == "UP":
        structure_pat, structure_extreme = _structure_signal(closed, view["highs"], view["lows"], "SHORT")
    close_long = structure_pat if prior_side == "DOWN" else ""
    close_short = structure_pat if prior_side == "UP" else ""
    if not close_long and chart_side == "DOWN" and support and not view["broke_low"] and _tagged_support(last, support) and not _support_broken(closed, support):
        close_long = _pattern(closed, "LONG")
    if not close_short and chart_side == "UP" and resistance and not view["broke_high"] and _tagged_resistance(last, resistance) and not _resistance_broken(closed, resistance):
        close_short = _pattern(closed, "SHORT")
    if close_long in {"inside bar break up", "inside bar break down"}:
        close_long = ""
    if close_short in {"inside bar break up", "inside bar break down"}:
        close_short = ""
    bull_read, bear_read = _candle_read(closed)
    if close_long and close_long not in _STRUCTURE_ENTRY and bear_read in _BEAR_READ and bull_read not in _BULL_READ:
        close_long = ""
    if close_short and close_short not in _STRUCTURE_ENTRY and bull_read in _BULL_READ and bear_read not in _BEAR_READ:
        close_short = ""
    if close_long in _LONG_REVERSAL and not _turned_at_low(closed, _pattern_span(close_long)):
        close_long = ""
    if close_short in _SHORT_REVERSAL and not _turned_at_high(closed, _pattern_span(close_short)):
        close_short = ""
    close_side = "LONG" if close_long else "SHORT" if close_short else "WAIT"

    def wait_plan(reason: str) -> Signal:
        waited = _wait(symbol, reason, live, trend, support, resistance)
        waited.trend_1h = trend_1h
        waited.close_side = close_side
        return done(waited)

    # 1. Closed 15m structure and direction.
    if chart_side not in {"UP", "DOWN"}:
        steps.append(_plan_step(1, "structure", "fail", f"15m {trend}, chart {chart_side}"))
        return wait_plan(
            f"No trade. Plan step 1 failed. Confusion zone. 15m {trend}. Price is {where}. Waiting for a clear move into support or resistance."
        )
    steps.append(_plan_step(1, "structure", "pass", f"15m {trend}, chart {chart_side}"))

    side = "LONG" if chart_side == "DOWN" else "SHORT"
    level = support if side == "LONG" else resistance
    level_note = view["support_note"] if side == "LONG" else view["resistance_note"]
    level_name = "support" if side == "LONG" else "resistance"

    # 2. Clear held support or resistance.
    held_note = "swing low held" if side == "LONG" else "swing high held"
    if not level or level_note != held_note:
        steps.append(_plan_step(2, "level", "fail", f"{level_name} is not a clear held swing"))
        return wait_plan(f"No trade. Plan step 2 failed. Level is unclear. {level_name.capitalize()} is not a clear swing that price has respected.")
    steps.append(_plan_step(2, "level", "pass", f"{level_name} {level_note}"))

    # 3. Held, broken, or reclaimed.
    state = _level_state(closed, level, side, live)
    if state == "broken":
        steps.append(_plan_step(3, "level state", "fail", f"{level_name} broken"))
        if side == "LONG":
            return wait_plan("No trade. Plan step 3 failed. Support is broken. A long needs a close back at or above support.")
        return wait_plan("No trade. Plan step 3 failed. Resistance is broken. A short needs a close back at or below resistance.")
    steps.append(_plan_step(3, "level state", "pass", f"{level_name} {state}"))

    # A confirmed neckline break is a chart pattern, not a candle. It still needs the earlier plan steps.
    structure_ready = bool(structure_pat) and (
        (side == "LONG" and prior_side == "DOWN") or (side == "SHORT" and prior_side == "UP")
    )

    # 4. Rejection at the level. The candle name is not read yet.
    closed_5m = bars_5m[:-1] if bars_5m and len(bars_5m) >= 2 else []
    rejected_15 = _rejected_level(last, side, support, resistance)
    rejected_5 = bool(closed_5m) and _rejected_level(closed_5m[-1], side, support, resistance)
    if where == "between levels" and not structure_ready:
        steps.append(_plan_step(4, "rejection", "fail", "price is between levels"))
        return wait_plan(
            f"No trade. Plan step 4 failed. Confusion zone. 15m {trend}. Price is {where}. Waiting for a clear move into support or resistance."
        )
    if not rejected_15 and not rejected_5 and not structure_ready:
        steps.append(_plan_step(4, "rejection", "fail", f"no rejection at {level_name}"))
        seek = "an up signal at support" if side == "LONG" else "a down signal at resistance"
        return wait_plan(f"No trade. Plan step 4 failed. 15m {trend}. Chart is {chart_side}. Price is {where}. No rejection at {level_name}. Looking only for {seek}.")
    steps.append(_plan_step(4, "rejection", "pass", f"{level_name} rejected"))

    # 5. Entry location still near the level and on the correct side.
    hold = 0.004
    wrong_side = (side == "LONG" and live < level) or (side == "SHORT" and live > level)
    away = abs(live - level) / live if live else 1.0
    if not structure_ready and (wrong_side or away > hold):
        steps.append(_plan_step(5, "location", "fail", f"live price is not at {level_name}"))
        return wait_plan(f"No trade. Plan step 5 failed. Price left {level_name}. New entry waits for the next touch.")
    # Pattern confirmation only after the chart plan steps above. One closed candle is enough.
    long_pat = close_long if side == "LONG" else ""
    short_pat = close_short if side == "SHORT" else ""
    confirm_tf = "15m"
    confirm_bar = last
    late_reversal = ""
    if not long_pat and not short_pat and bars_5m and len(bars_5m) >= 10 and where == ("support" if side == "LONG" else "resistance"):
        side_5m, pat_5m = _confirm_candle(closed_5m, chart_side, support, resistance, view["broke_low"], view["broke_high"])
        if side_5m == "LONG" and (_support_broken(closed, support) or _support_broken(closed_5m, support)):
            side_5m, pat_5m = "", ""
        if side_5m == "SHORT" and (_resistance_broken(closed, resistance) or _resistance_broken(closed_5m, resistance)):
            side_5m, pat_5m = "", ""
        if side_5m == side and pat_5m:
            confirm_tf = "5m"
            confirm_bar = closed_5m[-1]
            if side == "LONG":
                long_pat = pat_5m
            else:
                short_pat = pat_5m
    if not long_pat and not short_pat:
        if close_long in _LONG_REVERSAL or close_short in _SHORT_REVERSAL:
            late_reversal = close_long or close_short
        note = f" {late_reversal} is not at the turn of the move." if late_reversal else ""
        steps.append(_plan_step(8, "confirmation", "wait", "no closed pattern yet"))
        seek = "an up signal at support" if side == "LONG" else "a down signal at resistance"
        return wait_plan(f"No trade. Chart plan is ready. Waiting for a closed pattern to confirm.{note} Looking only for {seek}.")

    pattern = long_pat or short_pat
    if pattern in _STRUCTURE_ENTRY and structure_extreme:
        level = _px(last, "close")

    # Confirmation close must still be near the level. A later return does not reopen an old close.
    if pattern not in _STRUCTURE_ENTRY and level:
        confirm_close = _px(confirm_bar, "close")
        confirm_away = abs(confirm_close - level) / level
        if confirm_away > NEAR:
            steps.append(_plan_step(5, "location", "fail", f"confirmation close left {level_name}"))
            return wait_plan(
                f"No trade. Plan step 5 failed. Confirmation close left {level_name} by {confirm_away * 100:.3f}%, outside the 0.25% level band. New entry waits for the next touch."
            )
    steps.append(_plan_step(5, "location", "pass", f"entry is at {level_name}"))

    # 6. Stop beyond the swing and the signal candle, outside normal 15m noise.
    if side == "LONG":
        anchor = structure_extreme if pattern in _STRUCTURE_ENTRY and structure_extreme else min(_px(confirm_bar, "low"), level)
        stop = anchor * (1 - BUFFER)
    else:
        anchor = structure_extreme if pattern in _STRUCTURE_ENTRY and structure_extreme else max(_px(confirm_bar, "high"), level)
        stop = anchor * (1 + BUFFER)
    sl_pct = abs(live - stop) / live if live else 0.0
    noise = _normal_15m_noise(closed)
    if (side == "LONG" and live <= stop) or (side == "SHORT" and live >= stop) or sl_pct <= 0 or sl_pct < MIN_SL or (noise and sl_pct < noise) or sl_pct > MAX_SL:
        detail = "stop is not beyond the swing and outside normal 15m noise"
        if sl_pct > MAX_SL:
            detail = "stop wider than 1.25%"
        elif noise and sl_pct < noise:
            detail = "stop is inside normal 15m noise"
        elif sl_pct < MIN_SL:
            detail = "stop is inside the candle noise"
        steps.append(_plan_step(6, "stop", "fail", detail))
        waited = wait_plan(f"No trade. Plan step 6 failed. {detail.capitalize()}. New entry skipped.")
        waited.stop = stop
        return waited
    steps.append(_plan_step(6, "stop", "pass", "stop beyond the swing and the signal candle"))

    # 7. Enough room to the next structure level.
    take = _next_target(side, live, stop, view["highs"], view["lows"], view["day_high"], view["day_low"])
    if take is None:
        take = _next_target(side, live, stop, view["highs"], view["lows"], view["prev_high"], view["prev_low"])
    if take is None or (side == "LONG" and live >= take) or (side == "SHORT" and live <= take):
        steps.append(_plan_step(7, "target", "fail", "next structure level is closer than 1R"))
        waited = wait_plan("No trade. Plan step 7 failed. Next level is closer than 1R. New entry skipped.")
        waited.stop = stop
        waited.take = float(take or 0)
        return waited
    steps.append(_plan_step(7, "target", "pass", "room to the next structure level"))
    steps.append(_plan_step(8, "confirmation", "pass", f"{confirm_tf} {pattern}"))

    rr = round(abs(take - live) / abs(live - stop), 2)
    stop_label = "swing low" if side == "LONG" else "swing high"
    take_label = "resistance" if side == "LONG" else "support"
    reason = (
        f"{side} · plan passed · bias 1h {trend_1h} · 15m {trend} · {confirm_tf} {pattern} confirmed {level_name} "
        f"· {level_name} {level_note} · SL beyond the {stop_label} · TP {take_label}"
    )
    sig = Signal(
        symbol=symbol,
        side=side,
        reason=reason,
        entry=live,
        stop=stop,
        take=take,
        sl_pct=sl_pct,
        rr=rr,
        trend_15m=trend,
        trend_1h=trend_1h,
        supertrend=0.0,
        ema21=0.0,
        ema50=0.0,
        ema200=0.0,
        atr=0.0,
        support=support,
        resistance=resistance,
        pattern=pattern,
        pattern_tf=confirm_tf,
        pattern_time=int(confirm_bar["time"]),
        close_side=close_side,
        entry_ok=True,
    )
    return done(sig)



def _marker_time(bars: list[dict], pattern_time: int) -> int:
    """Place a 15m pattern on the chart candle that contains that 15m time."""
    chosen = 0
    for bar in bars:
        stamp = int(bar["time"])
        if stamp <= pattern_time:
            chosen = stamp
        else:
            break
    return chosen


def chart_overlays(bars: list[dict], signal: Signal | None = None, pattern_time: int = 0) -> dict:
    if len(bars) < WING * 2 + 3:
        return {"swings": [], "support": 0, "resistance": 0, "support_note": "", "resistance_note": "", "day_high": 0, "day_low": 0, "trend": "—", "pattern": "", "markers": []}
    view = _read(bars)
    swings = [{"time": s["time"], "price": round(s["price"], 8), "kind": s["kind"]} for s in (view["highs"] + view["lows"])]
    swings.sort(key=lambda s: s["time"])
    swings = swings[-8:]
    # The trade read is the closed 15m candle. Do not invent a pattern from another timeframe.
    pattern = signal.pattern if signal and signal.pattern else ""
    if pattern and not pattern_time and view["closed"]:
        pattern_time = int(view["closed"][-1]["time"])
    marker_time = _marker_time(bars, pattern_time) if pattern else 0
    markers = []
    for swing in swings[-12:]:
        markers.append({
            "time": swing["time"],
            "position": "aboveBar" if swing["kind"] == "high" else "belowBar",
            "color": "#f0c14b" if swing["kind"] == "high" else "#6ea8ff",
            "shape": "circle",
            "text": "H" if swing["kind"] == "high" else "L",
        })
    if pattern and marker_time:
        bullish = pattern in _BULL_READ or (pattern == "break and retest" and signal is not None and signal.side == "LONG")
        markers.append({
            "time": marker_time,
            "position": "belowBar" if bullish else "aboveBar",
            "color": "#3dd68c" if bullish else "#ff6b7a",
            "shape": "arrowUp" if bullish else "arrowDown",
            "text": pattern,
        })
    plan = None
    if signal and signal.side in {"LONG", "SHORT"}:
        plan = {"side": signal.side, "entry": signal.entry, "stop": signal.stop, "take": signal.take, "rr": signal.rr}
    return {
        "swings": swings,
        "support": round(signal.support if signal else view["support"], 8),
        "resistance": round(signal.resistance if signal else view["resistance"], 8),
        "support_note": (signal.support_note if signal and signal.support_note else view.get("support_note") or ""),
        "resistance_note": (signal.resistance_note if signal and signal.resistance_note else view.get("resistance_note") or ""),
        "day_high": round(view["day_high"], 8),
        "day_low": round(view["day_low"], 8),
        "prev_high": round(view["prev_high"], 8),
        "prev_low": round(view["prev_low"], 8),
        "trend": view["trend"],
        "trend_1h": signal.trend_1h if signal else "—",
        "event": view["event"],
        "sweep": view["sweep"],
        "double": "double bottom" if view["double_bottom"] else "double top" if view["double_top"] else "",
        "structure": _structure_signal(view["closed"], view["highs"], view["lows"], "LONG")[0]
        or _structure_signal(view["closed"], view["highs"], view["lows"], "SHORT")[0],
        "pattern": pattern,
        "trendline": _trendline(view["lows"] if view["trend"] != "DOWN" else view["highs"], int(bars[-1]["time"])),
        "plan": plan,
        "plan_steps": list(signal.plan_steps or []) if signal else [],
        "markers": markers,
    }
