"""Classic indicators — local implementations (not TradingView Pine copies).

Step 3.4 set: EMA 9/21/50/200, RSI14, MACD, ATR14, VWAP, Bollinger, ADX,
Stochastic RSI, Volume MA — plus correlation helpers for feature selection.
"""

from __future__ import annotations

import math


def ema(values: list[float], length: int) -> list[float | None]:
    if length <= 0:
        return [None] * len(values)
    out: list[float | None] = [None] * len(values)
    if not values:
        return out
    k = 2 / (length + 1)
    seed = None
    acc = 0.0
    for i, v in enumerate(values):
        acc += v
        if i + 1 == length:
            seed = acc / length
            out[i] = seed
        elif i + 1 > length and seed is not None:
            seed = v * k + seed * (1 - k)
            out[i] = seed
    return out


def sma(values: list[float], length: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if length <= 0 or not values:
        return out
    acc = 0.0
    for i, v in enumerate(values):
        acc += v
        if i + 1 > length:
            acc -= values[i - length]
        if i + 1 >= length:
            out[i] = acc / length
    return out


def rsi(closes: list[float], length: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    if len(closes) <= length:
        return out
    gains = 0.0
    losses = 0.0
    for i in range(1, length + 1):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    avg_g = gains / length
    avg_l = losses / length
    out[length] = 100.0 if avg_l == 0 else 100 - (100 / (1 + avg_g / avg_l))
    for i in range(length + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        g = max(d, 0.0)
        l = max(-d, 0.0)
        avg_g = (avg_g * (length - 1) + g) / length
        avg_l = (avg_l * (length - 1) + l) / length
        out[i] = 100.0 if avg_l == 0 else 100 - (100 / (1 + avg_g / avg_l))
    return out


def atr(
    highs: list[float], lows: list[float], closes: list[float], length: int = 14
) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    if len(closes) < 2:
        return out
    trs: list[float] = [0.0]
    for i in range(1, len(closes)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    if len(trs) <= length:
        return out
    acc = sum(trs[1 : length + 1]) / length
    out[length] = acc
    for i in range(length + 1, len(trs)):
        acc = (acc * (length - 1) + trs[i]) / length
        out[i] = acc
    return out


def macd(
    closes: list[float], fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    ef = ema(closes, fast)
    es = ema(closes, slow)
    line: list[float | None] = []
    for a, b in zip(ef, es):
        line.append(None if a is None or b is None else a - b)
    compact = [x for x in line if x is not None]
    sig_compact = ema(compact, signal)
    signal_line: list[float | None] = [None] * len(line)
    j = 0
    for i, v in enumerate(line):
        if v is None:
            continue
        signal_line[i] = sig_compact[j]
        j += 1
    hist: list[float | None] = []
    for a, b in zip(line, signal_line):
        hist.append(None if a is None or b is None else a - b)
    return line, signal_line, hist


def vwap(
    highs: list[float], lows: list[float], closes: list[float], volumes: list[float]
) -> list[float | None]:
    """Session-style cumulative VWAP over the provided window."""
    out: list[float | None] = [None] * len(closes)
    cum_pv = 0.0
    cum_v = 0.0
    for i in range(len(closes)):
        typical = (highs[i] + lows[i] + closes[i]) / 3.0
        vol = volumes[i] if i < len(volumes) else 0.0
        cum_pv += typical * vol
        cum_v += vol
        out[i] = (cum_pv / cum_v) if cum_v > 0 else None
    return out


def bollinger(
    closes: list[float], length: int = 20, mult: float = 2.0
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    mid = sma(closes, length)
    upper: list[float | None] = [None] * len(closes)
    lower: list[float | None] = [None] * len(closes)
    for i in range(len(closes)):
        if mid[i] is None or i + 1 < length:
            continue
        window = closes[i + 1 - length : i + 1]
        mean = mid[i]
        var = sum((x - mean) ** 2 for x in window) / length
        std = math.sqrt(var)
        upper[i] = mean + mult * std
        lower[i] = mean - mult * std
    return upper, mid, lower


def adx(
    highs: list[float], lows: list[float], closes: list[float], length: int = 14
) -> tuple[list[float | None], list[float | None], list[float | None]]:
    """Returns (adx, plus_di, minus_di)."""
    n = len(closes)
    adx_out: list[float | None] = [None] * n
    pdi_out: list[float | None] = [None] * n
    mdi_out: list[float | None] = [None] * n
    if n < length + 2:
        return adx_out, pdi_out, mdi_out

    tr: list[float] = [0.0]
    plus_dm: list[float] = [0.0]
    minus_dm: list[float] = [0.0]
    for i in range(1, n):
        up = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        tr.append(
            max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
        )

    atr_s = sum(tr[1 : length + 1])
    pdm_s = sum(plus_dm[1 : length + 1])
    mdm_s = sum(minus_dm[1 : length + 1])
    dx_vals: list[float] = []
    for i in range(length, n):
        if i > length:
            atr_s = atr_s - atr_s / length + tr[i]
            pdm_s = pdm_s - pdm_s / length + plus_dm[i]
            mdm_s = mdm_s - mdm_s / length + minus_dm[i]
        if atr_s <= 0:
            continue
        pdi = 100.0 * pdm_s / atr_s
        mdi = 100.0 * mdm_s / atr_s
        denom = pdi + mdi
        dx = 0.0 if denom == 0 else 100.0 * abs(pdi - mdi) / denom
        pdi_out[i] = pdi
        mdi_out[i] = mdi
        dx_vals.append(dx)
        if len(dx_vals) == length:
            adx_out[i] = sum(dx_vals) / length
        elif len(dx_vals) > length and adx_out[i - 1] is not None:
            adx_out[i] = (adx_out[i - 1] * (length - 1) + dx) / length
    return adx_out, pdi_out, mdi_out


def stochastic_rsi(
    closes: list[float], rsi_len: int = 14, stoch_len: int = 14, smooth_k: int = 3
) -> tuple[list[float | None], list[float | None]]:
    """StochRSI %K and %D (SMA of %K)."""
    r = rsi(closes, rsi_len)
    stoch: list[float | None] = [None] * len(closes)
    for i in range(len(closes)):
        window = [x for x in r[max(0, i + 1 - stoch_len) : i + 1] if x is not None]
        if len(window) < stoch_len or r[i] is None:
            continue
        lo, hi = min(window), max(window)
        stoch[i] = 0.0 if hi == lo else (r[i] - lo) / (hi - lo) * 100.0
    # smooth K
    k = sma([x if x is not None else 0.0 for x in stoch], smooth_k)
    # mask where stoch was None
    k_out: list[float | None] = [
        None if stoch[i] is None else k[i] for i in range(len(closes))
    ]
    d = sma([x if x is not None else 0.0 for x in k_out], smooth_k)
    d_out: list[float | None] = [
        None if k_out[i] is None else d[i] for i in range(len(closes))
    ]
    return k_out, d_out


def volume_ma(volumes: list[float], length: int = 20) -> list[float | None]:
    return sma(volumes, length)


def pearson(a: list[float], b: list[float]) -> float | None:
    n = min(len(a), len(b))
    if n < 5:
        return None
    a = a[-n:]
    b = b[-n:]
    ma = sum(a) / n
    mb = sum(b) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    da = math.sqrt(sum((x - ma) ** 2 for x in a))
    db = math.sqrt(sum((y - mb) ** 2 for y in b))
    if da == 0 or db == 0:
        return None
    return num / (da * db)


def correlation_matrix(
    series_map: dict[str, list[float | None]], lookback: int = 40
) -> dict[str, dict[str, float | None]]:
    keys = list(series_map.keys())
    cleaned: dict[str, list[float]] = {}
    for k, vals in series_map.items():
        tail = [float(v) for v in vals[-lookback:] if v is not None]
        if len(tail) >= 5:
            cleaned[k] = tail
    mat: dict[str, dict[str, float | None]] = {k: {} for k in keys}
    for i, a in enumerate(keys):
        for b in keys[i:]:
            if a not in cleaned or b not in cleaned:
                corr = None
            else:
                n = min(len(cleaned[a]), len(cleaned[b]))
                corr = pearson(cleaned[a][-n:], cleaned[b][-n:])
            mat[a][b] = corr
            mat[b][a] = corr
    return mat
