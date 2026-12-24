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
MIN_CLOSED = 40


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


def _trend(highs: list[dict], lows: list[dict]) -> str:
    if len(highs) < 2 or len(lows) < 2:
        return "—"
    higher_high = highs[-1]["price"] > highs[-2]["price"]
    higher_low = lows[-1]["price"] > lows[-2]["price"]
    lower_high = highs[-1]["price"] < highs[-2]["price"]
    lower_low = lows[-1]["price"] < lows[-2]["price"]
    if higher_high and higher_low:
        return "UP"
    if lower_high and lower_low:
        return "DOWN"
    return "RANGE"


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


def _double_bottom(lows: list[dict]) -> bool:
    if len(lows) < 2 or lows[-1]["price"] <= 0:
        return False
    return abs(lows[-1]["price"] - lows[-2]["price"]) / lows[-1]["price"] <= 0.0035


def _double_top(highs: list[dict]) -> bool:
    if len(highs) < 2 or highs[-1]["price"] <= 0:
        return False
    return abs(highs[-1]["price"] - highs[-2]["price"]) / highs[-1]["price"] <= 0.0035


def _retest(closed: list[dict], side: str, level: float) -> bool:
    if len(closed) < 4 or level <= 0:
        return False
    last = closed[-1]
    prior = closed[-6:-1]
    if side == "LONG":
        broke = any(_px(bar, "close") > level for bar in prior)
        return broke and _px(last, "low") <= level * (1 + NEAR) and _px(last, "close") > level
    broke = any(_px(bar, "close") < level for bar in prior)
    return broke and _px(last, "high") >= level * (1 - NEAR) and _px(last, "close") < level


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


def _is_doji(bar: dict) -> bool:
    return _body(bar) / _span(bar) <= 0.12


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


_REVERSAL_EXIT = {
    "LONG": {"bearish engulfing", "shooting star", "evening star"},
    "SHORT": {"bullish engulfing", "hammer", "morning star"},
}


def opposite_reversal(side: str, bars: list[dict], opened_at: int, step: int = 300) -> str:
    """Close only when the latest closed 5m candle is a clear opposite reversal."""
    if side not in {"LONG", "SHORT"} or opened_at <= 0 or len(bars) < 4:
        return ""
    closed = bars[:-1]
    last = closed[-1]
    if int(last.get("time") or 0) + step <= opened_at:
        return ""
    want = "LONG" if side == "SHORT" else "SHORT"
    name = _pattern(closed, want)
    if name in _REVERSAL_EXIT[side]:
        return name
    return ""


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
        if _is_doji(prev) and _bull(cur) and _px(cur, "close") > _px(prev, "high"):
            return "doji confirmation up"
        if _strong_bull(prev, cur):
            return "strong bullish candle"
        return ""
    if _bear_engulf(prev, cur):
        return "bearish engulfing"
    if _star(cur):
        return "shooting star"
    if _evening(older, prev, cur):
        return "evening star"
    if _inside_break_down(older, prev, cur):
        return "inside bar break down"
    if _is_doji(prev) and _bear(cur) and _px(cur, "close") < _px(prev, "low"):
        return "doji confirmation down"
    if _strong_bear(prev, cur):
        return "strong bearish candle"
    return ""


def _near(price: float, level: float) -> bool:
    if price <= 0 or level <= 0:
        return False
    return abs(price - level) / price <= NEAR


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


FIB_RATIOS = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0)


def fibonacci(highs: list[dict], lows: list[dict]) -> dict:
    """Retracement of the latest swing. An up swing measures down from the high."""
    empty = {"direction": "", "levels": [], "high": 0.0, "low": 0.0}
    if not highs or not lows:
        return empty
    swing_high = highs[-1]
    swing_low = lows[-1]
    high = float(swing_high["price"])
    low = float(swing_low["price"])
    if high <= low:
        return empty
    span = high - low
    up = int(swing_high["index"]) > int(swing_low["index"])
    levels = []
    for ratio in FIB_RATIOS:
        price = high - span * ratio if up else low + span * ratio
        levels.append({"ratio": ratio, "price": round(price, 8)})
    # Extensions sit beyond both ends, so a long target above the high is still a fib line.
    for extra, ratio in ((0.272, 1.272), (0.618, 1.618)):
        levels.append({"ratio": ratio, "price": round(high + span * extra, 8)})
        levels.append({"ratio": ratio, "price": round(low - span * extra, 8)})
    return {"direction": "up" if up else "down", "levels": levels, "high": high, "low": low}


def fib_stop(side: str, entry: float, fib: dict, candle_extreme: float) -> tuple[float, str]:
    """Long stop sits beyond fib 0.786, or beyond the swing low if price is already past it."""
    if not fib.get("levels") or entry <= 0 or not fib.get("high") or not fib.get("low"):
        return 0.0, ""
    deep = _fib_price(fib, 0.786)
    if side == "LONG":
        swing_low = float(fib["low"])
        if swing_low <= 0 or entry <= swing_low or deep <= 0:
            return 0.0, ""
        if entry > deep:
            level, name = deep, "0.786"
        else:
            level, name = swing_low, "swing low"
        stop = min(level, candle_extreme) * (1 - BUFFER)
        return (stop, name) if 0 < stop < entry else (0.0, "")
    swing_high = float(fib["high"])
    if swing_high <= 0 or entry >= swing_high or deep <= 0:
        return 0.0, ""
    if entry < deep:
        level, name = deep, "0.786"
    else:
        level, name = swing_high, "swing high"
    stop = max(level, candle_extreme) * (1 + BUFFER)
    return (stop, name) if stop > entry else (0.0, "")


def fib_take(side: str, entry: float, stop: float, fib: dict) -> tuple[float | None, str]:
    """Long targets the swing high. If price is already there, keep going on fib extensions."""
    risk = abs(entry - stop)
    if not fib.get("levels") or risk <= 0 or not fib.get("high") or not fib.get("low"):
        return None, ""
    span = float(fib["high"]) - float(fib["low"])
    extensions = ((0.272, "1.272"), (0.618, "1.618"), (1.0, "2.0"), (1.618, "2.618"))
    if side == "LONG":
        swing = float(fib["high"])
        if swing > entry and swing - entry >= risk:
            return swing, "swing high"
        for extra, name in extensions:
            extension = swing + span * extra
            if extension > entry and extension - entry >= risk:
                return extension, name
        return None, ""
    swing = float(fib["low"])
    if swing < entry and entry - swing >= risk:
        return swing, "swing low"
    for extra, name in extensions:
        extension = swing - span * extra
        if extension > 0 and extension < entry and entry - extension >= risk:
            return extension, name
    return None, ""


def _fib_price(fib: dict, ratio: float) -> float:
    for level in fib.get("levels") or []:
        if level["ratio"] == ratio:
            return float(level["price"])
    return 0.0


def _read(bars: list[dict]) -> dict:
    closed = bars[:-1] if bars else []
    highs, lows = _swings(closed)
    trend = _trend(highs, lows)
    support = float(lows[-1]["price"]) if lows else 0.0
    resistance = float(highs[-1]["price"]) if highs else 0.0
    day_high, day_low = _day_levels(bars)
    prev_high, prev_low = _prev_day_levels(bars)
    event = _structure_event(closed, highs, lows, trend)
    sweep = _sweep(closed[-1], support, resistance) if closed else ""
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
        "double_bottom": _double_bottom(lows),
        "double_top": _double_top(highs),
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
    if trend == "—" or not support or not resistance or len(closed) < MIN_CLOSED:
        return _wait(symbol, "Waiting for swing structure", live, trend, support, resistance)

    last = closed[-1]
    trend_1h = "—"
    if bars_1h and len(bars_1h) >= 12:
        trend_1h = _read(bars_1h)["trend"]
    trend_filter_15m = "—"
    if bars_filter_15m and len(bars_filter_15m) >= 12:
        trend_filter_15m = _read(bars_filter_15m)["trend"]
    # The latest closed 5m candle decides LONG or SHORT. Live price only decides whether a new entry can open.
    long_ok = trend in {"UP", "RANGE"} and _tagged_support(last, support)
    short_ok = trend in {"DOWN", "RANGE"} and _tagged_resistance(last, resistance)
    long_pat = _pattern(closed, "LONG") if long_ok else ""
    short_pat = _pattern(closed, "SHORT") if short_ok else ""
    if not long_pat and trend in {"UP", "RANGE"} and view["sweep"] == "bullish liquidity sweep":
        long_pat = view["sweep"]
    if not short_pat and trend in {"DOWN", "RANGE"} and view["sweep"] == "bearish liquidity sweep":
        short_pat = view["sweep"]
    if not long_pat and trend in {"UP", "RANGE"} and view["double_bottom"] and _tagged_support(last, support) and _bull(last):
        long_pat = "double bottom"
    if not short_pat and trend in {"DOWN", "RANGE"} and view["double_top"] and _tagged_resistance(last, resistance) and _bear(last):
        short_pat = "double top"
    broken_high = view["highs"][-2]["price"] if len(view["highs"]) > 1 else resistance
    broken_low = view["lows"][-2]["price"] if len(view["lows"]) > 1 else support
    if not long_pat and trend in {"UP", "RANGE"} and _retest(closed, "LONG", broken_high):
        long_pat = "break and retest"
    if not short_pat and trend in {"DOWN", "RANGE"} and _retest(closed, "SHORT", broken_low):
        short_pat = "break and retest"
    fib = fibonacci(view["highs"], view["lows"])
    fib_hold = 0.0
    if not long_pat and fib.get("direction") == "up" and trend in {"UP", "RANGE"}:
        for ratio in (0.618, 0.5, 0.382):
            level = _fib_price(fib, ratio)
            if _tagged_support(last, level) and _pattern(closed, "LONG"):
                long_pat = f"fib {ratio} hold"
                fib_hold = level
                break
    if not short_pat and fib.get("direction") == "down" and trend in {"DOWN", "RANGE"}:
        for ratio in (0.618, 0.5, 0.382):
            level = _fib_price(fib, ratio)
            if _tagged_resistance(last, level) and _pattern(closed, "SHORT"):
                short_pat = f"fib {ratio} hold"
                fib_hold = level
                break

    if long_pat and short_pat:
        waited = _wait(symbol, "Both sides tagged a level. Waiting for one clear side.", live, trend, support, resistance)
        waited.trend_1h = trend_1h
        return waited
    if not long_pat and not short_pat:
        where = _where(live, support, resistance)
        extra = view["event"] or view["sweep"] or ("double bottom" if view["double_bottom"] else "double top" if view["double_top"] else "")
        note = f" {extra}." if extra else ""
        waited = _wait(
            symbol,
            f"{trend} structure. 1h {trend_1h}. Price is {where}.{note} Waiting for confirmation at the level.",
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
        waited = _wait(symbol, "5m long setup, but 15m structure is down.", live, trend, support, resistance, pattern)
        waited.trend_15m = trend_filter_15m
        waited.trend_1h = trend_1h
        return waited
    if side == "SHORT" and trend_filter_15m == "UP":
        waited = _wait(symbol, "5m short setup, but 15m structure is up.", live, trend, support, resistance, pattern)
        waited.trend_15m = trend_filter_15m
        waited.trend_1h = trend_1h
        return waited
    if side == "LONG" and trend_1h == "DOWN":
        waited = _wait(symbol, "5m long setup, but 1h structure is down.", live, trend, support, resistance, pattern)
        waited.trend_15m = trend_filter_15m if trend_filter_15m != "—" else trend
        waited.trend_1h = trend_1h
        return waited
    if side == "SHORT" and trend_1h == "UP":
        waited = _wait(symbol, "5m short setup, but 1h structure is up.", live, trend, support, resistance, pattern)
        waited.trend_15m = trend_filter_15m if trend_filter_15m != "—" else trend
        waited.trend_1h = trend_1h
        return waited
    if side == "LONG":
        stop, fib_name = fib_stop("LONG", live, fib, _px(last, "low"))
        if not stop:
            stop = min(_px(last, "low"), support) * (1 - BUFFER)
            fib_name = "swing"
        if live <= stop:
            held = _wait(symbol, "Price is already through the long stop.", live, trend, support, resistance, pattern)
            held.side = "LONG"
            held.trend_1h = trend_1h
            held.stop = stop
            return held
    else:
        stop, fib_name = fib_stop("SHORT", live, fib, _px(last, "high"))
        if not stop:
            stop = max(_px(last, "high"), resistance) * (1 + BUFFER)
            fib_name = "swing"
        if live >= stop:
            held = _wait(symbol, "Price is already through the short stop.", live, trend, support, resistance, pattern)
            held.side = "SHORT"
            held.trend_1h = trend_1h
            held.stop = stop
            return held

    take, take_name = fib_take(side, live, stop, fib)
    if take is None:
        take = _next_target(side, live, stop, view["highs"], view["lows"], view["day_high"], view["day_low"])
        take_name = "next level"
    if take is None:
        take = _next_target(side, live, stop, view["highs"], view["lows"], view["prev_high"], view["prev_low"])

    # Stay with the level that created the setup. A move away from it is not an entry.
    hold = 0.004
    level = support if side == "LONG" else resistance
    if pattern == "break and retest":
        level = broken_high if side == "LONG" else broken_low
    elif str(pattern).startswith("fib ") and fib_hold:
        level = fib_hold
    if abs(live - level) / live > hold:
        left = "support" if side == "LONG" else "resistance"
        if pattern == "break and retest":
            left = "the retest level"
        elif str(pattern).startswith("fib "):
            left = "the fib level"
        held = _wait(symbol, f"{side} stays. Price left {left}. New entry waits for the next touch.", live, trend, support, resistance, pattern)
        held.side = side
        held.trend_1h = trend_1h
        held.stop = stop
        held.take = float(take or 0)
        return held

    sl_pct = abs(live - stop) / live if live else 0.0
    if sl_pct <= 0 or sl_pct > MAX_SL:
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
    level_name = "support" if side == "LONG" else "resistance"
    stop_label = f"fib {fib_name}" if fib_name else "swing"
    take_label = take_name if take_name == "next level" else f"fib {take_name}"
    reason = f"{side} · 5m {trend} · 15m {trend_filter_15m} · 1h {trend_1h} · {pattern} at {level_name} · SL beyond {stop_label} · TP {take_label}"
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


def chart_overlays(bars: list[dict], signal: Signal | None = None) -> dict:
    if len(bars) < WING * 2 + 3:
        return {"swings": [], "support": 0, "resistance": 0, "day_high": 0, "day_low": 0, "trend": "—", "pattern": "", "markers": []}
    view = _read(bars)
    swings = [{"time": s["time"], "price": round(s["price"], 8), "kind": s["kind"]} for s in (view["highs"] + view["lows"])]
    swings.sort(key=lambda s: s["time"])
    swings = swings[-8:]
    pattern = ""
    pattern_time = 0
    if view["closed"]:
        long_pat = _pattern(view["closed"], "LONG")
        short_pat = _pattern(view["closed"], "SHORT")
        if long_pat and not short_pat:
            pattern = long_pat
        elif short_pat and not long_pat:
            pattern = short_pat
        pattern_time = int(view["closed"][-1]["time"])
    markers = []
    for swing in swings[-12:]:
        markers.append({
            "time": swing["time"],
            "position": "aboveBar" if swing["kind"] == "high" else "belowBar",
            "color": "#f0c14b" if swing["kind"] == "high" else "#6ea8ff",
            "shape": "circle",
            "text": "H" if swing["kind"] == "high" else "L",
        })
    if pattern and pattern_time:
        markers.append({
            "time": pattern_time,
            "position": "belowBar" if "bull" in pattern or pattern in {"hammer", "morning star", "inside bar break up", "doji confirmation up", "strong bullish candle"} else "aboveBar",
            "color": "#3dd68c" if pattern in {"bullish engulfing", "hammer", "morning star", "inside bar break up", "doji confirmation up", "strong bullish candle"} else "#ff6b7a",
            "shape": "arrowUp" if pattern in {"bullish engulfing", "hammer", "morning star", "inside bar break up", "doji confirmation up", "strong bullish candle"} else "arrowDown",
            "text": pattern,
        })
    plan = None
    if signal and signal.side in {"LONG", "SHORT"}:
        plan = {"side": signal.side, "entry": signal.entry, "stop": signal.stop, "take": signal.take, "rr": signal.rr}
    return {
        "swings": swings,
        "support": round(view["support"], 8),
        "resistance": round(view["resistance"], 8),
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
        "fib": fibonacci(view["highs"], view["lows"]),
        "plan": plan,
        "markers": markers,
    }
