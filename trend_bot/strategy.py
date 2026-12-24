"""EMA analysis gives the signal. Live price confirms it against daily VWAP.

The EMA signal uses closed 15m candles: Supertrend, price and EMA50 versus EMA200,
1h EMA50, and an EMA21 pullback or breakout. A trade can open as soon as price is
at least 0.10% beyond VWAP on that same side. It does not wait for a 15m or 5m close.
Stop uses 15m ATR, 1.5 times, target 1R.
"""

from __future__ import annotations

from dataclasses import dataclass

from trend_bot.indicators import atr, ema, supertrend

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


def _atr_value(bars: list[dict]) -> float | None:
    if len(bars) < 16:
        return None
    values = atr(
        [float(b["high"]) for b in bars],
        [float(b["low"]) for b in bars],
        [float(b["close"]) for b in bars],
        14,
    )
    return values[-1] if values else None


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


def ema_setup(bars_15m: list[dict], bars_1h: list[dict]) -> dict:
    """Previous Supertrend + EMA analysis on closed candles. side is LONG, SHORT, or None."""
    empty = {
        "side": None,
        "reason": "EMA analysis is not ready",
        "trend_15m": "—",
        "trend_1h": "—",
        "supertrend": 0.0,
        "ema21": 0.0,
        "ema50": 0.0,
        "ema200": 0.0,
    }
    if len(bars_15m) < 210 or len(bars_1h) < 55:
        return empty
    high = [float(b["high"]) for b in bars_15m]
    low = [float(b["low"]) for b in bars_15m]
    close = [float(b["close"]) for b in bars_15m]
    close_1h = [float(b["close"]) for b in bars_1h]
    e21 = ema(close, 21)
    e50 = ema(close, 50)
    e200 = ema(close, 200)
    e50_1h = ema(close_1h, 50)
    atrs = atr(high, low, close, 14)
    st_line, st_dir = supertrend(high, low, close, 10, 3.0)
    i = len(close) - 1
    j = len(close_1h) - 1
    needed = [e21[i], e50[i], e200[i], atrs[i], st_line[i], e50_1h[j]]
    if any(v is None for v in needed) or st_dir[i] == 0:
        return empty
    price = close[i]
    ema21_v = float(e21[i])
    ema50_v = float(e50[i])
    ema200_v = float(e200[i])
    atr_v = float(atrs[i])
    trend_1h = "UP" if close_1h[j] > float(e50_1h[j]) else "DOWN"
    trend_15m = "UP" if st_dir[i] == 1 else "DOWN"
    out = {
        "side": None,
        "reason": "Trend not aligned (15m Supertrend + EMA + 1h EMA50)",
        "trend_15m": trend_15m,
        "trend_1h": trend_1h,
        "supertrend": float(st_line[i]),
        "ema21": ema21_v,
        "ema50": ema50_v,
        "ema200": ema200_v,
    }
    long_ok = st_dir[i] == 1 and price > ema200_v and ema50_v > ema200_v and trend_1h == "UP"
    short_ok = st_dir[i] == -1 and price < ema200_v and ema50_v < ema200_v and trend_1h == "DOWN"
    if not long_ok and not short_ok:
        return out
    window = range(max(0, i - 2), i + 1)
    if long_ok:
        touched = any(low[k] <= ema21_v * 1.002 for k in window)
        pullback = touched and price >= ema21_v
        prior_high = max(high[k] for k in range(max(0, i - 20), i)) if i > 0 else price
        breakout = i >= 20 and price > prior_high and price >= ema21_v
        if pullback or breakout:
            out["side"] = "LONG"
            out["reason"] = "Supertrend UP + EMA21 pullback or breakout"
        else:
            out["reason"] = "Uptrend aligned, waiting for EMA21 pullback"
        return out
    touched = any(high[k] >= ema21_v * 0.998 for k in window)
    if touched and price <= ema21_v:
        out["side"] = "SHORT"
        out["reason"] = "Supertrend DOWN + EMA21 bounce"
    else:
        out["reason"] = "Downtrend aligned, waiting for EMA21 bounce"
    return out


def _still_beyond(side: str, price: float, vwap: float | None) -> bool:
    if price <= 0 or vwap is None or vwap <= 0:
        return False
    if abs(price - vwap) / price < MIN_CROSS_PCT:
        return False
    if side == "LONG":
        return price > vwap
    return price < vwap


def _from_current(symbol: str, side: str, price: float, atr_v: float, vwap: float, setup: dict) -> Signal:
    levels = _levels(price, atr_v, side)
    if not levels:
        return _wait(symbol, "Stop wider than 1.25% — skip", price, vwap, atr_v)
    stop, take, sl_pct = levels
    reason = (
        "EMA signal long · VWAP confirm · target 1R"
        if side == "LONG"
        else "EMA signal short · VWAP confirm · target 1R"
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
        trend_15m=str(setup.get("trend_15m") or ("UP" if side == "LONG" else "DOWN")),
        trend_1h=str(setup.get("trend_1h") or "—"),
        supertrend=float(setup.get("supertrend") or 0),
        ema21=float(setup.get("ema21") or 0),
        ema50=float(setup.get("ema50") or 0),
        ema200=float(setup.get("ema200") or 0),
        atr=atr_v,
        vwap=vwap,
    )


def _with_setup(sig: Signal, setup: dict) -> Signal:
    sig.trend_15m = str(setup.get("trend_15m") or sig.trend_15m)
    sig.trend_1h = str(setup.get("trend_1h") or "—")
    sig.supertrend = float(setup.get("supertrend") or 0)
    sig.ema21 = float(setup.get("ema21") or 0)
    sig.ema50 = float(setup.get("ema50") or 0)
    sig.ema200 = float(setup.get("ema200") or 0)
    return sig


def analyze(
    symbol: str,
    bars_15m: list[dict],
    current_price: float | None = None,
    bars_1h: list[dict] | None = None,
) -> Signal:
    """EMA gives the signal. Enter as soon as live price confirms 0.10% beyond VWAP."""
    if len(bars_15m) < 211:
        return _wait(symbol, "Not enough candles yet")

    forming = bars_15m[-1]
    live_price = float(current_price) if current_price and current_price > 0 else float(forming["close"])
    bars = with_live_price(bars_15m, live_price)
    closed = bars[:-1]
    closed_1h = (bars_1h or [])[:-1]
    if len(closed) < 210:
        return _wait(symbol, "Waiting for a closed 15m candle")

    setup = ema_setup(closed, closed_1h)
    atr_v = _atr_value(closed)
    vwaps = session_vwap(bars)
    vwap_now = float(vwaps[-1] or 0.0)
    side = setup.get("side")
    if side not in {"LONG", "SHORT"}:
        return _with_setup(
            _wait(symbol, str(setup.get("reason") or "EMA analysis is not ready"), live_price, vwap_now, float(atr_v or 0)),
            setup,
        )
    if not vwap_now or not atr_v:
        return _with_setup(_wait(symbol, "VWAP is not ready", live_price, vwap_now, float(atr_v or 0)), setup)
    if not _still_beyond(side, live_price, vwap_now):
        return _with_setup(
            _wait(
                symbol,
                "EMA signal is ready. Waiting for price to confirm 0.10% beyond VWAP.",
                live_price,
                vwap_now,
                float(atr_v),
            ),
            setup,
        )
    decided = _from_current(symbol, side, live_price, float(atr_v), vwap_now, setup)
    return decided


def _series(times: list[int], values: list[float | None]) -> list[dict]:
    out = []
    for stamp, value in zip(times, values):
        if value is None:
            continue
        out.append({"time": stamp, "value": round(float(value), 8)})
    return out


def chart_overlays(bars: list[dict]) -> dict:
    empty = {"vwap": [], "ema21": [], "ema50": [], "ema200": [], "supertrend": []}
    if len(bars) < 2:
        return empty
    times = [int(b["time"]) for b in bars]
    high = [float(b["high"]) for b in bars]
    low = [float(b["low"]) for b in bars]
    close = [float(b["close"]) for b in bars]
    st_line, _ = supertrend(high, low, close, 10, 3.0)
    return {
        "vwap": _series(times, session_vwap(bars)),
        "ema21": _series(times, ema(close, 21)),
        "ema50": _series(times, ema(close, 50)),
        "ema200": _series(times, ema(close, 200)),
        "supertrend": _series(times, st_line),
    }
