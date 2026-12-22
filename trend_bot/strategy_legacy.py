"""Backup of the previous live analysis. The running bot does not import this file.

Popular Supertrend + EMA pullback. Trade only with trend, target 2R.
"""

from __future__ import annotations

from dataclasses import dataclass

from trend_bot.indicators import atr, ema, supertrend

RR = 2.0
MIN_SL_PCT = 0.0035
MAX_SL_PCT = 0.0125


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
    size_scale: float = 1.0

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
        }


def _ohlc(bars: list[dict]) -> tuple[list[float], list[float], list[float], list[float]]:
    o = [float(b["open"]) for b in bars]
    h = [float(b["high"]) for b in bars]
    l = [float(b["low"]) for b in bars]
    c = [float(b["close"]) for b in bars]
    return o, h, l, c


def _wait(symbol: str, reason: str, price: float = 0.0) -> Signal:
    return Signal(
        symbol=symbol,
        side="WAIT",
        reason=reason,
        entry=price,
        stop=0.0,
        take=0.0,
        sl_pct=0.0,
        rr=RR,
        trend_15m="—",
        trend_1h="—",
        supertrend=0.0,
        ema21=0.0,
        ema50=0.0,
        ema200=0.0,
        atr=0.0,
    )


def _clamp_stop(entry: float, raw_stop: float, side: str) -> tuple[float, float] | None:
    dist = abs(entry - raw_stop)
    if entry <= 0:
        return None
    sl_pct = dist / entry
    if sl_pct < MIN_SL_PCT:
        sl_pct = MIN_SL_PCT
        raw_stop = entry * (1 - sl_pct) if side == "LONG" else entry * (1 + sl_pct)
    if sl_pct > MAX_SL_PCT:
        return None
    return raw_stop, sl_pct


def _long_stop(entry: float, raw_stop: float) -> tuple[float, float, float] | None:
    """Keep a wide long stop, and shrink size so the dollar risk stays near a 1.25% stop."""
    dist = abs(entry - raw_stop)
    if entry <= 0 or raw_stop <= 0 or raw_stop >= entry:
        return None
    sl_pct = dist / entry
    if sl_pct < MIN_SL_PCT:
        sl_pct = MIN_SL_PCT
        raw_stop = entry * (1 - sl_pct)
    scale = 1.0 if sl_pct <= MAX_SL_PCT else MAX_SL_PCT / sl_pct
    return raw_stop, sl_pct, scale


def analyze(symbol: str, bars_15m: list[dict], bars_1h: list[dict]) -> Signal:
    """Use the last *closed* 15m/1h candle so the signal does not repaint mid-bar."""
    if len(bars_15m) < 220 or len(bars_1h) < 60:
        return _wait(symbol, "Not enough candles yet")

    # Drop the forming candle.
    b15 = bars_15m[:-1] if len(bars_15m) > 1 else bars_15m
    b1h = bars_1h[:-1] if len(bars_1h) > 1 else bars_1h
    if len(b15) < 210 or len(b1h) < 55:
        return _wait(symbol, "Waiting for closed candles")

    _, h, l, c = _ohlc(b15)
    _, _, _, c1 = _ohlc(b1h)
    e21 = ema(c, 21)
    e50 = ema(c, 50)
    e200 = ema(c, 200)
    e50_1h = ema(c1, 50)
    atrs = atr(h, l, c, 14)
    st_line, st_dir = supertrend(h, l, c, 10, 3.0)

    i = len(c) - 1
    j = len(c1) - 1
    needed = [e21[i], e50[i], e200[i], atrs[i], st_line[i], e50_1h[j]]
    if any(v is None for v in needed) or st_dir[i] == 0:
        return _wait(symbol, "Indicators warming up", c[i])

    price = c[i]
    ema21_v = float(e21[i])
    ema50_v = float(e50[i])
    ema200_v = float(e200[i])
    atr_v = float(atrs[i])
    st_v = float(st_line[i])
    ema50_1h_v = float(e50_1h[j])
    trend_15m = "UP" if st_dir[i] == 1 else "DOWN"
    trend_1h = "UP" if c1[j] > ema50_1h_v else "DOWN"

    base = dict(
        symbol=symbol,
        entry=price,
        rr=RR,
        trend_15m=trend_15m,
        trend_1h=trend_1h,
        supertrend=st_v,
        ema21=ema21_v,
        ema50=ema50_v,
        ema200=ema200_v,
        atr=atr_v,
    )

    # Higher-timeframe and Supertrend must agree. No counter-trend trades.
    long_ok = st_dir[i] == 1 and price > ema200_v and ema50_v > ema200_v and trend_1h == "UP"
    short_ok = st_dir[i] == -1 and price < ema200_v and ema50_v < ema200_v and trend_1h == "DOWN"
    if not long_ok and not short_ok:
        return Signal(side="WAIT", reason="Trend not aligned (15m Supertrend + 1h EMA50)", stop=0, take=0, sl_pct=0, **base)

    # Pullback anywhere in the last 3 closed bars, then close back with the trend.
    # Do not treat a normal Supertrend gap as a chase — that blocked almost every setup.
    window = range(max(0, i - 2), i + 1)
    touched_long = any(l[k] <= ema21_v * 1.002 for k in window)
    touched_short = any(h[k] >= ema21_v * 0.998 for k in window)
    chase_long = (price - ema21_v) > 1.35 * atr_v
    chase_short = (ema21_v - price) > 1.35 * atr_v

    if long_ok:
        pullback = touched_long and price >= ema21_v
        prior_high = max(h[k] for k in range(max(0, i - 20), i)) if i > 0 else price
        breakout = i >= 20 and price > prior_high and price >= ema21_v
        if not pullback and not breakout:
            if chase_long and not touched_long:
                return Signal(side="WAIT", reason="Uptrend, but price already extended — wait pullback", stop=0, take=0, sl_pct=0, **base)
            return Signal(side="WAIT", reason="Uptrend aligned — wait EMA21 pullback close", stop=0, take=0, sl_pct=0, **base)
        raw_stop = min(st_v, price - 1.5 * atr_v)
        sized = _long_stop(price, raw_stop)
        if not sized:
            return Signal(side="WAIT", reason="Long stop invalid — skip", stop=0, take=0, sl_pct=0, **base)
        stop, sl_pct, scale = sized
        take = price + RR * (price - stop)
        if pullback:
            reason = "Supertrend UP + 1h trend + EMA21 pullback · target 2R"
        else:
            reason = "Supertrend UP + 1h trend + 15m breakout · target 2R"
        if scale < 1:
            reason += " · size reduced for wide stop"
        return Signal(side="LONG", reason=reason, stop=stop, take=take, sl_pct=sl_pct, size_scale=scale, **base)

    if chase_short and not touched_short:
        return Signal(side="WAIT", reason="Downtrend, but price already extended — wait bounce", stop=0, take=0, sl_pct=0, **base)
    if not (touched_short and price <= ema21_v):
        return Signal(side="WAIT", reason="Downtrend aligned — wait EMA21 bounce close", stop=0, take=0, sl_pct=0, **base)
    raw_stop = max(st_v, price + 1.5 * atr_v)
    clamped = _clamp_stop(price, raw_stop, "SHORT")
    if not clamped:
        return Signal(side="WAIT", reason="Stop too wide — skip", stop=0, take=0, sl_pct=0, **base)
    stop, sl_pct = clamped
    take = price - RR * (stop - price)
    return Signal(side="SHORT", reason="Supertrend DOWN + 1h trend + EMA21 bounce · target 2R", stop=stop, take=take, sl_pct=sl_pct, **base)


def ohlc_open(bars: list[dict], i: int) -> float:
    return float(bars[i]["open"])


def chart_overlays(bars: list[dict]) -> dict:
    if len(bars) < 30:
        return {"ema21": [], "ema50": [], "ema200": [], "supertrend": []}
    _, h, l, c = _ohlc(bars)
    times = [int(b["time"]) for b in bars]
    e21, e50, e200 = ema(c, 21), ema(c, 50), ema(c, 200)
    st, _ = supertrend(h, l, c, 10, 3.0)

    def series(vals: list[float | None]) -> list[dict]:
        out = []
        for t, v in zip(times, vals):
            if v is None:
                continue
            out.append({"time": t, "value": round(float(v), 8)})
        return out

    return {
        "ema21": series(e21),
        "ema50": series(e50),
        "ema200": series(e200),
        "supertrend": series(st),
    }
