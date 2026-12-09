"""Dual MTF trend filter (popular + safe): 15m ∧ 30m EMA trend.

Place with trend only:
- BUY  → both TFs bullish (close > EMA and EMA rising)
- SELL → both TFs bearish (close < EMA and EMA falling)
Counter-trend signals stay armed but do not place.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from futures_ai_bot.analysis.breakout_retest import ema_last

Side = Literal["BUY", "SELL"]
Bias = Literal["bullish", "bearish", "neutral"]


@dataclass(frozen=True)
class TfTrend:
    bias: Bias
    close: float | None
    ema: float | None
    ema_slope: float | None
    timeframe: str
    ok: bool
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MtfTrendGate:
    ok: bool
    side: Side | None
    reason: str
    tf_a: TfTrend | None = None
    tf_b: TfTrend | None = None
    rejects: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "side": self.side,
            "reason": self.reason,
            "rejects": list(self.rejects),
            "notes": list(self.notes),
            "tf_a": self.tf_a.as_dict() if self.tf_a else None,
            "tf_b": self.tf_b.as_dict() if self.tf_b else None,
        }


def _closed_rows(candles: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not candles:
        return []
    return candles[:-1] if len(candles) > 1 else list(candles)


def _closed_closes(candles: list[dict[str, Any]] | None) -> list[float]:
    rows = _closed_rows(candles)
    return [float(c.get("close") or 0) for c in rows if float(c.get("close") or 0) > 0]


def ema_series_points(
    candles: list[dict[str, Any]] | None,
    *,
    ema_len: int = 50,
) -> list[dict[str, float | int]]:
    """Closed-bar EMA polyline for chart overlay ``[{time, value}, ...]``."""
    from futures_ai_bot.analysis.breakout_retest import _t_sec

    length = max(10, int(ema_len))
    rows = _closed_rows(candles)
    closes: list[float] = []
    times: list[int] = []
    for c in rows:
        px = float(c.get("close") or 0)
        if px <= 0:
            continue
        closes.append(px)
        times.append(_t_sec(c.get("open_time")))
    if len(closes) < length:
        return []
    k = 2.0 / (length + 1)
    ema = sum(closes[:length]) / float(length)
    out: list[dict[str, float | int]] = [{"time": times[length - 1], "value": round(ema, 10)}]
    for i in range(length, len(closes)):
        ema = closes[i] * k + ema * (1.0 - k)
        out.append({"time": times[i], "value": round(float(ema), 10)})
    return out


def tf_ema_trend(
    candles: list[dict[str, Any]] | None,
    *,
    timeframe: str,
    ema_len: int = 50,
    slope_bars: int = 5,
) -> TfTrend:
    """Single-TF EMA trend: price vs EMA + EMA slope (closed bars only)."""
    length = max(10, int(ema_len))
    slope_n = max(2, int(slope_bars))
    closes = _closed_closes(candles)
    need = length + slope_n + 1
    if len(closes) < need:
        return TfTrend(
            bias="neutral",
            close=None,
            ema=None,
            ema_slope=None,
            timeframe=timeframe,
            ok=False,
            reason="trend_data_short",
        )
    ema_now = ema_last(closes, length)
    ema_prev = ema_last(closes[:-slope_n], length)
    last = closes[-1]
    if ema_now is None or ema_prev is None or last <= 0:
        return TfTrend(
            bias="neutral",
            close=last if last > 0 else None,
            ema=ema_now,
            ema_slope=None,
            timeframe=timeframe,
            ok=False,
            reason="trend_ema_unavailable",
        )
    slope = float(ema_now) - float(ema_prev)
    # Full trend: price on correct side of EMA AND EMA sloping that way
    if last > float(ema_now) and slope > 0:
        bias: Bias = "bullish"
        reason = "ema_trend_bull"
    elif last < float(ema_now) and slope < 0:
        bias = "bearish"
        reason = "ema_trend_bear"
    else:
        bias = "neutral"
        reason = "ema_trend_flat_or_mixed"
    return TfTrend(
        bias=bias,
        close=round(last, 10),
        ema=round(float(ema_now), 10),
        ema_slope=round(slope, 10),
        timeframe=timeframe,
        ok=bias in {"bullish", "bearish"},
        reason=reason,
    )


def mtf_trend_allows(
    side: Side,
    *,
    candles_a: list[dict[str, Any]] | None,
    candles_b: list[dict[str, Any]] | None,
    tf_a: str = "15m",
    tf_b: str = "30m",
    ema_len: int = 50,
    slope_bars: int = 5,
) -> MtfTrendGate:
    """AND-gate: both TFs must match trade side (counter-trend → no place)."""
    a = tf_ema_trend(candles_a, timeframe=tf_a, ema_len=ema_len, slope_bars=slope_bars)
    b = tf_ema_trend(candles_b, timeframe=tf_b, ema_len=ema_len, slope_bars=slope_bars)
    need: Bias = "bullish" if side == "BUY" else "bearish"
    notes = (
        f"{tf_a}={a.bias}",
        f"{tf_b}={b.bias}",
        f"need={need}",
        f"ema={int(ema_len)}",
        "mtf_trend_gate",
    )
    if a.bias == need and b.bias == need:
        return MtfTrendGate(
            ok=True,
            side=side,
            reason="mtf_trend_aligned",
            tf_a=a,
            tf_b=b,
            notes=notes + ("with_trend",),
        )
    if a.bias == "neutral" or b.bias == "neutral":
        return MtfTrendGate(
            ok=False,
            side=side,
            reason="mtf_trend_unclear",
            tf_a=a,
            tf_b=b,
            rejects=("mtf_trend_unclear", "need_15m_30m_trend"),
            notes=notes + ("wait_clear_trend",),
        )
    return MtfTrendGate(
        ok=False,
        side=side,
        reason="mtf_trend_against",
        tf_a=a,
        tf_b=b,
        rejects=("mtf_trend_against", "no_counter_trend_place", f"{tf_a}={a.bias}", f"{tf_b}={b.bias}"),
        notes=notes + ("counter_trend_block",),
    )
