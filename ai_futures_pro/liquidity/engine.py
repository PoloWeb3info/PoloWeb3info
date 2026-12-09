"""Liquidity Engine — equal highs/lows + sweep heuristics on closed bars."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.candles.engine import CandleSeries


class LiquidityEngine:
    name = "liquidity_engine"

    def detect(self, series: CandleSeries, lookback: int = 20) -> dict[str, Any]:
        if len(series.closes) < lookback + 2:
            return {"status": "insufficient_bars", "sweeps": []}
        h = series.highs[-(lookback + 2) :]
        l = series.lows[-(lookback + 2) :]
        c = series.closes[-1]
        # Equal highs / lows tolerance
        tol = (max(h) - min(l)) * 0.0015 or 1e-8
        equal_highs = []
        equal_lows = []
        for i in range(len(h) - 1):
            for j in range(i + 1, len(h) - 1):
                if abs(h[i] - h[j]) <= tol:
                    equal_highs.append(round((h[i] + h[j]) / 2, 8))
                if abs(l[i] - l[j]) <= tol:
                    equal_lows.append(round((l[i] + l[j]) / 2, 8))
        sweeps = []
        last_h, last_l = h[-1], l[-1]
        # Sweep high then close back below → bearish liquidity grab
        if equal_highs and last_h > max(equal_highs) and c < max(equal_highs):
            sweeps.append({"side": "bearish_sweep", "level": max(equal_highs)})
        if equal_lows and last_l < min(equal_lows) and c > min(equal_lows):
            sweeps.append({"side": "bullish_sweep", "level": min(equal_lows)})
        return {
            "equal_highs": sorted(set(equal_highs))[-3:],
            "equal_lows": sorted(set(equal_lows))[-3:],
            "sweeps": sweeps,
            "near_eq_high": bool(equal_highs) and abs(c - max(equal_highs)) / c < 0.002,
            "near_eq_low": bool(equal_lows) and abs(c - min(equal_lows)) / c < 0.002,
        }
