"""Daily VWAP cross on the last closed 15m candle. Stop 1.5 ATR, target 1R.

The close must finish at least 0.10% beyond VWAP. A bare cross is ignored.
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


def analyze(symbol: str, bars_15m: list[dict], bars_1h: list[dict] | None = None) -> Signal:
    """Signal only on the last closed 15m candle. The forming candle is ignored."""
    del bars_1h
    if len(bars_15m) < 40:
        return _wait(symbol, "Not enough candles yet")

    bars = bars_15m[:-1] if len(bars_15m) > 1 else bars_15m
    if len(bars) < 30:
        return _wait(symbol, "Waiting for closed candles")

    high = [float(b["high"]) for b in bars]
    low = [float(b["low"]) for b in bars]
    close = [float(b["close"]) for b in bars]
    vwaps = session_vwap(bars)
    atrs = atr(high, low, close, 14)
    i = len(bars) - 1
    price = close[i]
    vwap_now = vwaps[i]
    atr_v = atrs[i]
    if vwap_now is None or atr_v is None or i < 1:
        return _wait(symbol, "VWAP warming up", price)

    vwap_prev = vwaps[i - 1]
    same_day = int(bars[i]["time"]) // 86400 == int(bars[i - 1]["time"]) // 86400
    crossed_up = bool(
        same_day and vwap_prev is not None and close[i - 1] <= vwap_prev and price > vwap_now
    )
    crossed_dn = bool(
        same_day and vwap_prev is not None and close[i - 1] >= vwap_prev and price < vwap_now
    )
    far_enough = bool(price > 0 and abs(price - vwap_now) / price >= MIN_CROSS_PCT)
    if (crossed_up or crossed_dn) and not far_enough:
        return _wait(symbol, "VWAP cross is under 0.10%. Waiting for a clearer close.", price, float(vwap_now), float(atr_v))
    if not crossed_up and not crossed_dn:
        if price > vwap_now:
            return _wait(symbol, "Price is above daily VWAP. Waiting for a new cross.", price, vwap_now, float(atr_v))
        if price < vwap_now:
            return _wait(symbol, "Price is below daily VWAP. Waiting for a new cross.", price, vwap_now, float(atr_v))
        return _wait(symbol, "Price is on daily VWAP. Waiting for a cross.", price, float(vwap_now), float(atr_v))

    side = "LONG" if crossed_up else "SHORT"
    levels = _levels(price, float(atr_v), side)
    if not levels:
        return _wait(symbol, "Stop wider than 1.25% — skip", price, float(vwap_now), float(atr_v))
    stop, take, sl_pct = levels
    reason = (
        "Daily VWAP cross up · target 1R"
        if side == "LONG"
        else "Daily VWAP cross down · target 1R"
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
