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


def _read(bars: list[dict]) -> dict:
    closed = bars[:-1] if bars else []
    highs, lows = _swings(closed)
    trend = _trend(highs, lows)
    support = float(lows[-1]["price"]) if lows else 0.0
    resistance = float(highs[-1]["price"]) if highs else 0.0
    day_high, day_low = _day_levels(bars)
    return {
        "closed": closed,
        "highs": highs,
        "lows": lows,
        "trend": trend,
        "support": support,
        "resistance": resistance,
        "day_high": day_high,
        "day_low": day_low,
    }


def analyze(
    symbol: str,
    bars_15m: list[dict],
    current_price: float | None = None,
    bars_1h: list[dict] | None = None,
) -> Signal:
    """Read swing structure and a candle pattern at the level. Enter after the candle closes."""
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
    long_ok = trend in {"UP", "RANGE"} and _tagged_support(last, support) and live >= support * (1 - NEAR)
    short_ok = trend in {"DOWN", "RANGE"} and _tagged_resistance(last, resistance) and live <= resistance * (1 + NEAR)
    long_pat = _pattern(closed, "LONG") if long_ok else ""
    short_pat = _pattern(closed, "SHORT") if short_ok else ""

    if long_pat and short_pat:
        return _wait(symbol, "Both sides tagged a level. Waiting for one clear side.", live, trend, support, resistance)
    if not long_pat and not short_pat:
        where = "support" if _near(live, support) or live <= support * (1 + NEAR) else "resistance" if _near(live, resistance) or live >= resistance * (1 - NEAR) else "between levels"
        return _wait(
            symbol,
            f"{trend} structure. Price is {where}. Waiting for a candle pattern at the level.",
            live,
            trend,
            support,
            resistance,
        )

    side = "LONG" if long_pat else "SHORT"
    pattern = long_pat or short_pat
    if side == "LONG":
        stop = min(_px(last, "low"), support) * (1 - BUFFER)
        if live <= stop:
            return _wait(symbol, "Price is already through the long stop.", live, trend, support, resistance, pattern)
    else:
        stop = max(_px(last, "high"), resistance) * (1 + BUFFER)
        if live >= stop:
            return _wait(symbol, "Price is already through the short stop.", live, trend, support, resistance, pattern)

    # Stay with the level. A candle that already left support or resistance is not an entry.
    hold = 0.004
    if side == "LONG" and abs(live - support) / live > hold:
        return _wait(symbol, "Price left support. Waiting for the next touch.", live, trend, support, resistance, pattern)
    if side == "SHORT" and abs(live - resistance) / live > hold:
        return _wait(symbol, "Price left resistance. Waiting for the next touch.", live, trend, support, resistance, pattern)

    sl_pct = abs(live - stop) / live if live else 0.0
    if sl_pct <= 0 or sl_pct > MAX_SL:
        return _wait(symbol, "Stop wider than 1.25%. Skip.", live, trend, support, resistance, pattern)

    take = _next_target(side, live, stop, view["highs"], view["lows"], view["day_high"], view["day_low"])
    if take is None:
        return _wait(symbol, "Next level is closer than 1R. Skip.", live, trend, support, resistance, pattern)
    if side == "LONG" and live >= take:
        return _wait(symbol, "Price already reached the long target.", live, trend, support, resistance, pattern)
    if side == "SHORT" and live <= take:
        return _wait(symbol, "Price already reached the short target.", live, trend, support, resistance, pattern)

    rr = round(abs(take - live) / abs(live - stop), 2)
    level_name = "support" if side == "LONG" else "resistance"
    reason = f"{side} · {trend} · {pattern} at {level_name} · SL beyond the swing · TP next level"
    return Signal(
        symbol=symbol,
        side=side,
        reason=reason,
        entry=live,
        stop=stop,
        take=take,
        sl_pct=sl_pct,
        rr=rr,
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
        "trend": view["trend"],
        "pattern": pattern,
        "plan": plan,
        "markers": markers,
    }
