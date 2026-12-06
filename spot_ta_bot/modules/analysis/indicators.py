"""Configurable multi-indicator engine (PRD §2 #2, #4 + §6)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

INDICATOR_SOURCES = ("close", "open", "hl2", "hlc3", "ohlc4")
DEFAULT_INDICATOR_TIMEFRAMES = ("5m", "15m", "1h")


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
    # §6 management
    source: str = "close"
    active_timeframe: str = "5m"
    timeframes: tuple[str, ...] = field(default_factory=lambda: DEFAULT_INDICATOR_TIMEFRAMES)
    enabled: dict[str, bool] = field(default_factory=dict)
    weights: dict[str, float] = field(default_factory=dict)
    indicators: dict[str, dict[str, Any]] = field(default_factory=dict)

    def normalized(self) -> "IndicatorConfig":
        src = (self.source or "close").strip().lower()
        if src not in INDICATOR_SOURCES:
            src = "close"
        tfs = tuple(self.timeframes) if self.timeframes else DEFAULT_INDICATOR_TIMEFRAMES
        tf = self.active_timeframe if self.active_timeframe in tfs else (tfs[0] if tfs else "5m")
        enabled = dict(self.enabled or {})
        weights = {k: max(0.0, float(v)) for k, v in (self.weights or {}).items()}
        indicators = dict(self.indicators or {})
        return IndicatorConfig(
            ema_fast=max(2, int(self.ema_fast)),
            ema_slow=max(3, int(self.ema_slow)),
            rsi_period=max(2, int(self.rsi_period)),
            rsi_buy_below=float(self.rsi_buy_below),
            rsi_sell_above=float(self.rsi_sell_above),
            macd_fast=max(2, int(self.macd_fast)),
            macd_slow=max(3, int(self.macd_slow)),
            macd_signal=max(2, int(self.macd_signal)),
            bb_period=max(2, int(self.bb_period)),
            bb_std=max(0.1, float(self.bb_std)),
            atr_period=max(2, int(self.atr_period)),
            volume_ma=max(2, int(self.volume_ma)),
            source=src,
            active_timeframe=tf,
            timeframes=tfs,
            enabled=enabled,
            weights=weights,
            indicators=indicators,
        )

    def as_dict(self) -> dict[str, Any]:
        c = self.normalized()
        return {
            "ema_fast": c.ema_fast,
            "ema_slow": c.ema_slow,
            "rsi_period": c.rsi_period,
            "rsi_buy_below": c.rsi_buy_below,
            "rsi_sell_above": c.rsi_sell_above,
            "macd_fast": c.macd_fast,
            "macd_slow": c.macd_slow,
            "macd_signal": c.macd_signal,
            "macd": [c.macd_fast, c.macd_slow, c.macd_signal],
            "bb_period": c.bb_period,
            "bb_std": c.bb_std,
            "atr_period": c.atr_period,
            "volume_ma": c.volume_ma,
            "source": c.source,
            "active_timeframe": c.active_timeframe,
            "timeframes": list(c.timeframes),
            "enabled": dict(c.enabled),
            "weights": dict(c.weights),
            "indicators": dict(c.indicators),
            "method": "automatic_multi_indicator",
        }

    def is_enabled(self, indicator_id: str) -> bool:
        if not self.enabled:
            return True
        return bool(self.enabled.get(indicator_id, True))


def _source_series(candles: list[dict[str, float]], source: str) -> list[float]:
    src = (source or "close").strip().lower()
    out: list[float] = []
    for c in candles:
        o = float(c.get("open") or 0)
        h = float(c.get("high") or 0)
        l = float(c.get("low") or 0)
        cl = float(c.get("close") or 0)
        if src == "open":
            out.append(o)
        elif src == "hl2":
            out.append((h + l) / 2.0)
        elif src == "hlc3":
            out.append((h + l + cl) / 3.0)
        elif src == "ohlc4":
            out.append((o + h + l + cl) / 4.0)
        else:
            out.append(cl)
    return out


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
    cfg = cfg.normalized()
    need = max(cfg.ema_slow, cfg.macd_slow + cfg.macd_signal, cfg.bb_period, cfg.rsi_period) + 2
    if len(candles) < need:
        return {
            "ready": False,
            "reason": "insufficient_candles",
            "values": {},
            "config": cfg.as_dict(),
            "section": "6_technical_indicator_engine",
            "auto_calculated": True,
        }

    source_vals = _source_series(candles, cfg.source)
    closes = [c["close"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]
    vols = [c["volume"] for c in candles]

    ema_fast = _ema(source_vals, cfg.ema_fast) if cfg.is_enabled("ema") else [None] * len(candles)
    ema_slow = _ema(source_vals, cfg.ema_slow) if cfg.is_enabled("ema") else [None] * len(candles)
    rsi = _rsi(source_vals, cfg.rsi_period) if cfg.is_enabled("rsi") else [None] * len(candles)

    if cfg.is_enabled("macd"):
        ema_macd_fast = _ema(source_vals, cfg.macd_fast)
        ema_macd_slow = _ema(source_vals, cfg.macd_slow)
        macd_line: list[float | None] = []
        for a, b in zip(ema_macd_fast, ema_macd_slow):
            macd_line.append(None if a is None or b is None else a - b)
        macd_vals = [x if x is not None else 0.0 for x in macd_line]
        macd_signal = _ema(macd_vals, cfg.macd_signal)
        for i, x in enumerate(macd_line):
            if x is None:
                macd_signal[i] = None
        hist: list[float | None] = []
        for m, s in zip(macd_line, macd_signal):
            hist.append(None if m is None or s is None else m - s)
    else:
        macd_line = [None] * len(candles)
        macd_signal = [None] * len(candles)
        hist = [None] * len(candles)

    if cfg.is_enabled("bollinger"):
        mid = _sma(source_vals, cfg.bb_period)
        bb_upper: list[float | None] = [None] * len(source_vals)
        bb_lower: list[float | None] = [None] * len(source_vals)
        for i in range(len(source_vals)):
            if mid[i] is None or i + 1 < cfg.bb_period:
                continue
            window = source_vals[i + 1 - cfg.bb_period : i + 1]
            mean = mid[i]
            var = sum((x - mean) ** 2 for x in window) / cfg.bb_period
            std = var**0.5
            bb_upper[i] = mean + cfg.bb_std * std
            bb_lower[i] = mean - cfg.bb_std * std
    else:
        mid = [None] * len(candles)
        bb_upper = [None] * len(candles)
        bb_lower = [None] * len(candles)

    atr = _atr(highs, lows, closes, cfg.atr_period) if cfg.is_enabled("atr") else [None] * len(candles)
    vol_ma = _sma(vols, cfg.volume_ma) if cfg.is_enabled("volume") else [None] * len(candles)

    i = len(closes) - 1
    values = {
        "close": closes[i],
        "source": source_vals[i],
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

    # Ready if at least one enabled indicator produced a value
    readiness_checks: list[bool] = []
    if cfg.is_enabled("ema"):
        readiness_checks.append(values["ema_fast"] is not None and values["ema_slow"] is not None)
    if cfg.is_enabled("rsi"):
        readiness_checks.append(values["rsi"] is not None)
    if cfg.is_enabled("macd"):
        readiness_checks.append(values["macd"] is not None)
    if cfg.is_enabled("atr"):
        readiness_checks.append(values["atr"] is not None)
    if not readiness_checks:
        readiness_checks = [True]

    return {
        "ready": all(readiness_checks),
        "config": cfg.as_dict(),
        "values": values,
        "enabled": dict(cfg.enabled),
        "weights": dict(cfg.weights),
        "source": cfg.source,
        "active_timeframe": cfg.active_timeframe,
        "auto_calculated": True,
        "section": "6_technical_indicator_engine",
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
