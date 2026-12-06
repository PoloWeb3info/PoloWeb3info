"""Configurable multi-indicator engine (PRD §2 #2, #4 + §6 / §6.1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

INDICATOR_SOURCES = ("close", "open", "hl2", "hlc3", "ohlc4")
DEFAULT_INDICATOR_TIMEFRAMES = ("5m", "15m", "1h")
DEFAULT_EMA_PERIODS = (9, 20, 50, 200)

# Trend-family indicators can overlap — scoring must not stack them blindly
TREND_SCORE_FAMILY = frozenset({"ema", "macd", "supertrend"})
# Preferred order when de-duplicating trend votes (first wins full weight)
TREND_SCORE_PRIORITY = ("ema", "macd", "supertrend")


@dataclass
class IndicatorConfig:
    # §6.1 EMA defaults: 9 / 20 / 50 / 200 (ema_slow aliases the 20-period line)
    ema_fast: int = 9
    ema_slow: int = 20
    ema_50: int = 50
    ema_200: int = 200
    ema_periods: tuple[int, ...] = field(default_factory=lambda: DEFAULT_EMA_PERIODS)
    # §6.1 RSI
    rsi_period: int = 14
    rsi_buy_below: float = 30.0  # oversold
    rsi_sell_above: float = 70.0  # overbought
    # MACD
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    # Bollinger
    bb_period: int = 20
    bb_std: float = 2.0
    # ATR
    atr_period: int = 14
    # Volume
    volume_ma: int = 20
    volume_breakout_ratio: float = 1.5
    volume_unusual_ratio: float = 2.5
    # ADX — 25+ filters chop better than classic 20 on crypto 15m
    adx_period: int = 14
    adx_trend_threshold: float = 25.0
    # Optional Supertrend
    supertrend_atr_mult: float = 3.0
    # Optional Stochastic RSI
    stoch_rsi_period: int = 14
    stoch_rsi_k: int = 3
    stoch_rsi_d: int = 3
    # Optional pivot lookback for S/R
    sr_lookback: int = 20
    # Session VWAP (UTC day reset) — cumulative series bias false intraday signals
    vwap_session_reset: bool = True
    # §6 management
    source: str = "close"
    active_timeframe: str = "5m"
    timeframes: tuple[str, ...] = field(default_factory=lambda: DEFAULT_INDICATOR_TIMEFRAMES)
    enabled: dict[str, bool] = field(default_factory=dict)
    weights: dict[str, float] = field(default_factory=dict)
    indicators: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Anti-redundancy: do not stack correlated trend votes in the score
    anti_redundancy: bool = True
    trend_family_secondary_weight_scale: float = 0.25

    def normalized(self) -> "IndicatorConfig":
        src = (self.source or "close").strip().lower()
        if src not in INDICATOR_SOURCES:
            src = "close"
        tfs = tuple(self.timeframes) if self.timeframes else DEFAULT_INDICATOR_TIMEFRAMES
        tf = self.active_timeframe if self.active_timeframe in tfs else (tfs[0] if tfs else "5m")
        periods = tuple(int(p) for p in (self.ema_periods or DEFAULT_EMA_PERIODS)) or DEFAULT_EMA_PERIODS
        # Keep named fields aligned with §6.1 set
        ema_fast = max(2, int(self.ema_fast or 9))
        ema_slow = max(3, int(self.ema_slow or 20))
        ema_50 = max(5, int(self.ema_50 or 50))
        ema_200 = max(10, int(self.ema_200 or 200))
        if 9 not in periods:
            periods = (9,) + periods
        if ema_slow not in periods:
            periods = periods + (ema_slow,)
        return IndicatorConfig(
            ema_fast=ema_fast,
            ema_slow=ema_slow,
            ema_50=ema_50,
            ema_200=ema_200,
            ema_periods=tuple(sorted(set(periods))),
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
            volume_breakout_ratio=max(1.0, float(self.volume_breakout_ratio)),
            volume_unusual_ratio=max(1.0, float(self.volume_unusual_ratio)),
            adx_period=max(2, int(self.adx_period)),
            adx_trend_threshold=max(0.0, float(self.adx_trend_threshold)),
            supertrend_atr_mult=max(0.5, float(self.supertrend_atr_mult)),
            stoch_rsi_period=max(2, int(self.stoch_rsi_period)),
            stoch_rsi_k=max(1, int(self.stoch_rsi_k)),
            stoch_rsi_d=max(1, int(self.stoch_rsi_d)),
            sr_lookback=max(5, int(self.sr_lookback)),
            vwap_session_reset=bool(getattr(self, "vwap_session_reset", True)),
            source=src,
            active_timeframe=tf,
            timeframes=tfs,
            enabled=dict(self.enabled or {}),
            weights={k: max(0.0, float(v)) for k, v in (self.weights or {}).items()},
            indicators=dict(self.indicators or {}),
            anti_redundancy=bool(self.anti_redundancy),
            trend_family_secondary_weight_scale=min(1.0, max(0.0, float(self.trend_family_secondary_weight_scale))),
        )

    def as_dict(self) -> dict[str, Any]:
        c = self.normalized()
        return {
            "ema_fast": c.ema_fast,
            "ema_slow": c.ema_slow,
            "ema_50": c.ema_50,
            "ema_200": c.ema_200,
            "ema_periods": list(c.ema_periods),
            "rsi_period": c.rsi_period,
            "rsi_buy_below": c.rsi_buy_below,
            "rsi_sell_above": c.rsi_sell_above,
            "oversold": c.rsi_buy_below,
            "overbought": c.rsi_sell_above,
            "macd_fast": c.macd_fast,
            "macd_slow": c.macd_slow,
            "macd_signal": c.macd_signal,
            "macd": [c.macd_fast, c.macd_slow, c.macd_signal],
            "bb_period": c.bb_period,
            "bb_std": c.bb_std,
            "atr_period": c.atr_period,
            "volume_ma": c.volume_ma,
            "volume_breakout_ratio": c.volume_breakout_ratio,
            "volume_unusual_ratio": c.volume_unusual_ratio,
            "adx_period": c.adx_period,
            "adx_trend_threshold": c.adx_trend_threshold,
            "supertrend_atr_mult": c.supertrend_atr_mult,
            "stoch_rsi_period": c.stoch_rsi_period,
            "stoch_rsi_k": c.stoch_rsi_k,
            "stoch_rsi_d": c.stoch_rsi_d,
            "sr_lookback": c.sr_lookback,
            "vwap_session_reset": bool(getattr(c, "vwap_session_reset", True)),
            "source": c.source,
            "active_timeframe": c.active_timeframe,
            "timeframes": list(c.timeframes),
            "enabled": dict(c.enabled),
            "weights": dict(c.weights),
            "indicators": dict(c.indicators),
            "anti_redundancy": c.anti_redundancy,
            "trend_family_secondary_weight_scale": c.trend_family_secondary_weight_scale,
            "trend_score_family": list(TREND_SCORE_FAMILY),
            "method": "automatic_multi_indicator",
            "section": "6.1_required_indicators",
            "professional_notes": [
                "ema_crossover_* = true cross event only; ema_aligned_* = state",
                "macd_hist_cross_* = histogram flip; macd_hist_pos/neg = state",
                "adx_trend_threshold default 25; volume_breakout 1.5x",
                "vwap uses UTC session reset when vwap_session_reset=true",
            ],
        }

    def is_enabled(self, indicator_id: str) -> bool:
        # Optional modules default OFF when not explicitly configured
        optional = {"stoch_rsi", "supertrend", "obv", "pivots", "support_resistance"}
        if not self.enabled:
            return indicator_id not in optional
        if indicator_id in optional and indicator_id not in self.enabled:
            return False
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


def _rma(values: list[float], period: int) -> list[float | None]:
    """Wilder smoothing (RMA)."""
    out: list[float | None] = [None] * len(values)
    if period <= 0 or len(values) < period:
        return out
    seed = sum(values[:period]) / period
    out[period - 1] = seed
    prev = seed
    for i in range(period, len(values)):
        prev = (prev * (period - 1) + values[i]) / period
        out[i] = prev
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


def _true_range(highs: list[float], lows: list[float], closes: list[float]) -> list[float]:
    trs: list[float] = [highs[0] - lows[0]]
    for i in range(1, len(closes)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        trs.append(tr)
    return trs


def _atr(highs: list[float], lows: list[float], closes: list[float], period: int) -> list[float | None]:
    return _rma(_true_range(highs, lows, closes), period)


def _adx(
    highs: list[float], lows: list[float], closes: list[float], period: int
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    n = len(closes)
    plus_dm = [0.0] * n
    minus_dm = [0.0] * n
    for i in range(1, n):
        up = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        plus_dm[i] = up if up > down and up > 0 else 0.0
        minus_dm[i] = down if down > up and down > 0 else 0.0
    tr = _true_range(highs, lows, closes)
    atr = _rma(tr, period)
    sm_plus = _rma(plus_dm, period)
    sm_minus = _rma(minus_dm, period)
    plus_di: list[float | None] = [None] * n
    minus_di: list[float | None] = [None] * n
    dx: list[float | None] = [None] * n
    for i in range(n):
        if atr[i] is None or atr[i] == 0 or sm_plus[i] is None or sm_minus[i] is None:
            continue
        plus_di[i] = 100.0 * sm_plus[i] / atr[i]
        minus_di[i] = 100.0 * sm_minus[i] / atr[i]
        denom = plus_di[i] + minus_di[i]
        dx[i] = 0.0 if denom == 0 else 100.0 * abs(plus_di[i] - minus_di[i]) / denom
    # ADX = RMA of DX (skip Nones by filling early zeros carefully)
    dx_vals = [d if d is not None else 0.0 for d in dx]
    adx = _rma(dx_vals, period)
    for i, d in enumerate(dx):
        if d is None:
            adx[i] = None
    return adx, plus_di, minus_di


def _utc_day_key(ts: float) -> int:
    """Bucket candle timestamp into a UTC calendar day (seconds since epoch / 86400)."""
    t = float(ts or 0)
    if t > 1e12:
        t = t / 1000.0
    if t <= 0:
        return 0
    return int(t // 86400)


def _vwap(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    vols: list[float],
    timestamps: list[float] | None = None,
    *,
    session_reset: bool = True,
) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    cum_pv = 0.0
    cum_v = 0.0
    last_day = None
    for i in range(len(closes)):
        if session_reset and timestamps is not None and i < len(timestamps):
            day = _utc_day_key(timestamps[i])
            if day and day != last_day:
                cum_pv = 0.0
                cum_v = 0.0
                last_day = day
        tp = (highs[i] + lows[i] + closes[i]) / 3.0
        v = max(0.0, vols[i])
        cum_pv += tp * v
        cum_v += v
        out[i] = None if cum_v <= 0 else cum_pv / cum_v
    return out


def _stoch_rsi(rsi: list[float | None], period: int, k_period: int, d_period: int) -> tuple[list[float | None], list[float | None]]:
    stoch: list[float | None] = [None] * len(rsi)
    for i in range(len(rsi)):
        if i + 1 < period or rsi[i] is None:
            continue
        window = [x for x in rsi[i + 1 - period : i + 1] if x is not None]
        if len(window) < period:
            continue
        lo, hi = min(window), max(window)
        stoch[i] = 50.0 if hi == lo else 100.0 * (rsi[i] - lo) / (hi - lo)
    # %K = SMA of stoch; %D = SMA of %K
    k_src = [x if x is not None else 0.0 for x in stoch]
    k = _sma(k_src, k_period)
    for i, s in enumerate(stoch):
        if s is None:
            k[i] = None
    d_src = [x if x is not None else 0.0 for x in k]
    d = _sma(d_src, d_period)
    for i, kk in enumerate(k):
        if kk is None:
            d[i] = None
    return k, d


def _supertrend(
    highs: list[float], lows: list[float], closes: list[float], atr: list[float | None], mult: float
) -> tuple[list[float | None], list[int | None]]:
    n = len(closes)
    line: list[float | None] = [None] * n
    direction: list[int | None] = [None] * n  # 1 bullish, -1 bearish
    final_upper: list[float | None] = [None] * n
    final_lower: list[float | None] = [None] * n
    for i in range(n):
        if atr[i] is None:
            continue
        mid = (highs[i] + lows[i]) / 2.0
        basic_upper = mid + mult * atr[i]
        basic_lower = mid - mult * atr[i]
        if i == 0 or final_upper[i - 1] is None:
            final_upper[i] = basic_upper
            final_lower[i] = basic_lower
            direction[i] = 1 if closes[i] >= mid else -1
        else:
            final_upper[i] = (
                basic_upper if basic_upper < final_upper[i - 1] or closes[i - 1] > final_upper[i - 1] else final_upper[i - 1]
            )
            final_lower[i] = (
                basic_lower if basic_lower > final_lower[i - 1] or closes[i - 1] < final_lower[i - 1] else final_lower[i - 1]
            )
            prev_dir = direction[i - 1] or 1
            if prev_dir == 1:
                direction[i] = -1 if closes[i] < final_lower[i] else 1
            else:
                direction[i] = 1 if closes[i] > final_upper[i] else -1
        line[i] = final_lower[i] if direction[i] == 1 else final_upper[i]
    return line, direction


def _obv(closes: list[float], vols: list[float]) -> list[float]:
    out = [0.0]
    for i in range(1, len(closes)):
        if closes[i] > closes[i - 1]:
            out.append(out[-1] + vols[i])
        elif closes[i] < closes[i - 1]:
            out.append(out[-1] - vols[i])
        else:
            out.append(out[-1])
    return out


def _pivot_points(high: float, low: float, close: float) -> dict[str, float]:
    pp = (high + low + close) / 3.0
    r1 = 2 * pp - low
    s1 = 2 * pp - high
    r2 = pp + (high - low)
    s2 = pp - (high - low)
    r3 = high + 2 * (pp - low)
    s3 = low - 2 * (high - pp)
    return {"pp": pp, "r1": r1, "r2": r2, "r3": r3, "s1": s1, "s2": s2, "s3": s3}


def _swing_sr(highs: list[float], lows: list[float], lookback: int) -> dict[str, float | None]:
    if len(highs) < lookback:
        return {"resistance": None, "support": None}
    window_h = highs[-lookback:]
    window_l = lows[-lookback:]
    return {"resistance": max(window_h), "support": min(window_l)}


def compute_indicators(candles: list[dict[str, float]], cfg: IndicatorConfig) -> dict[str, Any]:
    cfg = cfg.normalized()
    need = max(
        cfg.ema_200,
        cfg.macd_slow + cfg.macd_signal,
        cfg.bb_period,
        cfg.rsi_period,
        cfg.adx_period * 2,
        cfg.volume_ma,
        60,
    ) + 2
    # Soften readiness: allow compute with fewer bars but mark partial
    min_bars = max(cfg.ema_slow, cfg.rsi_period, cfg.bb_period, cfg.macd_slow) + 2
    if len(candles) < min_bars:
        return {
            "ready": False,
            "reason": "insufficient_candles",
            "values": {},
            "config": cfg.as_dict(),
            "section": "6.1_required_indicators",
            "sections": ["6_technical_indicator_engine", "6.1_required_indicators"],
            "auto_calculated": True,
        }

    source_vals = _source_series(candles, cfg.source)
    closes = [float(c["close"]) for c in candles]
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
    vols = [float(c["volume"]) for c in candles]
    n = len(closes)
    none_series: list[float | None] = [None] * n

    # EMA stack §6.1
    ema_series: dict[str, list[float | None]] = {}
    if cfg.is_enabled("ema"):
        for p in cfg.ema_periods:
            ema_series[f"ema_{p}"] = _ema(source_vals, p)
        ema_fast = ema_series.get(f"ema_{cfg.ema_fast}") or _ema(source_vals, cfg.ema_fast)
        ema_slow = ema_series.get(f"ema_{cfg.ema_slow}") or _ema(source_vals, cfg.ema_slow)
        ema_50 = ema_series.get(f"ema_{cfg.ema_50}") or _ema(source_vals, cfg.ema_50)
        ema_200 = ema_series.get(f"ema_{cfg.ema_200}") or _ema(source_vals, cfg.ema_200)
    else:
        ema_fast = ema_slow = ema_50 = ema_200 = none_series

    rsi = _rsi(source_vals, cfg.rsi_period) if cfg.is_enabled("rsi") else none_series

    if cfg.is_enabled("macd"):
        ema_macd_fast = _ema(source_vals, cfg.macd_fast)
        ema_macd_slow = _ema(source_vals, cfg.macd_slow)
        macd_line: list[float | None] = [
            None if a is None or b is None else a - b for a, b in zip(ema_macd_fast, ema_macd_slow)
        ]
        macd_vals = [x if x is not None else 0.0 for x in macd_line]
        macd_signal = _ema(macd_vals, cfg.macd_signal)
        for i, x in enumerate(macd_line):
            if x is None:
                macd_signal[i] = None
        hist = [None if m is None or s is None else m - s for m, s in zip(macd_line, macd_signal)]
    else:
        macd_line = macd_signal = hist = none_series

    if cfg.is_enabled("bollinger"):
        mid = _sma(source_vals, cfg.bb_period)
        bb_upper: list[float | None] = [None] * n
        bb_lower: list[float | None] = [None] * n
        for i in range(n):
            if mid[i] is None or i + 1 < cfg.bb_period:
                continue
            window = source_vals[i + 1 - cfg.bb_period : i + 1]
            mean = mid[i]
            var = sum((x - mean) ** 2 for x in window) / cfg.bb_period
            std = var**0.5
            bb_upper[i] = mean + cfg.bb_std * std
            bb_lower[i] = mean - cfg.bb_std * std
    else:
        mid = bb_upper = bb_lower = none_series

    atr = _atr(highs, lows, closes, cfg.atr_period) if cfg.is_enabled("atr") else none_series

    if cfg.is_enabled("adx"):
        adx, plus_di, minus_di = _adx(highs, lows, closes, cfg.adx_period)
    else:
        adx = plus_di = minus_di = none_series

    vol_ma = _sma(vols, cfg.volume_ma) if cfg.is_enabled("volume") else none_series
    timestamps = [float(c.get("ts") or c.get("open_time") or c.get("time") or 0) for c in candles]
    vwap = (
        _vwap(
            highs,
            lows,
            closes,
            vols,
            timestamps,
            session_reset=bool(getattr(cfg, "vwap_session_reset", True)),
        )
        if cfg.is_enabled("vwap")
        else none_series
    )

    # Optional modules
    if cfg.is_enabled("stoch_rsi"):
        stoch_k, stoch_d = _stoch_rsi(rsi if cfg.is_enabled("rsi") else _rsi(source_vals, cfg.stoch_rsi_period), cfg.stoch_rsi_period, cfg.stoch_rsi_k, cfg.stoch_rsi_d)
    else:
        stoch_k = stoch_d = none_series

    if cfg.is_enabled("supertrend"):
        st_line, st_dir = _supertrend(highs, lows, closes, atr if cfg.is_enabled("atr") else _atr(highs, lows, closes, cfg.atr_period), cfg.supertrend_atr_mult)
    else:
        st_line = none_series
        st_dir = [None] * n

    obv = _obv(closes, vols) if cfg.is_enabled("obv") else [None] * n  # type: ignore[list-item]

    pivots = None
    if cfg.is_enabled("pivots") and n >= 2:
        # Use prior closed candle HLC for classic pivots
        pivots = _pivot_points(highs[-2], lows[-2], closes[-2])

    sr = _swing_sr(highs, lows, cfg.sr_lookback) if cfg.is_enabled("support_resistance") else {"resistance": None, "support": None}

    i = n - 1
    vol_ratio = None
    if vol_ma[i] not in (None, 0) and vols[i] is not None:
        vol_ratio = vols[i] / vol_ma[i]  # type: ignore[operator]

    # EMA uses / analysis helpers
    e9, e20, e50, e200 = ema_fast[i], ema_slow[i], ema_50[i], ema_200[i]
    prev_e9 = ema_fast[i - 1] if i >= 1 else None
    prev_e20 = ema_slow[i - 1] if i >= 1 else None
    ema_trend = None
    if None not in (e9, e20, e50):
        if e9 > e20 > e50:
            ema_trend = "bullish"
        elif e9 < e20 < e50:
            ema_trend = "bearish"
        else:
            ema_trend = "mixed"
    pullback_near_ema20 = None
    if e20 is not None and closes[i]:
        pullback_near_ema20 = abs(closes[i] - e20) / closes[i] <= 0.004  # ~40 bps
    # True crossover events (prev bar opposite side) — not persistent alignment.
    ema_aligned_bullish = e9 is not None and e20 is not None and e9 > e20
    ema_aligned_bearish = e9 is not None and e20 is not None and e9 < e20
    ema_crossover_bullish = bool(
        ema_aligned_bullish
        and prev_e9 is not None
        and prev_e20 is not None
        and prev_e9 <= prev_e20
    )
    ema_crossover_bearish = bool(
        ema_aligned_bearish
        and prev_e9 is not None
        and prev_e20 is not None
        and prev_e9 >= prev_e20
    )

    # MACD histogram flip events vs persistent sign
    hist_now = hist[i]
    hist_prev = hist[i - 1] if i >= 1 else None
    macd_hist_pos = hist_now is not None and hist_now > 0
    macd_hist_neg = hist_now is not None and hist_now < 0
    macd_hist_cross_up = bool(
        macd_hist_pos and hist_prev is not None and hist_prev <= 0
    )
    macd_hist_cross_down = bool(
        macd_hist_neg and hist_prev is not None and hist_prev >= 0
    )

    adx_val = adx[i]
    market_regime = None
    if adx_val is not None:
        market_regime = "trending" if adx_val >= cfg.adx_trend_threshold else "sideways"

    price_vs_vwap = None
    if vwap[i] is not None and closes[i]:
        price_vs_vwap = "above" if closes[i] >= vwap[i] else "below"

    values: dict[str, Any] = {
        "close": closes[i],
        "source": source_vals[i],
        # EMA
        "ema_fast": e9,
        "ema_slow": e20,
        "ema_9": e9,
        "ema_20": e20,
        "ema_50": e50,
        "ema_200": e200,
        "ema_trend": ema_trend,
        "ema_aligned_bullish": ema_aligned_bullish,
        "ema_aligned_bearish": ema_aligned_bearish,
        "ema_crossover_bullish": ema_crossover_bullish,
        "ema_crossover_bearish": ema_crossover_bearish,
        "ema_pullback_near_20": pullback_near_ema20,
        "ema_dynamic_support": e20 if ema_trend == "bullish" else e50,
        "ema_dynamic_resistance": e20 if ema_trend == "bearish" else e50,
        # RSI
        "rsi": rsi[i],
        "rsi_oversold": (rsi[i] is not None and rsi[i] <= cfg.rsi_buy_below),
        "rsi_overbought": (rsi[i] is not None and rsi[i] >= cfg.rsi_sell_above),
        # MACD
        "macd": macd_line[i],
        "macd_signal": macd_signal[i],
        "macd_hist": hist[i],
        "macd_hist_strength": abs(hist[i]) if hist[i] is not None else None,
        "macd_hist_pos": macd_hist_pos,
        "macd_hist_neg": macd_hist_neg,
        "macd_hist_cross_up": macd_hist_cross_up,
        "macd_hist_cross_down": macd_hist_cross_down,
        # Bollinger
        "bb_mid": mid[i],
        "bb_upper": bb_upper[i],
        "bb_lower": bb_lower[i],
        "bb_width": (bb_upper[i] - bb_lower[i]) if bb_upper[i] is not None and bb_lower[i] is not None else None,
        # ATR
        "atr": atr[i],
        "atr_stop_distance": atr[i],
        # ADX
        "adx": adx_val,
        "plus_di": plus_di[i],
        "minus_di": minus_di[i],
        "adx_regime": market_regime,
        # Volume
        "volume": vols[i],
        "volume_ma": vol_ma[i],
        "volume_ratio": vol_ratio,
        "volume_breakout": bool(vol_ratio is not None and vol_ratio >= cfg.volume_breakout_ratio),
        "volume_unusual": bool(vol_ratio is not None and vol_ratio >= cfg.volume_unusual_ratio),
        # VWAP
        "vwap": vwap[i],
        "price_vs_vwap": price_vs_vwap,
        # Optional
        "stoch_rsi_k": stoch_k[i],
        "stoch_rsi_d": stoch_d[i],
        "supertrend": st_line[i],
        "supertrend_direction": st_dir[i],
        "obv": obv[i] if cfg.is_enabled("obv") else None,
        "pivots": pivots,
        "support": sr.get("support"),
        "resistance": sr.get("resistance"),
    }

    # RSI divergence (simple: price higher high vs RSI lower high over last 5 bars)
    divergence = None
    if cfg.is_enabled("rsi") and n >= 6 and all(rsi[j] is not None for j in range(n - 5, n)):
        price_up = closes[i] > max(closes[n - 5 : i])
        price_dn = closes[i] < min(closes[n - 5 : i])
        rsi_up = rsi[i] > max(rsi[n - 5 : i])  # type: ignore[operator]
        rsi_dn = rsi[i] < min(rsi[n - 5 : i])  # type: ignore[operator]
        if price_up and rsi_dn:
            divergence = "bearish"
        elif price_dn and rsi_up:
            divergence = "bullish"
    values["rsi_divergence"] = divergence

    readiness_checks: list[bool] = []
    if cfg.is_enabled("ema"):
        readiness_checks.append(values["ema_9"] is not None and values["ema_20"] is not None)
    if cfg.is_enabled("rsi"):
        readiness_checks.append(values["rsi"] is not None)
    if cfg.is_enabled("macd"):
        readiness_checks.append(values["macd"] is not None)
    if cfg.is_enabled("atr"):
        readiness_checks.append(values["atr"] is not None)
    if cfg.is_enabled("adx"):
        readiness_checks.append(values["adx"] is not None or len(candles) < need)
    if not readiness_checks:
        readiness_checks = [True]

    uses = {
        "ema": ["trend_direction", "pullback_confirmation", "moving_average_crossover", "dynamic_support_resistance"],
        "rsi": ["momentum_confirmation", "bullish_recovery", "bearish_weakening", "divergence_detection"],
        "macd": ["momentum_crossover", "histogram_strength", "trend_confirmation"],
        "bollinger": ["volatility_analysis", "band_breakout", "mean_reversion", "price_extension"],
        "atr": ["stop_loss_distance", "volatility_filter", "position_risk_calculation", "dynamic_trailing_stop"],
        "adx": ["trend_strength", "trend_vs_sideways_classification"],
        "volume": ["current_volume", "average_volume_20", "volume_ratio", "volume_breakout", "unusual_volume"],
        "vwap": ["price_vs_vwap", "intraday_trend_confirmation", "pullback_confirmation"],
    }

    return {
        "ready": all(readiness_checks),
        "partial": len(candles) < need,
        "config": cfg.as_dict(),
        "values": values,
        "uses": uses,
        "enabled": {k: cfg.is_enabled(k) for k in (
            "ema", "rsi", "macd", "bollinger", "atr", "adx", "volume", "vwap",
            "stoch_rsi", "supertrend", "obv", "pivots", "support_resistance",
        )},
        "weights": dict(cfg.weights),
        "optional_modules": {
            "stoch_rsi": cfg.is_enabled("stoch_rsi"),
            "supertrend": cfg.is_enabled("supertrend"),
            "obv": cfg.is_enabled("obv"),
            "pivots": cfg.is_enabled("pivots"),
            "support_resistance": cfg.is_enabled("support_resistance"),
        },
        "anti_redundancy": {
            "enabled": cfg.anti_redundancy,
            "trend_family": list(TREND_SCORE_FAMILY),
            "priority": list(TREND_SCORE_PRIORITY),
            "secondary_weight_scale": cfg.trend_family_secondary_weight_scale,
            "note": "EMA, MACD, and Supertrend can overlap — scoring does not stack full weights.",
        },
        "source": cfg.source,
        "active_timeframe": cfg.active_timeframe,
        "auto_calculated": True,
        "section": "6.1_required_indicators",
        "sections": ["6_technical_indicator_engine", "6.1_required_indicators"],
        "series": {
            "ema_fast": ema_fast,
            "ema_slow": ema_slow,
            "ema_9": ema_fast,
            "ema_20": ema_slow,
            "ema_50": ema_50,
            "ema_200": ema_200,
            "rsi": rsi,
            "macd": macd_line,
            "macd_signal": macd_signal,
            "macd_hist": hist,
            "bb_mid": mid,
            "bb_upper": bb_upper,
            "bb_lower": bb_lower,
            "atr": atr,
            "adx": adx,
            "plus_di": plus_di,
            "minus_di": minus_di,
            "volume_ma": vol_ma,
            "vwap": vwap,
            "stoch_rsi_k": stoch_k,
            "stoch_rsi_d": stoch_d,
            "supertrend": st_line,
            "obv": obv,
        },
        "series_tail": {
            "ema_9": ema_fast[-5:],
            "ema_20": ema_slow[-5:],
            "ema_50": ema_50[-5:],
            "rsi": rsi[-5:],
            "adx": adx[-5:],
        },
    }
