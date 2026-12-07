"""TradingView-style Regression Trend channel (linear fit + std-dev bands)."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Iterable, Literal, Sequence

Bias = Literal["bullish", "bearish", "neutral"]
Source = Literal["close", "hl2", "ohlc4"]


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


def _open_time(row: Any) -> int | None:
    if isinstance(row, dict):
        v = row.get("open_time") or row.get("time")
    else:
        v = getattr(row, "open_time", None)
    return int(v) if v is not None else None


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
) -> RegressionTrend:
    """Fit y = a + b*x on the last ``lookback`` bars (TradingView Regression Trend)."""
    rows = list(candles)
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

    base0 = intercept
    base1 = intercept + slope * (n_win - 1)
    up0 = base0 + float(upper_deviation) * std
    up1 = base1 + float(upper_deviation) * std
    dn0 = base0 - float(lower_deviation) * std
    dn1 = base1 - float(lower_deviation) * std

    last_price = ys[-1]
    notes: list[str] = []
    if abs(pearson) < float(min_pearson_abs):
        bias: Bias = "neutral"
        notes.append("pearson_too_weak")
    elif slope > 0 and last_price >= base1:
        bias = "bullish"
    elif slope < 0 and last_price <= base1:
        bias = "bearish"
    elif slope > 0:
        bias = "bullish"
        notes.append("price_below_rising_base")
    elif slope < 0:
        bias = "bearish"
        notes.append("price_above_falling_base")
    else:
        bias = "neutral"
        notes.append("flat_slope")

    # Extreme band touch note (mean-reversion context; not a flip by itself)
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
    )
