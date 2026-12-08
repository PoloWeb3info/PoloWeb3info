"""TradingView-style Regression Trend channel (linear fit + std-dev bands).

Channel break / arm signals (4h):
- Reg Up line break   → SELL
- Reg Down line break → BUY
- Uptrend: Base breakout up + continue green → BUY (``reg_base_breakout``)
- Downtrend: Base breakout down + continue red → SELL (``reg_base_breakdown``)
- Downtrend: after Base touch, next candle bullish → BUY (``reg_base_touch_buy``)
- Uptrend: after Base touch, next candle bearish → SELL (``reg_base_touch_sell``)
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Literal, Sequence

Bias = Literal["bullish", "bearish", "neutral"]
Source = Literal["close", "hl2", "ohlc4"]
ChannelHit = Literal[
    "reg_down",
    "reg_up",
    "reg_base_breakout",
    "reg_base_breakdown",
    "reg_base_touch_buy",
    "reg_base_touch_sell",
]
ChannelSide = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class RegressionTrend:
    """Regression channel over a bar window (Point1 → Point2)."""

    bias: Bias
    slope: float
    intercept: float
    pearson_r: float
    std_dev: float
    upper_deviation: float
    lower_deviation: float
    use_upper: bool
    use_lower: bool
    source: Source
    start_index: int
    end_index: int
    start_time: int | None
    end_time: int | None
    base_start: float
    base_end: float
    upper_start: float
    upper_end: float
    lower_start: float
    lower_end: float
    last_base: float
    last_upper: float
    last_lower: float
    last_price: float
    extend_lines: bool = True
    notes: tuple[str, ...] = ()
    # Channel-hit upgrade
    slope_bias: Bias = "neutral"
    channel_hit: ChannelHit | None = None
    channel_signal: ChannelSide | None = None
    signal_counts: dict[str, int] = field(default_factory=dict)
    recent_hits: tuple[dict[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def chart_lines(self, *, times: Sequence[int] | None = None) -> dict[str, list[dict[str, float | int]]]:
        """Series points for Lightweight Charts (base / up / down)."""
        if times and len(times) >= 2:
            t0, t1 = int(times[0]), int(times[-1])
        else:
            t0 = int(self.start_time or 0)
            t1 = int(self.end_time or 1)
        out = {
            "base": [
                {"time": t0, "value": float(self.base_start)},
                {"time": t1, "value": float(self.base_end)},
            ],
        }
        if self.use_upper:
            out["up"] = [
                {"time": t0, "value": float(self.upper_start)},
                {"time": t1, "value": float(self.upper_end)},
            ]
        if self.use_lower:
            out["down"] = [
                {"time": t0, "value": float(self.lower_start)},
                {"time": t1, "value": float(self.lower_end)},
            ]
        return out


def _empty_counts() -> dict[str, int]:
    return {
        "buy": 0,
        "sell": 0,
        "reg_down": 0,
        "reg_up": 0,
        "reg_base_breakout": 0,
        "reg_base_breakdown": 0,
        "reg_base_touch_buy": 0,
        "reg_base_touch_sell": 0,
    }


def _source_price(row: Any, source: Source) -> float:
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
    if source == "hl2":
        return (h + l) / 2.0
    if source == "ohlc4":
        return (o + h + l + c) / 4.0
    return c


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


def _band_at(intercept: float, slope: float, x: float, std: float, *, upper_dev: float, lower_dev: float) -> tuple[float, float, float]:
    base = intercept + slope * x
    return base, base + upper_dev * std, base - lower_dev * std


def _strong_one_candle(*, open_: float, high: float, low: float, close: float, min_break: float) -> bool:
    """True when the bar body is decisive (not a doji / weak wick poke)."""
    rng = max(high - low, 1e-12)
    body = abs(close - open_)
    # Majority body + body at least as large as the channel min-break distance
    return body >= max(min_break, rng * 0.55)


def _spans_base(high: float, low: float, base: float, touch_eps: float) -> bool:
    return low <= base + touch_eps and high >= base - touch_eps


def _classify_bar_hit(
    *,
    open_: float,
    high: float,
    low: float,
    close: float,
    prev_open: float | None,
    prev_high: float | None,
    prev_low: float | None,
    prev_close: float | None,
    base: float,
    upper: float,
    lower: float,
    use_upper: bool,
    use_lower: bool,
    touch_eps: float,
    trend_bias: Bias = "neutral",
) -> tuple[ChannelHit | None, ChannelSide | None]:
    """Map one bar to channel break / base arm + side.

    Priority: extreme band breaks → trend-gated strong Base BO/BD →
    Base-touch then next-candle color (trend-gated). Up/Down breaks win first.
    """
    if prev_close is None:
        return None, None

    band_half = max(abs(upper - base), abs(base - lower), touch_eps)
    min_break = max(touch_eps, band_half * 0.12)
    bullish = close > open_
    bearish = close < open_

    # Reg Up line BREAK (close crosses above upper) → SELL
    if (
        use_upper
        and prev_close <= upper + touch_eps
        and close >= upper + min_break
    ):
        return "reg_up", "SELL"
    # Reg Down line BREAK (close crosses below lower) → BUY
    if (
        use_lower
        and prev_close >= lower - touch_eps
        and close <= lower - min_break
    ):
        return "reg_down", "BUY"

    spans_base = _spans_base(high, low, base, touch_eps)
    prev_touched = (
        prev_high is not None
        and prev_low is not None
        and _spans_base(prev_high, prev_low, base, touch_eps)
    )

    # Trend-gated strong Base breakout / breakdown (decisive body + continue color)
    if spans_base and _strong_one_candle(
        open_=open_, high=high, low=low, close=close, min_break=min_break
    ):
        started_below = open_ <= base + touch_eps or prev_close <= base + touch_eps
        started_above = open_ >= base - touch_eps or prev_close >= base - touch_eps
        # Uptrend: Base breakout up + continue green → BUY
        if (
            trend_bias == "bullish"
            and bullish
            and started_below
            and close >= base + min_break
        ):
            return "reg_base_breakout", "BUY"
        # Downtrend: Base breakout down + continue red → SELL
        if (
            trend_bias == "bearish"
            and bearish
            and started_above
            and close <= base - min_break
        ):
            return "reg_base_breakdown", "SELL"

    # After Base touch on prior bar, next candle color arms (softer than BO/BD)
    if prev_touched:
        # Downtrend: next candle bullish → BUY
        if trend_bias == "bearish" and bullish:
            return "reg_base_touch_buy", "BUY"
        # Uptrend: next candle bearish → SELL
        if trend_bias == "bullish" and bearish:
            return "reg_base_touch_sell", "SELL"

    return None, None


def compute_regression_trend(
    candles: Iterable[Any],
    *,
    lookback: int = 40,
    upper_deviation: float = 2.0,
    lower_deviation: float = 2.0,
    use_upper: bool = True,
    use_lower: bool = True,
    source: Source = "close",
    min_pearson_abs: float = 0.25,
    extend_lines: bool = True,
    hit_lookback: int = 3,
    touch_pct: float = 0.0005,
) -> RegressionTrend:
    """Fit y = a + b*x on the last ``lookback`` bars + channel-hit signals."""
    rows = list(candles)
    empty = _empty_counts()
    if len(rows) < 5:
        return RegressionTrend(
            bias="neutral",
            slope=0.0,
            intercept=0.0,
            pearson_r=0.0,
            std_dev=0.0,
            upper_deviation=float(upper_deviation),
            lower_deviation=float(lower_deviation),
            use_upper=use_upper,
            use_lower=use_lower,
            source=source,
            start_index=0,
            end_index=max(0, len(rows) - 1),
            start_time=None,
            end_time=None,
            base_start=0.0,
            base_end=0.0,
            upper_start=0.0,
            upper_end=0.0,
            lower_start=0.0,
            lower_end=0.0,
            last_base=0.0,
            last_upper=0.0,
            last_lower=0.0,
            last_price=0.0,
            extend_lines=extend_lines,
            notes=("insufficient_bars",),
            slope_bias="neutral",
            channel_hit=None,
            channel_signal=None,
            signal_counts=empty,
            recent_hits=(),
        )

    n_win = min(int(lookback), len(rows))
    start_i = len(rows) - n_win
    end_i = len(rows) - 1
    window = rows[start_i:]
    ys = [_source_price(r, source) for r in window]
    xs = list(range(n_win))
    n = float(n_win)
    mean_x = (n - 1.0) / 2.0
    mean_y = sum(ys) / n
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = (cov / var_x) if var_x > 0 else 0.0
    intercept = mean_y - slope * mean_x
    denom = math.sqrt(max(var_x, 0.0) * max(var_y, 0.0))
    pearson = (cov / denom) if denom > 0 else 0.0

    fitted = [intercept + slope * x for x in xs]
    resid = [y - f for y, f in zip(ys, fitted)]
    std = math.sqrt(sum(r * r for r in resid) / n) if n > 0 else 0.0
    # Floor channel width so near-perfect fits still have tradeable bands
    eff_std = max(float(std), abs(float(mean_y)) * 0.002, 1e-8)

    base0 = intercept
    base1 = intercept + slope * (n_win - 1)
    up0 = base0 + float(upper_deviation) * eff_std
    up1 = base1 + float(upper_deviation) * eff_std
    dn0 = base0 - float(lower_deviation) * eff_std
    dn1 = base1 - float(lower_deviation) * eff_std

    last_price = ys[-1]
    notes: list[str] = []
    if abs(pearson) < float(min_pearson_abs):
        slope_bias: Bias = "neutral"
        notes.append("pearson_too_weak")
    elif slope > 0 and last_price >= base1:
        slope_bias = "bullish"
    elif slope < 0 and last_price <= base1:
        slope_bias = "bearish"
    elif slope > 0:
        slope_bias = "bullish"
        notes.append("price_below_rising_base")
    elif slope < 0:
        slope_bias = "bearish"
        notes.append("price_above_falling_base")
    else:
        slope_bias = "neutral"
        notes.append("flat_slope")

    # --- Channel hit scan across window ---
    counts = _empty_counts()
    hits: list[dict[str, Any]] = []
    prev_open: float | None = None
    prev_high: float | None = None
    prev_low: float | None = None
    prev_close: float | None = None
    for i, row in enumerate(window):
        _o, high, low, close = _ohlc(row)
        base_i, up_i, dn_i = _band_at(
            intercept,
            slope,
            float(i),
            eff_std,
            upper_dev=float(upper_deviation),
            lower_dev=float(lower_deviation),
        )
        touch_eps = max(abs(base_i) * float(touch_pct), eff_std * 0.05, 1e-9)
        hit, side = _classify_bar_hit(
            open_=_o,
            high=high,
            low=low,
            close=close,
            prev_open=prev_open,
            prev_high=prev_high,
            prev_low=prev_low,
            prev_close=prev_close,
            base=base_i,
            upper=up_i,
            lower=dn_i,
            use_upper=use_upper,
            use_lower=use_lower,
            touch_eps=touch_eps,
            trend_bias=slope_bias,
        )
        if hit and side:
            counts[hit] = int(counts.get(hit, 0)) + 1
            if side == "BUY":
                counts["buy"] += 1
            else:
                counts["sell"] += 1
            hits.append(
                {
                    "index": start_i + i,
                    "time": _open_time(row),
                    "hit": hit,
                    "signal": side,
                    "base": round(base_i, 8),
                    "upper": round(up_i, 8),
                    "lower": round(dn_i, 8),
                    "close": round(close, 8),
                }
            )
        prev_open, prev_high, prev_low, prev_close = _o, high, low, close

    # Active signal = newest hit within hit_lookback bars (else none → neutral)
    active_hit: ChannelHit | None = None
    active_side: ChannelSide | None = None
    recent_n = max(1, int(hit_lookback))
    cutoff_i = start_i + max(0, n_win - recent_n)
    for h in reversed(hits):
        if int(h["index"]) >= cutoff_i:
            active_hit = h["hit"]  # type: ignore[assignment]
            active_side = h["signal"]  # type: ignore[assignment]
            break

    if active_side == "BUY":
        bias: Bias = "bullish"
        notes.append(f"channel_hit:{active_hit}")
    elif active_side == "SELL":
        bias = "bearish"
        notes.append(f"channel_hit:{active_hit}")
    else:
        # No fresh band/base hit — fall back to slope bias so MTF+BOS+CHoCH can still align
        notes.append("no_recent_channel_hit")
        bias = slope_bias
        if slope_bias != "neutral":
            notes.append(f"slope_bias_fallback:{slope_bias}")

    if use_upper and last_price >= up1:
        notes.append("at_upper_band")
    if use_lower and last_price <= dn1:
        notes.append("at_lower_band")

    return RegressionTrend(
        bias=bias,
        slope=float(slope),
        intercept=float(intercept),
        pearson_r=float(pearson),
        std_dev=float(std),
        upper_deviation=float(upper_deviation),
        lower_deviation=float(lower_deviation),
        use_upper=use_upper,
        use_lower=use_lower,
        source=source,
        start_index=start_i,
        end_index=end_i,
        start_time=_open_time(window[0]),
        end_time=_open_time(window[-1]),
        base_start=float(base0),
        base_end=float(base1),
        upper_start=float(up0),
        upper_end=float(up1),
        lower_start=float(dn0),
        lower_end=float(dn1),
        last_base=float(base1),
        last_upper=float(up1),
        last_lower=float(dn1),
        last_price=float(last_price),
        extend_lines=extend_lines,
        notes=tuple(dict.fromkeys(notes)),
        slope_bias=slope_bias,
        channel_hit=active_hit,
        channel_signal=active_side,
        signal_counts=counts,
        recent_hits=tuple(hits[-12:]),
    )


def zone_confirms_side(
    trend: RegressionTrend | None,
    side: ChannelSide,
    *,
    price: float | None = None,
) -> bool:
    """1h zone-only confirm (no Up/Down/Base touch/break required).

    Expanded whole-side-of-Base rule:
    - 4h BUY  → 1h price **below Base** (Base–Down band OR below Down), px <= base
    - 4h SELL → 1h price **above Base** (Base–Up band OR above Up), px >= base
    Exact Base counts for either armed side.
    """
    if trend is None or side not in {"BUY", "SELL"}:
        return False
    px = float(price if price is not None else trend.last_price)
    base = float(trend.last_base)
    if not math.isfinite(px) or not math.isfinite(base) or px <= 0 or base <= 0:
        return False
    if side == "BUY":
        return px <= base
    return px >= base


def evaluate_regression_zone(
    trend: RegressionTrend | None,
    side: ChannelSide,
    *,
    price: float | None = None,
) -> bool:
    """Alias for zone_confirms_side (expanded below/above Base rule)."""
    return zone_confirms_side(trend, side, price=price)


def zone_confirm_label(side: ChannelSide | None) -> str:
    if side == "BUY":
        return "zone_below_base"
    if side == "SELL":
        return "zone_above_base"
    return "zone_none"


def align_regression_timeframes(
    *trends: RegressionTrend | None,
) -> tuple[Bias, ChannelSide | None, ChannelHit | None, tuple[str, ...]]:
    """Merge 1h/2h/4h regression — all present TFs must be clear and same bias."""
    notes: list[str] = []
    clear: list[Bias] = []
    for i, t in enumerate(trends):
        if t is None:
            notes.append(f"tf{i}:missing")
            continue
        notes.append(f"tf{i}:{t.bias}:{t.channel_hit or 'no_hit'}")
        if t.bias not in {"bullish", "bearish"}:
            return "neutral", None, None, tuple(notes + ["regression_htf_neutral"])
        clear.append(t.bias)  # type: ignore[arg-type]
    if len(clear) < 2:
        return "neutral", None, None, tuple(notes + ["regression_htf_neutral"])
    if len(set(clear)) > 1:
        return "neutral", None, None, tuple(notes + ["regression_htf_conflict"])
    bias: Bias = clear[0]
    want_side: ChannelSide = "BUY" if bias == "bullish" else "SELL"
    hit: ChannelHit | None = None
    side: ChannelSide | None = None
    for t in reversed([x for x in trends if x is not None]):
        if t.channel_signal == want_side and t.channel_hit:
            hit = t.channel_hit
            side = t.channel_signal
            break
    if side is None:
        notes.append("regression_htf_bias_only")
    return bias, side, hit, tuple(dict.fromkeys(notes))
