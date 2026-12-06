"""Configurable multi-indicator engine (PRD §2 #2, #4)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class IndicatorConfig:
    ema_fast: int = 9
    ema_slow: int = 21
    rsi_period: int = 14
    rsi_buy_below: float = 35.0
    rsi_sell_above: float = 65.0
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    bb_period: int = 20
    bb_std: float = 2.0
    atr_period: int = 14
    volume_ma: int = 20


def _ema(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    k = 2 / (period + 1)
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def _sma(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    total = sum(values[:period])
    out[period - 1] = total / period
    for i in range(period, len(values)):
        total += values[i] - values[i - period]
        out[i] = total / period
    return out


def _rsi(closes: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    avg_gain = gains / period
    avg_loss = losses / period
    out[period] = 100.0 if avg_loss == 0 else 100 - (100 / (1 + avg_gain / avg_loss))
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        gain = max(d, 0.0)
        loss = max(-d, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = 100.0 if avg_loss == 0 else 100 - (100 / (1 + avg_gain / avg_loss))
    return out


def _atr(highs: list[float], lows: list[float], closes: list[float], period: int) -> list[float | None]:
    trs: list[float] = [0.0]
    for i in range(1, len(closes)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        trs.append(tr)
    return _sma(trs, period)


def compute_indicators(candles: list[dict[str, float]], cfg: IndicatorConfig) -> dict[str, Any]:
    if len(candles) < max(cfg.ema_slow, cfg.macd_slow + cfg.macd_signal, cfg.bb_period, cfg.rsi_period) + 2:
        return {"ready": False, "reason": "insufficient_candles", "values": {}}

    closes = [c["close"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]
    vols = [c["volume"] for c in candles]

    ema_fast = _ema(closes, cfg.ema_fast)
    ema_slow = _ema(closes, cfg.ema_slow)
    rsi = _rsi(closes, cfg.rsi_period)
    ema_macd_fast = _ema(closes, cfg.macd_fast)
    ema_macd_slow = _ema(closes, cfg.macd_slow)
    macd_line: list[float | None] = []
    for a, b in zip(ema_macd_fast, ema_macd_slow):
        macd_line.append(None if a is None or b is None else a - b)
    # signal on available macd values
    macd_vals = [x if x is not None else 0.0 for x in macd_line]
    macd_signal = _ema(macd_vals, cfg.macd_signal)
    # zero out early where macd wasn't ready
    for i, x in enumerate(macd_line):
        if x is None:
            macd_signal[i] = None
    hist: list[float | None] = []
    for m, s in zip(macd_line, macd_signal):
        hist.append(None if m is None or s is None else m - s)

    mid = _sma(closes, cfg.bb_period)
    bb_upper: list[float | None] = [None] * len(closes)
    bb_lower: list[float | None] = [None] * len(closes)
    for i in range(len(closes)):
        if mid[i] is None or i + 1 < cfg.bb_period:
            continue
        window = closes[i + 1 - cfg.bb_period : i + 1]
        mean = mid[i]
        var = sum((x - mean) ** 2 for x in window) / cfg.bb_period
        std = var**0.5
        bb_upper[i] = mean + cfg.bb_std * std
        bb_lower[i] = mean - cfg.bb_std * std

    atr = _atr(highs, lows, closes, cfg.atr_period)
    vol_ma = _sma(vols, cfg.volume_ma)

    i = len(closes) - 1
    values = {
        "close": closes[i],
        "ema_fast": ema_fast[i],
        "ema_slow": ema_slow[i],
        "rsi": rsi[i],
        "macd": macd_line[i],
        "macd_signal": macd_signal[i],
        "macd_hist": hist[i],
        "bb_mid": mid[i],
        "bb_upper": bb_upper[i],
        "bb_lower": bb_lower[i],
        "atr": atr[i],
        "volume": vols[i],
        "volume_ma": vol_ma[i],
    }
    return {
        "ready": all(values[k] is not None for k in ("ema_fast", "ema_slow", "rsi", "macd", "atr")),
        "config": {
            "ema_fast": cfg.ema_fast,
            "ema_slow": cfg.ema_slow,
            "rsi_period": cfg.rsi_period,
            "macd": [cfg.macd_fast, cfg.macd_slow, cfg.macd_signal],
            "bb_period": cfg.bb_period,
            "bb_std": cfg.bb_std,
            "atr_period": cfg.atr_period,
        },
        "values": values,
        "series": {
            "ema_fast": ema_fast,
            "ema_slow": ema_slow,
            "rsi": rsi,
            "macd": macd_line,
            "macd_signal": macd_signal,
            "macd_hist": hist,
            "bb_mid": mid,
            "bb_upper": bb_upper,
            "bb_lower": bb_lower,
            "atr": atr,
            "volume_ma": vol_ma,
        },
        "series_tail": {
            "ema_fast": ema_fast[-5:],
            "ema_slow": ema_slow[-5:],
            "rsi": rsi[-5:],
        },
    }
