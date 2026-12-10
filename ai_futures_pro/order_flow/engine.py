"""Order Flow Engine — CVD/delta proxies from OHLCV (tick CVD when WS wired)."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.candles.engine import CandleSeries


class OrderFlowEngine:
    name = "order_flow_engine"

    def compute(self, series: CandleSeries, lookback: int = 40) -> dict[str, Any]:
        n = min(lookback, len(series.closes))
        if n < 5:
            return {"status": "insufficient_bars"}
        o = series.opens[-n:]
        h = series.highs[-n:]
        l = series.lows[-n:]
        c = series.closes[-n:]
        v = series.volumes[-n:]
        # Candle-range delta proxy: signed volume by close location in range
        deltas: list[float] = []
        cvd = 0.0
        cvd_series: list[float] = []
        for i in range(n):
            rng = max(h[i] - l[i], 1e-12)
            # buy pressure if close near high
            buy_frac = (c[i] - l[i]) / rng
            signed = (2 * buy_frac - 1.0) * v[i]
            deltas.append(signed)
            cvd += signed
            cvd_series.append(cvd)
        avg_abs = sum(abs(x) for x in deltas) / n
        last_delta = deltas[-1]
        return {
            "delta": round(last_delta, 4),
            "cvd": round(cvd, 4),
            "cvd_slope": round(cvd_series[-1] - cvd_series[max(0, n // 2)], 4),
            "buy_pressure": last_delta > 0,
            "rel_delta": round(last_delta / avg_abs, 3) if avg_abs else 0.0,
            "volume_last": v[-1],
            "volume_avg": sum(v) / n,
            "note": "ohlcv_proxy_until_aggtrade_ws",
        }
