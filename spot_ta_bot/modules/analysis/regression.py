"""Automatic regression trendline + channel (PRD §2 #3)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class RegressionConfig:
    lookback: int = 50
    channel_std: float = 2.0


def _linreg(ys: list[float]) -> tuple[float, float, float]:
    """Return slope, intercept, residual std."""
    n = len(ys)
    if n < 3:
        return 0.0, ys[-1] if ys else 0.0, 0.0
    xs = list(range(n))
    mean_x = (n - 1) / 2.0
    mean_y = sum(ys) / n
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    den = sum((x - mean_x) ** 2 for x in xs) or 1.0
    slope = num / den
    intercept = mean_y - slope * mean_x
    residuals = [y - (slope * x + intercept) for x, y in zip(xs, ys)]
    var = sum(r * r for r in residuals) / n
    return slope, intercept, var**0.5


def compute_regression(candles: list[dict[str, float]], cfg: RegressionConfig) -> dict[str, Any]:
    if len(candles) < max(10, cfg.lookback // 2):
        return {"ready": False, "reason": "insufficient_candles"}
    window = candles[-cfg.lookback :]
    closes = [c["close"] for c in window]
    slope, intercept, resid_std = _linreg(closes)
    n = len(closes)
    # endpoints of trendline
    y0 = intercept
    y1 = slope * (n - 1) + intercept
    upper0 = y0 + cfg.channel_std * resid_std
    upper1 = y1 + cfg.channel_std * resid_std
    lower0 = y0 - cfg.channel_std * resid_std
    lower1 = y1 - cfg.channel_std * resid_std
    last = closes[-1]
    # position inside channel: -1 lower, 0 mid, +1 upper
    half = (cfg.channel_std * resid_std) or 1e-12
    pos = (last - y1) / half
    trend = "up" if slope > 0 else "down" if slope < 0 else "flat"
    return {
        "ready": True,
        "lookback": n,
        "slope": slope,
        "slope_bps_per_bar": slope / last * 10_000 if last else 0.0,
        "trend": trend,
        "trendline": {"start": y0, "end": y1},
        "channel": {
            "upper_start": upper0,
            "upper_end": upper1,
            "lower_start": lower0,
            "lower_end": lower1,
            "std": resid_std,
            "std_mult": cfg.channel_std,
        },
        "price": last,
        "channel_position": pos,  # -1..+1 typical
        "near_lower": pos <= -0.7,
        "near_upper": pos >= 0.7,
    }
