"""15m ∧ 30m EMA trend gate — with-trend place only."""

from __future__ import annotations

from futures_ai_bot.analysis.mtf_trend import mtf_trend_allows, tf_ema_trend


def _bars(n: int, *, start: float, step: float) -> list[dict]:
    rows = []
    px = start
    for i in range(n):
        o = px
        c = px + step
        h = max(o, c) + abs(step) * 0.2
        l = min(o, c) - abs(step) * 0.2
        rows.append(
            {
                "open_time": 1_700_000_000_000 + i * 900_000,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": 10.0,
            }
        )
        px = c
    return rows


def test_bull_trend_on_rising_series() -> None:
    rows = _bars(80, start=100.0, step=0.4)
    t = tf_ema_trend(rows, timeframe="15m", ema_len=50, slope_bars=5)
    assert t.bias == "bullish"
    assert t.ok is True


def test_bear_trend_on_falling_series() -> None:
    rows = _bars(80, start=140.0, step=-0.4)
    t = tf_ema_trend(rows, timeframe="30m", ema_len=50, slope_bars=5)
    assert t.bias == "bearish"
    assert t.ok is True


def test_buy_allowed_only_when_both_bull() -> None:
    up = _bars(80, start=100.0, step=0.35)
    down = _bars(80, start=140.0, step=-0.35)
    ok = mtf_trend_allows("BUY", candles_a=up, candles_b=up, ema_len=50)
    assert ok.ok is True
    assert ok.reason == "mtf_trend_aligned"

    blocked = mtf_trend_allows("BUY", candles_a=up, candles_b=down, ema_len=50)
    assert blocked.ok is False
    assert blocked.reason == "mtf_trend_against"
    assert "no_counter_trend_place" in blocked.rejects


def test_sell_blocked_on_bull_mtf() -> None:
    up = _bars(80, start=100.0, step=0.35)
    gate = mtf_trend_allows("SELL", candles_a=up, candles_b=up, ema_len=50)
    assert gate.ok is False
    assert gate.reason == "mtf_trend_against"
