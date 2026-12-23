"""Daily VWAP cross. A forming 15m candle can signal before it closes.

Price must be at least 0.10% beyond VWAP. A bare cross is ignored.
If the forming candle never qualified, the closed candle can still signal.
Stop 1.5 ATR, target 1R.
"""

from __future__ import annotations

from dataclasses import dataclass

from trend_bot.indicators import atr

RR = 1.0
MIN_SL_PCT = 0.0035
MAX_SL_PCT = 0.0125
ATR_MULT = 1.5
MIN_CROSS_PCT = 0.001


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
        }


def _wait(symbol: str, reason: str, price: float = 0.0, vwap: float = 0.0, atr_v: float = 0.0) -> Signal:
    above = price > vwap > 0
    return Signal(
        symbol=symbol,
        side="WAIT",
        reason=reason,
        entry=price,
        stop=0.0,
        take=0.0,
        sl_pct=0.0,
        rr=RR,
        trend_15m="UP" if above else "DOWN" if vwap > 0 and price < vwap else "—",
        trend_1h="—",
        supertrend=0.0,
        ema21=0.0,
        ema50=0.0,
        ema200=0.0,
        atr=atr_v,
        vwap=vwap,
    )


def session_vwap(bars: list[dict]) -> list[float | None]:
    """UTC-day VWAP from typical price and base volume. Resets at 00:00 UTC."""
    out: list[float | None] = [None] * len(bars)
    day = None
    pv = 0.0
    vv = 0.0
    for i, bar in enumerate(bars):
        stamp = int(bar["time"])
        today = stamp // 86400
        if today != day:
            day = today
            pv = 0.0
            vv = 0.0
        high = float(bar["high"])
        low = float(bar["low"])
        close = float(bar["close"])
        volume = float(bar.get("volume") or 0)
        typical = (high + low + close) / 3.0
        pv += typical * volume
        vv += volume
        out[i] = None if vv <= 0 else pv / vv
    return out


def levels_from_fill(side: str, fill: float, sl_pct: float) -> tuple[float, float]:
    """Rebuild the 1R stop and target from the actual fill price."""
    dist = fill * sl_pct
    if side == "LONG":
        return fill - dist, fill + dist
    return fill + dist, fill - dist


def fill_still_open(side: str, fill: float, stop: float, take: float) -> bool:
    """False when the fill is already through the planned stop or target."""
    if side == "LONG":
        return stop < fill < take
    return take < fill < stop


def _levels(entry: float, atr_v: float, side: str) -> tuple[float, float, float] | None:
    if entry <= 0 or atr_v <= 0:
        return None
    dist = ATR_MULT * atr_v
    sl_pct = dist / entry
    if sl_pct < MIN_SL_PCT:
        sl_pct = MIN_SL_PCT
        dist = entry * sl_pct
    if sl_pct > MAX_SL_PCT:
        return None
    if side == "LONG":
        return entry - dist, entry + RR * dist, sl_pct
    return entry + dist, entry - RR * dist, sl_pct


def _cross_signal(symbol: str, bars: list[dict], price: float, forming: bool) -> Signal | None:
    """Return a VWAP signal for this price, or None when this candle is not a cross."""
    if len(bars) < 30:
        return None
    high = [float(b["high"]) for b in bars]
    low = [float(b["low"]) for b in bars]
    close = [float(b["close"]) for b in bars]
    vwaps = session_vwap(bars)
    # ATR stays on closed candles so a partial candle does not widen the stop by itself.
    atr_bars = bars[:-1] if forming and len(bars) > 30 else bars
    atrs = atr(
        [float(b["high"]) for b in atr_bars],
        [float(b["low"]) for b in atr_bars],
        [float(b["close"]) for b in atr_bars],
        14,
    )
    i = len(bars) - 1
    vwap_now = vwaps[i]
    atr_v = atrs[-1] if atrs else None
    if vwap_now is None or atr_v is None or i < 1:
        return None
    vwap_prev = vwaps[i - 1]
    same_day = int(bars[i]["time"]) // 86400 == int(bars[i - 1]["time"]) // 86400
    prev_close = close[i - 1]
    crossed_up = bool(same_day and vwap_prev is not None and prev_close <= vwap_prev and price > vwap_now)
    crossed_dn = bool(same_day and vwap_prev is not None and prev_close >= vwap_prev and price < vwap_now)
    far_enough = bool(price > 0 and abs(price - float(vwap_now)) / price >= MIN_CROSS_PCT)
    if not crossed_up and not crossed_dn:
        return None
    if not far_enough:
        return _wait(symbol, "VWAP cross is under 0.10%. Waiting for a clearer move.", price, float(vwap_now), float(atr_v))
    side = "LONG" if crossed_up else "SHORT"
    levels = _levels(price, float(atr_v), side)
    if not levels:
        return _wait(symbol, "Stop wider than 1.25% — skip", price, float(vwap_now), float(atr_v))
    stop, take, sl_pct = levels
    when = "forming candle" if forming else "closed candle"
    reason = (
        f"Daily VWAP cross up · {when} · target 1R"
        if side == "LONG"
        else f"Daily VWAP cross down · {when} · target 1R"
    )
    return Signal(
        symbol=symbol,
        side=side,
        reason=reason,
        entry=price,
        stop=stop,
        take=take,
        sl_pct=sl_pct,
        rr=RR,
        trend_15m="UP" if side == "LONG" else "DOWN",
        trend_1h="—",
        supertrend=0.0,
        ema21=0.0,
        ema50=0.0,
        ema200=0.0,
        atr=float(atr_v),
        vwap=float(vwap_now),
    )


def with_live_price(bars: list[dict], price: float) -> list[dict]:
    """Put the latest trade price on the forming candle. Cached klines can be stale."""
    if not bars or price <= 0:
        return bars
    out = [dict(bar) for bar in bars]
    last = dict(out[-1])
    last["close"] = float(price)
    last["high"] = max(float(last["high"]), float(price))
    last["low"] = min(float(last["low"]), float(price))
    out[-1] = last
    return out


def _still_beyond(side: str, price: float, vwap: float | None) -> bool:
    if price <= 0 or vwap is None or vwap <= 0:
        return False
    if abs(price - vwap) / price < MIN_CROSS_PCT:
        return False
    if side == "LONG":
        return price > vwap
    return price < vwap


def _from_current(symbol: str, side: str, price: float, atr_v: float, vwap: float, forming: bool) -> Signal:
    levels = _levels(price, atr_v, side)
    if not levels:
        return _wait(symbol, "Stop wider than 1.25% — skip", price, vwap, atr_v)
    stop, take, sl_pct = levels
    when = "forming candle" if forming else "closed candle"
    reason = (
        f"Daily VWAP cross up · {when} · target 1R"
        if side == "LONG"
        else f"Daily VWAP cross down · {when} · target 1R"
    )
    return Signal(
        symbol=symbol,
        side=side,
        reason=reason,
        entry=price,
        stop=stop,
        take=take,
        sl_pct=sl_pct,
        rr=RR,
        trend_15m="UP" if side == "LONG" else "DOWN",
        trend_1h="—",
        supertrend=0.0,
        ema21=0.0,
        ema50=0.0,
        ema200=0.0,
        atr=atr_v,
        vwap=vwap,
    )


def analyze(symbol: str, bars_15m: list[dict], bars_1h: list[dict] | None = None) -> Signal:
    """Enter on the forming candle once price is 0.10% beyond VWAP. Closed candle is the fallback."""
    del bars_1h
    if len(bars_15m) < 40:
        return _wait(symbol, "Not enough candles yet")

    forming = bars_15m[-1]
    closed = bars_15m[:-1]
    if len(closed) < 30:
        return _wait(symbol, "Waiting for closed candles")

    price = float(forming["close"])
    live = _cross_signal(symbol, closed + [forming], price, True)
    if live is not None and live.side in {"LONG", "SHORT"}:
        return live
    if live is not None and "1.25%" in live.reason:
        return live

    # A closed cross may still enter, but only while the current price is still
    # at least 0.10% beyond VWAP. A reverse is skipped, and levels use the current price.
    done = _cross_signal(symbol, closed, float(closed[-1]["close"]), False)
    vwaps = session_vwap(closed + [forming])
    vwap_now = vwaps[-1]
    if done is not None and vwap_now:
        closed_side = done.side if done.side in {"LONG", "SHORT"} else (
            "LONG" if float(closed[-1]["close"]) > float(done.vwap or 0) else "SHORT"
        )
        if _still_beyond(closed_side, price, float(vwap_now)):
            if done.side in {"LONG", "SHORT"}:
                return _from_current(symbol, done.side, price, float(done.atr), float(vwap_now), False)
            if "1.25%" in done.reason:
                return _wait(symbol, done.reason, price, float(vwap_now), float(done.atr))

    if live is not None:
        return live
    vwap_show = float(vwap_now or 0.0)
    if price > vwap_show > 0:
        return _wait(symbol, "Price is above daily VWAP. Waiting for a new cross.", price, vwap_show)
    if vwap_show > 0 and price < vwap_show:
        return _wait(symbol, "Price is below daily VWAP. Waiting for a new cross.", price, vwap_show)
    return _wait(symbol, "Price is on daily VWAP. Waiting for a cross.", price, vwap_show)


def chart_overlays(bars: list[dict]) -> dict:
    if len(bars) < 2:
        return {"vwap": [], "ema21": [], "ema50": [], "ema200": [], "supertrend": []}
    times = [int(b["time"]) for b in bars]
    values = session_vwap(bars)
    vwap = []
    for stamp, value in zip(times, values):
        if value is None:
            continue
        vwap.append({"time": stamp, "value": round(float(value), 8)})
    return {"vwap": vwap, "ema21": [], "ema50": [], "ema200": [], "supertrend": []}
