"""Classic indicators — local implementations (not TradingView Pine copies)."""

from __future__ import annotations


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
    # signal on available macd values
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
