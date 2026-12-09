"""Technical Engine — indicator calculation on closed candles only."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.analysis.indicators import atr, ema, macd, rsi
from ai_futures_pro.candles.engine import CandleSeries


class TechnicalEngine:
    name = "technical_engine"

    def compute(self, series: CandleSeries) -> dict[str, Any]:
        c, h, l = series.closes, series.highs, series.lows
        e20 = ema(c, 20)
        e50 = ema(c, 50)
        r = rsi(c, 14)
        macd_line, macd_sig, macd_hist = macd(c)
        a = atr(h, l, c, 14)
        atr_now = a[-1] or 0.0
        atr_prev = a[-5] if len(a) >= 5 and a[-5] is not None else atr_now
        trend = "na"
        if e20[-1] is not None and e50[-1] is not None:
            trend = "up" if e20[-1] > e50[-1] else "down"
        return {
            "ema20": e20[-1],
            "ema50": e50[-1],
            "rsi": r[-1],
            "macd": macd_line[-1],
            "macd_signal": macd_sig[-1],
            "macd_hist": macd_hist[-1],
            "atr": atr_now,
            "volatility_regime": (
                "expansion" if atr_now > (atr_prev or 0) * 1.15 else "compression"
            ),
            "trend": trend,
        }
