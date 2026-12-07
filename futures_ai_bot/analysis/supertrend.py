"""SuperTrend levels + touch signals (pairs with regression channel analysis)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Literal, Sequence

Bias = Literal["bullish", "bearish", "neutral"]
Side = Literal["BUY", "SELL"]
TouchKind = Literal["st_support", "st_resistance"]


@dataclass(frozen=True)
class SuperTrendResult:
    bias: Bias
    period: int
    multiplier: float
    last_value: float
    last_price: float
    touch: TouchKind | None = None
    signal: Side | None = None
    signal_counts: dict[str, int] = field(default_factory=dict)
    series: tuple[dict[str, Any], ...] = ()
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def chart_line(self, *, times: Sequence[int] | None = None) -> list[dict[str, float | int]]:
        """Lightweight Charts points for the active SuperTrend line."""
        out: list[dict[str, float | int]] = []
        for i, row in enumerate(self.series):
            if times and i < len(times):
                t = int(times[i])
            else:
                t = int(row.get("time") or 0)
            if t <= 0:
                continue
            out.append({"time": t, "value": float(row["value"])})
        return out


def _ohlc(row: Any) -> tuple[float, float, float, float]:
    if isinstance(row, dict):
        o = float(row.get("open") or row.get("o") or 0.0)
        h = float(row.get("high") or row.get("h") or 0.0)
        l = float(row.get("low") or row.get("l") or 0.0)
        c = float(row.get("close") or row.get("c") or 0.0)
    else:
        o = float(getattr(row, "open", 0.0))
        h = float(getattr(row, "high", 0.0))
        l = float(getattr(row, "low", 0.0))
        c = float(getattr(row, "close", 0.0))
    return o, h, l, c


def _open_time(row: Any) -> int | None:
    if isinstance(row, dict):
        v = row.get("open_time") or row.get("time")
    else:
        v = getattr(row, "open_time", None)
    return int(v) if v is not None else None


def _rma(values: list[float], period: int) -> list[float]:
    """Wilder RMA (TradingView-style ATR smoother)."""
    n = len(values)
    out = [0.0] * n
    if n == 0 or period < 1:
        return out
    if n < period:
        # warm with expanding mean
        run = 0.0
        for i, v in enumerate(values):
            run += v
            out[i] = run / float(i + 1)
        return out
    seed = sum(values[:period]) / float(period)
    out[period - 1] = seed
    alpha = 1.0 / float(period)
    prev = seed
    for i in range(period, n):
        prev = prev + alpha * (values[i] - prev)
        out[i] = prev
    # fill early bars for continuity
    for i in range(period - 1):
        out[i] = out[period - 1]
    return out


def compute_supertrend(
    candles: Iterable[Any],
    *,
    period: int = 10,
    multiplier: float = 3.0,
    hit_lookback: int = 3,
    touch_pct: float = 0.0008,
) -> SuperTrendResult:
    """Compute SuperTrend and classify recent support/resistance touches."""
    rows = list(candles)
    empty = {"buy": 0, "sell": 0, "st_support": 0, "st_resistance": 0}
    if len(rows) < max(5, int(period) + 2):
        return SuperTrendResult(
            bias="neutral",
            period=int(period),
            multiplier=float(multiplier),
            last_value=0.0,
            last_price=0.0,
            signal_counts=empty,
            notes=("insufficient_bars",),
        )

    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    times: list[int | None] = []
    for r in rows:
        _o, h, l, c = _ohlc(r)
        highs.append(h)
        lows.append(l)
        closes.append(c)
        times.append(_open_time(r))

    trs: list[float] = [highs[0] - lows[0]]
    for i in range(1, len(rows)):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    atr = _rma(trs, int(period))

    final_ub: list[float] = [0.0] * len(rows)
    final_lb: list[float] = [0.0] * len(rows)
    trend: list[int] = [1] * len(rows)
    st_vals: list[float] = [0.0] * len(rows)

    for i in range(len(rows)):
        hl2 = (highs[i] + lows[i]) / 2.0
        basic_ub = hl2 + float(multiplier) * atr[i]
        basic_lb = hl2 - float(multiplier) * atr[i]
        if i == 0:
            final_ub[i] = basic_ub
            final_lb[i] = basic_lb
            trend[i] = 1 if closes[i] >= hl2 else -1
        else:
            final_ub[i] = (
                basic_ub if (basic_ub < final_ub[i - 1] or closes[i - 1] > final_ub[i - 1]) else final_ub[i - 1]
            )
            final_lb[i] = (
                basic_lb if (basic_lb > final_lb[i - 1] or closes[i - 1] < final_lb[i - 1]) else final_lb[i - 1]
            )
            if closes[i] > final_ub[i - 1]:
                trend[i] = 1
            elif closes[i] < final_lb[i - 1]:
                trend[i] = -1
            else:
                trend[i] = trend[i - 1]
        st_vals[i] = final_lb[i] if trend[i] == 1 else final_ub[i]

    counts = dict(empty)
    hits: list[dict[str, Any]] = []
    series: list[dict[str, Any]] = []
    for i in range(len(rows)):
        st = float(st_vals[i])
        t = times[i]
        series.append(
            {
                "time": int(t) if t is not None else i,
                "value": st,
                "trend": "bullish" if trend[i] == 1 else "bearish",
            }
        )
        eps = max(abs(st) * float(touch_pct), atr[i] * 0.05, 1e-9)
        touch: TouchKind | None = None
        side: Side | None = None
        if trend[i] == 1 and lows[i] <= st + eps and closes[i] >= st - eps:
            touch, side = "st_support", "BUY"
        elif trend[i] == -1 and highs[i] >= st - eps and closes[i] <= st + eps:
            touch, side = "st_resistance", "SELL"
        if touch and side:
            counts[touch] = int(counts.get(touch, 0)) + 1
            if side == "BUY":
                counts["buy"] += 1
            else:
                counts["sell"] += 1
            hits.append(
                {
                    "index": i,
                    "time": t,
                    "touch": touch,
                    "signal": side,
                    "value": round(st, 8),
                    "close": round(closes[i], 8),
                }
            )

    active_touch: TouchKind | None = None
    active_side: Side | None = None
    cutoff = max(0, len(rows) - max(1, int(hit_lookback)))
    for h in reversed(hits):
        if int(h["index"]) >= cutoff:
            active_touch = h["touch"]  # type: ignore[assignment]
            active_side = h["signal"]  # type: ignore[assignment]
            break

    last_trend = trend[-1]
    bias: Bias = "bullish" if last_trend == 1 else "bearish"
    notes: list[str] = [f"st_trend:{bias}"]
    if active_side:
        notes.append(f"st_touch:{active_touch}")
    else:
        notes.append("no_recent_st_touch")

    return SuperTrendResult(
        bias=bias,
        period=int(period),
        multiplier=float(multiplier),
        last_value=float(st_vals[-1]),
        last_price=float(closes[-1]),
        touch=active_touch,
        signal=active_side,
        signal_counts=counts,
        series=tuple(series[-80:]),
        notes=tuple(dict.fromkeys(notes)),
    )
