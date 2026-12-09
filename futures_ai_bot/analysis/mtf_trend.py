"""Dual MTF trend filter for scalping: sticky market-structure bias.

Best-practice (structure > EMA flip):
- Uptrend = HH then HL; stays bullish until a *strong* close breaks the
  last swing low (BOS) — small EMA dips do NOT flip the trend.
- Downtrend = LL then LH; stays bearish until a strong close breaks the
  last swing high.
- Place gate: BUY needs 15m ∧ 30m bullish; SELL needs both bearish.

EMA50 series stays available for chart overlay only (optional legacy mode).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from futures_ai_bot.analysis.breakout_retest import _label_highs_lows, ema_last

Side = Literal["BUY", "SELL"]
Bias = Literal["bullish", "bearish", "neutral"]
TrendMode = Literal["structure", "ema"]


@dataclass(frozen=True)
class TfTrend:
    bias: Bias
    close: float | None
    ema: float | None
    ema_slope: float | None
    timeframe: str
    ok: bool
    reason: str
    mode: str = "structure"
    guard: float | None = None
    structure: str | None = None
    last_high_label: str | None = None
    last_low_label: str | None = None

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
    """Legacy single-TF EMA trend (noisy — kept for mode=ema rollback)."""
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
            mode="ema",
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
            mode="ema",
        )
    slope = float(ema_now) - float(ema_prev)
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
        mode="ema",
    )


def tf_structure_trend(
    candles: list[dict[str, Any]] | None,
    *,
    timeframe: str,
    pivot_n: int = 3,
    min_break_pct: float = 0.15,
    ema_len: int = 50,
) -> TfTrend:
    """Sticky HH/HL · LL/LH trend — flips only on strong swing break (BOS).

    - Bullish after confirmed HH then HL; stays until close breaks last swing
      low by ``min_break_pct`` (default 0.15%).
    - Bearish after confirmed LL then LH; stays until close breaks last swing
      high by the same margin.
    Soft EMA dips / flat slope do not change bias (scalping anti-whipsaw).
    """
    closed = _closed_rows(candles)
    n = max(2, int(pivot_n))
    break_pct = max(0.0, float(min_break_pct)) / 100.0
    if len(closed) < n * 4 + 5:
        return TfTrend(
            bias="neutral",
            close=None,
            ema=None,
            ema_slope=None,
            timeframe=timeframe,
            ok=False,
            reason="structure_data_short",
            mode="structure",
        )

    highs_l, lows_l = _label_highs_lows(candles, n=n)
    events = sorted(
        [(i, "H", float(p), lab) for i, p, lab in highs_l]
        + [(i, "L", float(p), lab) for i, p, lab in lows_l],
        key=lambda x: x[0],
    )
    if len(highs_l) < 2 or len(lows_l) < 2:
        last = float(closed[-1].get("close") or 0) if closed else 0.0
        return TfTrend(
            bias="neutral",
            close=round(last, 10) if last > 0 else None,
            ema=None,
            ema_slope=None,
            timeframe=timeframe,
            ok=False,
            reason="structure_pivots_short",
            mode="structure",
        )

    bias: Bias = "neutral"
    guard: float | None = None
    structure: str | None = None
    last_high: float | None = None
    last_low: float | None = None
    last_high_lab: str | None = None
    last_low_lab: str | None = None
    ev_i = 0

    for bar_i, bar in enumerate(closed):
        while ev_i < len(events) and events[ev_i][0] == bar_i:
            _, kind, price, lab = events[ev_i]
            if kind == "H":
                last_high = price
                last_high_lab = lab
                # LL → LH establishes / refreshes downtrend
                if last_low_lab == "LL" and lab == "LH":
                    bias = "bearish"
                    guard = price
                    structure = "LL_LH"
                elif bias == "bearish" and lab == "LH" and price > 0:
                    # tighten bear guard on newer lower high
                    guard = price
                    structure = structure or "LL_LH"
            else:
                last_low = price
                last_low_lab = lab
                # HH → HL establishes / refreshes uptrend
                if last_high_lab == "HH" and lab == "HL":
                    bias = "bullish"
                    guard = price
                    structure = "HH_HL"
                elif bias == "bullish" and lab == "HL" and price > 0:
                    guard = price
                    structure = structure or "HH_HL"
            ev_i += 1

        close = float(bar.get("close") or 0)
        if close <= 0 or guard is None:
            continue
        # Strong opposing close through swing = trend change (not a soft EMA dip)
        if bias == "bullish" and close < guard * (1.0 - break_pct):
            bias = "bearish"
            guard = last_high
            structure = "BOS_down"
        elif bias == "bearish" and close > guard * (1.0 + break_pct):
            bias = "bullish"
            guard = last_low
            structure = "BOS_up"

    closes = [float(c.get("close") or 0) for c in closed if float(c.get("close") or 0) > 0]
    last = closes[-1] if closes else 0.0
    ema_now = ema_last(closes, max(10, int(ema_len))) if len(closes) >= max(10, int(ema_len)) else None
    if bias == "bullish":
        reason = "structure_trend_bull"
    elif bias == "bearish":
        reason = "structure_trend_bear"
    else:
        reason = "structure_trend_neutral"

    return TfTrend(
        bias=bias,
        close=round(last, 10) if last > 0 else None,
        ema=round(float(ema_now), 10) if ema_now is not None else None,
        ema_slope=None,
        timeframe=timeframe,
        ok=bias in {"bullish", "bearish"},
        reason=reason,
        mode="structure",
        guard=round(float(guard), 10) if guard is not None else None,
        structure=structure,
        last_high_label=last_high_lab,
        last_low_label=last_low_lab,
    )


def tf_trend(
    candles: list[dict[str, Any]] | None,
    *,
    timeframe: str,
    mode: TrendMode | str = "structure",
    ema_len: int = 50,
    slope_bars: int = 5,
    pivot_n: int = 3,
    min_break_pct: float = 0.15,
) -> TfTrend:
    """Dispatch trend engine (default: sticky structure for scalping)."""
    if str(mode or "structure").strip().lower() == "ema":
        return tf_ema_trend(
            candles, timeframe=timeframe, ema_len=ema_len, slope_bars=slope_bars
        )
    return tf_structure_trend(
        candles,
        timeframe=timeframe,
        pivot_n=pivot_n,
        min_break_pct=min_break_pct,
        ema_len=ema_len,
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
    mode: TrendMode | str = "structure",
    pivot_n: int = 3,
    min_break_pct: float = 0.15,
) -> MtfTrendGate:
    """AND-gate: both TFs must match trade side (counter-trend → no place)."""
    a = tf_trend(
        candles_a,
        timeframe=tf_a,
        mode=mode,
        ema_len=ema_len,
        slope_bars=slope_bars,
        pivot_n=pivot_n,
        min_break_pct=min_break_pct,
    )
    b = tf_trend(
        candles_b,
        timeframe=tf_b,
        mode=mode,
        ema_len=ema_len,
        slope_bars=slope_bars,
        pivot_n=pivot_n,
        min_break_pct=min_break_pct,
    )
    need: Bias = "bullish" if side == "BUY" else "bearish"
    mode_s = str(mode or "structure")
    notes = (
        f"{tf_a}={a.bias}",
        f"{tf_b}={b.bias}",
        f"need={need}",
        f"mode={mode_s}",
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
            notes=notes + ("with_trend", "sticky_structure" if mode_s != "ema" else "ema_mode"),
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
