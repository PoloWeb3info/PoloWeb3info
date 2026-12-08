"""Stochastic oscillator for signal confirmation (TradingView-style).

Defaults match user chart config: %K length 10, %K smooth 4, %D smooth 4.
Signal analysis uses a dedicated timeframe (default 30m); dashboard overlay uses the same TF series.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal, Sequence

Move = Literal["up", "down", "neutral"]
Side = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class StochasticSignal:
    ok: bool
    move: Move
    side: Side | None
    k: float | None
    d: float | None
    k_prev: float | None
    d_prev: float | None
    timeframe: str
    k_length: int
    k_smooth: int
    d_smooth: int
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _sma(values: list[float | None], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if period < 1:
        return out
    for i in range(period - 1, len(values)):
        window = values[i - period + 1 : i + 1]
        if any(v is None for v in window):
            continue
        out[i] = sum(float(v) for v in window) / float(period)  # type: ignore[arg-type]
    return out


def compute_stochastic_series(
    candles: Sequence[dict[str, Any]],
    *,
    k_length: int = 10,
    k_smooth: int = 4,
    d_smooth: int = 4,
) -> tuple[list[float | None], list[float | None]]:
    """Return (%K, %D) series aligned to candle indexes (None until warm)."""
    n = len(candles)
    raw: list[float | None] = [None] * n
    for i in range(n):
        if i + 1 < int(k_length):
            continue
        hi = -float("inf")
        lo = float("inf")
        for j in range(i - int(k_length) + 1, i + 1):
            h = float(candles[j].get("high") or 0.0)
            l = float(candles[j].get("low") or 0.0)
            if h > hi:
                hi = h
            if l < lo:
                lo = l
        close = float(candles[i].get("close") or 0.0)
        span = hi - lo
        raw[i] = (100.0 * (close - lo) / span) if span > 0 else 50.0
    k = _sma(raw, int(k_smooth))
    d = _sma(k, int(d_smooth))
    return k, d


def summarize_stochastic(
    candles: Sequence[dict[str, Any]],
    *,
    timeframe: str = "30m",
    k_length: int = 10,
    k_smooth: int = 4,
    d_smooth: int = 4,
    wait_for_close: bool = True,
) -> StochasticSignal:
    """Direction from closed-bar %K/%D move (wait-for-close drops forming bar)."""
    notes: list[str] = []
    rows = list(candles)
    if wait_for_close and len(rows) > 1:
        rows = rows[:-1]
        notes.append("wait_for_close")
    k_s, d_s = compute_stochastic_series(
        rows, k_length=k_length, k_smooth=k_smooth, d_smooth=d_smooth
    )
    # Need two valid %K points to judge move
    valid_i = [i for i, v in enumerate(k_s) if v is not None]
    if len(valid_i) < 2:
        return StochasticSignal(
            ok=False,
            move="neutral",
            side=None,
            k=None,
            d=None,
            k_prev=None,
            d_prev=None,
            timeframe=timeframe,
            k_length=int(k_length),
            k_smooth=int(k_smooth),
            d_smooth=int(d_smooth),
            notes=tuple(notes + ["stoch_warming"]),
        )
    i1, i0 = valid_i[-1], valid_i[-2]
    k = float(k_s[i1])  # type: ignore[arg-type]
    k_prev = float(k_s[i0])  # type: ignore[arg-type]
    d = float(d_s[i1]) if d_s[i1] is not None else None
    d_prev = float(d_s[i0]) if d_s[i0] is not None else None

    # Move: %K direction; prefer agreement with %D when available
    if k > k_prev:
        move: Move = "up"
    elif k < k_prev:
        move = "down"
    else:
        move = "neutral"
        notes.append("k_flat")

    if d is not None and d_prev is not None:
        d_up = d > d_prev
        d_dn = d < d_prev
        if move == "up" and d_dn:
            notes.append("d_against_k_up")
        elif move == "down" and d_up:
            notes.append("d_against_k_down")
        elif move == "up" and d_up:
            notes.append("k_d_both_up")
        elif move == "down" and d_dn:
            notes.append("k_d_both_down")

    side: Side | None = "BUY" if move == "up" else ("SELL" if move == "down" else None)
    return StochasticSignal(
        ok=move in {"up", "down"},
        move=move,
        side=side,
        k=k,
        d=d,
        k_prev=k_prev,
        d_prev=d_prev,
        timeframe=timeframe,
        k_length=int(k_length),
        k_smooth=int(k_smooth),
        d_smooth=int(d_smooth),
        notes=tuple(dict.fromkeys(notes)),
    )
