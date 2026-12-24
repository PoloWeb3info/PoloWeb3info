"""Chart analysis only. No indicators.

Closed candles set the swing structure, support, resistance, and candle pattern.
The forming candle is watched live and does not create a signal by itself.
"""

from __future__ import annotations

from dataclasses import dataclass

RR = 1.0
WING = 2
NEAR = 0.0025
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
    pattern: str = ""
    entry_ok: bool = True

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
            "pattern": self.pattern,
            "entry_ok": self.entry_ok,
        }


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


def _active_levels(
    close: float,
    highs: list[dict],
    lows: list[dict],
    day_high: float,
    day_low: float,
    prev_high: float,
    prev_low: float,
) -> tuple[float, float]:
    """Nearest swing still in front of price. A broken swing is no longer the level."""
    supports = [float(low["price"]) for low in lows if float(low["price"]) <= close * (1 + NEAR)]
    resistances = [float(high["price"]) for high in highs if float(high["price"]) >= close * (1 - NEAR)]
    support = max(supports) if supports else 0.0
    resistance = min(resistances) if resistances else 0.0
    if not support:
        support = next((level for level in (day_low, prev_low) if 0 < level <= close * (1 + NEAR)), 0.0)
    if not resistance:
        resistance = next((level for level in (day_high, prev_high) if level >= close * (1 - NEAR)), 0.0)
    if support and resistance and support >= resistance:
        if abs(close - support) <= abs(resistance - close):
            resistance = 0.0
        else:
            support = 0.0
    return support, resistance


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


def _morning(a: dict, b: dict, c: dict) -> bool:
    mid = (_px(a, "open") + _px(a, "close")) / 2
    return _bear(a) and _body(a) >= _span(a) * 0.45 and _body(b) <= _body(a) * 0.45 and _bull(c) and _px(c, "close") > mid


def _evening(a: dict, b: dict, c: dict) -> bool:
    mid = (_px(a, "open") + _px(a, "close")) / 2
    return _bull(a) and _body(a) >= _span(a) * 0.45 and _body(b) <= _body(a) * 0.45 and _bear(c) and _px(c, "close") < mid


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
    "inside bar break up",
    "strong bullish candle",
    "bullish liquidity sweep",
    "double bottom",
}
_BEAR_READ = {
    "bearish engulfing",
    "shooting star",
    "evening star",
    "inside bar break down",
    "strong bearish candle",
    "bearish liquidity sweep",
    "double top",
}
_LONG_REVERSAL = {
    "bullish engulfing",
    "hammer",
    "morning star",
    "bullish liquidity sweep",
    "double bottom",
}
_SHORT_REVERSAL = {
    "bearish engulfing",
    "shooting star",
    "evening star",
    "bearish liquidity sweep",
    "double top",
}


def _candle_read(closed: list[dict], sweep: str) -> tuple[str, str]:
    """Bullish and bearish reads of the latest closed candle, including a sweep."""
    bull = _pattern(closed, "LONG")
    bear = _pattern(closed, "SHORT")
    if not bull and len(closed) >= 2 and _strong_bull(closed[-2], closed[-1]):
        bull = "strong bullish candle"
    if not bear and len(closed) >= 2 and _strong_bear(closed[-2], closed[-1]):
        bear = "strong bearish candle"
    if not bull and sweep == "bullish liquidity sweep":
        bull = sweep
    if not bear and sweep == "bearish liquidity sweep":
        bear = sweep
    return bull, bear


def _pattern(closed: list[dict], side: str) -> str:
    if len(closed) < 3:
        return ""
    cur, prev, older = closed[-1], closed[-2], closed[-3]
    if side == "LONG":
        if _bull_engulf(prev, cur):
            return "bullish engulfing"
        if _hammer(cur):
            return "hammer"
        if _morning(older, prev, cur):
            return "morning star"
        if _inside_break_up(older, prev, cur):
            return "inside bar break up"
        return ""
    if _bear_engulf(prev, cur):
        return "bearish engulfing"
    if _star(cur):
        return "shooting star"
    if _evening(older, prev, cur):
        return "evening star"
    if _inside_break_down(older, prev, cur):
        return "inside bar break down"
    return ""


def _pattern_span(pattern: str) -> int:
    """Morning and evening stars finish on the third candle. Other reversals finish on the signal candle."""
    return 3 if pattern in {"morning star", "evening star"} else 1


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
    return _px(bar, "low") <= support * (1 + NEAR) and _px(bar, "close") >= support * (1 - NEAR)


def _tagged_resistance(bar: dict, resistance: float) -> bool:
    return _px(bar, "high") >= resistance * (1 - NEAR) and _px(bar, "close") <= resistance * (1 + NEAR)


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
    support, resistance = _active_levels(close, highs, lows, day_high, day_low, prev_high, prev_low)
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
) -> Signal:
    """Read the latest closed 5m candle. 15m and 1h only block a side that fights them."""
    if len(bars_15m) < MIN_CLOSED + 1:
        return _wait(symbol, "Not enough candles yet")

    forming = bars_15m[-1]
    live = float(current_price) if current_price and current_price > 0 else _px(forming, "close")
    view = _read(bars_15m)
    closed = view["closed"]
    trend = view["trend"]
    support = view["support"]
    resistance = view["resistance"]
    if trend == "—" or len(closed) < MIN_CLOSED or (not support and not resistance):
        return _wait(symbol, "No trade. Waiting for swing structure.", live, trend, support, resistance)
    if _range_too_close(support, resistance, live):
        return _wait(symbol, "No trade. Support and resistance are too close.", live, trend, support, resistance)

    last = closed[-1]
    trend_1h = "—"
    if bars_1h and len(bars_1h) >= 12:
        trend_1h = _read(bars_1h)["trend"]
    trend_filter_15m = "—"
    if bars_filter_15m and len(bars_filter_15m) >= 12:
        trend_filter_15m = _read(bars_filter_15m)["trend"]
    # The latest closed 5m candle decides LONG or SHORT. Live price only decides whether a new entry can open.
    long_ok = bool(support) and trend in {"UP", "RANGE"} and not view["broke_low"] and _tagged_support(last, support)
    short_ok = bool(resistance) and trend in {"DOWN", "RANGE"} and not view["broke_high"] and _tagged_resistance(last, resistance)
    long_pat = _pattern(closed, "LONG") if long_ok else ""
    short_pat = _pattern(closed, "SHORT") if short_ok else ""
    if not long_pat and long_ok and view["sweep"] == "bullish liquidity sweep":
        long_pat = view["sweep"]
    if not short_pat and short_ok and view["sweep"] == "bearish liquidity sweep":
        short_pat = view["sweep"]
    if not long_pat and long_ok and view["double_bottom"] and _bull(last):
        long_pat = "double bottom"
    if not short_pat and short_ok and view["double_top"] and _bear(last):
        short_pat = "double top"
    broken_high = _retest_level(closed, view["highs"], "LONG")
    broken_low = _retest_level(closed, view["lows"], "SHORT")
    # A retest is a trend continuation. In a range, only a rejection at the edge is a trade.
    if not long_pat and trend == "UP" and not view["broke_low"] and broken_high:
        long_pat = "break and retest"
    if not short_pat and trend == "DOWN" and not view["broke_high"] and broken_low:
        short_pat = "break and retest"

    # The closed candle decides the side. A bullish read cannot open a short, and a bearish read cannot open a long.
    bull_read, bear_read = _candle_read(closed, view["sweep"])
    if long_pat and bear_read in _BEAR_READ and bull_read not in _BULL_READ:
        long_pat = ""
    if short_pat and bull_read in _BULL_READ and bear_read not in _BEAR_READ:
        short_pat = ""
    if long_pat == "break and retest" and _bear(last) and bull_read not in _BULL_READ:
        long_pat = ""
    if short_pat == "break and retest" and _bull(last) and bear_read not in _BEAR_READ:
        short_pat = ""
    # Reversal candles only trade at the turn. A shooting star after the drop is not a new short.
    late_reversal = ""
    if long_pat in _LONG_REVERSAL and not _turned_at_low(closed, _pattern_span(long_pat)):
        late_reversal = long_pat
        long_pat = ""
    if short_pat in _SHORT_REVERSAL and not _turned_at_high(closed, _pattern_span(short_pat)):
        late_reversal = short_pat
        short_pat = ""

    if long_pat and short_pat:
        # One candle can wick both levels. The close decides which rejection held.
        if _bull(last) and _px(last, "close") >= support:
            short_pat = ""
        elif _bear(last) and _px(last, "close") <= resistance:
            long_pat = ""
        else:
            waited = _wait(symbol, "Both sides tagged a level. Waiting for one clear side.", live, trend, support, resistance)
            waited.trend_1h = trend_1h
            return waited
    if not long_pat and not short_pat:
        where = _where(_px(last, "close"), support, resistance)
        extra = view["event"] or view["sweep"]
        if not extra and view["double_bottom"] and where == "support":
            extra = "double bottom"
        elif not extra and view["double_top"] and where == "resistance":
            extra = "double top"
        if late_reversal:
            note = f" {late_reversal} is not at the turn of the move."
        else:
            note = f" {extra}." if extra else ""
        waited = _wait(
            symbol,
            f"No trade. 5m {trend}. 1h {trend_1h}. Price is {where}.{note} Waiting for a rejection at the level.",
            live,
            trend,
            support,
            resistance,
        )
        waited.trend_1h = trend_1h
        return waited

    side = "LONG" if long_pat else "SHORT"
    pattern = long_pat or short_pat
    if side == "LONG" and trend_filter_15m == "DOWN":
        waited = _wait(symbol, "No trade. 5m long setup, but 15m structure is down.", live, trend, support, resistance, pattern)
        waited.trend_15m = trend_filter_15m
        waited.trend_1h = trend_1h
        return waited
    if side == "SHORT" and trend_filter_15m == "UP":
        waited = _wait(symbol, "No trade. 5m short setup, but 15m structure is up.", live, trend, support, resistance, pattern)
        waited.trend_15m = trend_filter_15m
        waited.trend_1h = trend_1h
        return waited
    if side == "LONG" and trend_1h == "DOWN":
        waited = _wait(symbol, "No trade. 5m long setup, but 1h structure is down.", live, trend, support, resistance, pattern)
        waited.trend_15m = trend_filter_15m if trend_filter_15m != "—" else trend
        waited.trend_1h = trend_1h
        return waited
    if side == "SHORT" and trend_1h == "UP":
        waited = _wait(symbol, "No trade. 5m short setup, but 1h structure is up.", live, trend, support, resistance, pattern)
        waited.trend_15m = trend_filter_15m if trend_filter_15m != "—" else trend
        waited.trend_1h = trend_1h
        return waited
    level = support if side == "LONG" else resistance
    if pattern == "break and retest":
        level = broken_high if side == "LONG" else broken_low
    if side == "LONG":
        anchor = min(_px(last, "low"), level) if level else _px(last, "low")
        stop = anchor * (1 - BUFFER)
        if live <= stop:
            held = _wait(symbol, "Price is already through the long stop.", live, trend, support, resistance, pattern)
            held.side = "LONG"
            held.trend_1h = trend_1h
            held.stop = stop
            held.take = float(_next_target("LONG", _px(last, "close"), stop, view["highs"], view["lows"], view["day_high"], view["day_low"]) or 0)
            return held
    else:
        anchor = max(_px(last, "high"), level) if level else _px(last, "high")
        stop = anchor * (1 + BUFFER)
        if live >= stop:
            held = _wait(symbol, "Price is already through the short stop.", live, trend, support, resistance, pattern)
            held.side = "SHORT"
            held.trend_1h = trend_1h
            held.stop = stop
            held.take = float(_next_target("SHORT", _px(last, "close"), stop, view["highs"], view["lows"], view["day_high"], view["day_low"]) or 0)
            return held

    take = _next_target(side, live, stop, view["highs"], view["lows"], view["day_high"], view["day_low"])
    if take is None:
        take = _next_target(side, live, stop, view["highs"], view["lows"], view["prev_high"], view["prev_low"])

    # Stay with the level that created the setup. A move away from it is not an entry.
    hold = 0.004
    if abs(live - level) / live > hold:
        left = "support" if side == "LONG" else "resistance"
        if pattern == "break and retest":
            left = "the retest level"
        held = _wait(symbol, f"{side} stays. Price left {left}. New entry waits for the next touch.", live, trend, support, resistance, pattern)
        held.side = side
        held.trend_1h = trend_1h
        held.stop = stop
        held.take = float(take or 0)
        return held

    sl_pct = abs(live - stop) / live if live else 0.0
    if sl_pct <= 0 or sl_pct < MIN_SL:
        held = _wait(symbol, f"{side} stays. Stop is inside the candle noise. New entry skipped.", live, trend, support, resistance, pattern)
        held.side = side
        held.trend_1h = trend_1h
        held.stop = stop
        held.take = float(take or 0)
        return held
    if sl_pct > MAX_SL:
        held = _wait(symbol, f"{side} stays. Stop wider than 1.25%. New entry skipped.", live, trend, support, resistance, pattern)
        held.side = side
        held.trend_1h = trend_1h
        held.stop = stop
        held.take = float(take or 0)
        return held

    if take is None:
        held = _wait(symbol, f"{side} stays. Next level is closer than 1R. New entry skipped.", live, trend, support, resistance, pattern)
        held.side = side
        held.trend_1h = trend_1h
        held.stop = stop
        return held
    if side == "LONG" and live >= take:
        held = _wait(symbol, "LONG stays. Price already reached the long target.", live, trend, support, resistance, pattern)
        held.side = "LONG"
        held.trend_1h = trend_1h
        held.stop = stop
        held.take = take
        return held
    if side == "SHORT" and live <= take:
        held = _wait(symbol, "SHORT stays. Price already reached the short target.", live, trend, support, resistance, pattern)
        held.side = "SHORT"
        held.trend_1h = trend_1h
        held.stop = stop
        held.take = take
        return held

    rr = round(abs(take - live) / abs(live - stop), 2)
    if pattern == "break and retest":
        level_name = "the broken high" if side == "LONG" else "the broken low"
    else:
        level_name = "support" if side == "LONG" else "resistance"
    stop_label = "swing low" if side == "LONG" else "swing high"
    take_label = "resistance" if side == "LONG" else "support"
    reason = f"{side} · bias 1h {trend_1h} · 15m {trend_filter_15m} · 5m {trend} · {pattern} rejected {level_name} · SL beyond the {stop_label} · TP {take_label}"
    return Signal(
        symbol=symbol,
        side=side,
        reason=reason,
        entry=live,
        stop=stop,
        take=take,
        sl_pct=sl_pct,
        rr=rr,
        trend_15m=trend_filter_15m if trend_filter_15m != "—" else trend,
        trend_1h=trend_1h,
        supertrend=0.0,
        ema21=0.0,
        ema50=0.0,
        ema200=0.0,
        atr=0.0,
        support=support,
        resistance=resistance,
        pattern=pattern,
        entry_ok=True,
    )


def _marker_time(bars: list[dict], pattern_time: int) -> int:
    """Place a 5m pattern on the chart candle that contains that 5m time."""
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
        return {"swings": [], "support": 0, "resistance": 0, "day_high": 0, "day_low": 0, "trend": "—", "pattern": "", "markers": []}
    view = _read(bars)
    swings = [{"time": s["time"], "price": round(s["price"], 8), "kind": s["kind"]} for s in (view["highs"] + view["lows"])]
    swings.sort(key=lambda s: s["time"])
    swings = swings[-8:]
    # The trade read is the closed 5m candle. Do not invent a pattern from a 15m or 1h candle.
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
        "support": round(signal.support if signal and signal.support else view["support"], 8),
        "resistance": round(signal.resistance if signal and signal.resistance else view["resistance"], 8),
        "day_high": round(view["day_high"], 8),
        "day_low": round(view["day_low"], 8),
        "prev_high": round(view["prev_high"], 8),
        "prev_low": round(view["prev_low"], 8),
        "trend": view["trend"],
        "trend_1h": signal.trend_1h if signal else "—",
        "event": view["event"],
        "sweep": view["sweep"],
        "double": "double bottom" if view["double_bottom"] else "double top" if view["double_top"] else "",
        "pattern": pattern,
        "trendline": _trendline(view["lows"] if view["trend"] != "DOWN" else view["highs"], int(bars[-1]["time"])),
        "plan": plan,
        "markers": markers,
    }
