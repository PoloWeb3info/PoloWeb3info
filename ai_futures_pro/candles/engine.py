"""Candle Engine — OHLCV processing + candle-close detection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ai_futures_pro.core.scheduler import INTERVAL_SECONDS


@dataclass
class CandleSeries:
    symbol: str
    timeframe: str
    opens: list[float]
    highs: list[float]
    lows: list[float]
    closes: list[float]
    volumes: list[float]
    open_times: list[int]
    closed: bool

    def last_close_time_ms(self) -> int | None:
        return self.open_times[-1] if self.open_times else None


class CandleEngine:
    name = "candle_engine"

    def parse(self, symbol: str, timeframe: str, raw: list[list[Any]]) -> CandleSeries:
        o, h, l, c, v, t = [], [], [], [], [], []
        for row in raw:
            t.append(int(row[0]))
            o.append(float(row[1]))
            h.append(float(row[2]))
            l.append(float(row[3]))
            c.append(float(row[4]))
            v.append(float(row[5]))
        # Binance closed candle: last bar may still be forming; treat closed if
        # open_time + period <= now is handled by caller via open_time.
        period_ms = INTERVAL_SECONDS.get(timeframe, 900) * 1000
        closed = True
        if t:
            import time

            closed = (t[-1] + period_ms) <= int(time.time() * 1000)
        return CandleSeries(
            symbol=symbol,
            timeframe=timeframe,
            opens=o,
            highs=h,
            lows=l,
            closes=c,
            volumes=v,
            open_times=t,
            closed=closed,
        )

    def closed_bars(self, series: CandleSeries) -> CandleSeries:
        """Drop forming bar so analysis runs on closed candles only."""
        if series.closed or len(series.closes) < 2:
            return series
        return CandleSeries(
            symbol=series.symbol,
            timeframe=series.timeframe,
            opens=series.opens[:-1],
            highs=series.highs[:-1],
            lows=series.lows[:-1],
            closes=series.closes[:-1],
            volumes=series.volumes[:-1],
            open_times=series.open_times[:-1],
            closed=True,
        )

    def to_klines(self, series: CandleSeries) -> list[list[Any]]:
        out = []
        for i in range(len(series.closes)):
            out.append(
                [
                    series.open_times[i],
                    str(series.opens[i]),
                    str(series.highs[i]),
                    str(series.lows[i]),
                    str(series.closes[i]),
                    str(series.volumes[i]),
                ]
            )
        return out
