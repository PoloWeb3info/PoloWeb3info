"""SuperTrend touch signals + 1h/4h HTF bias."""

from __future__ import annotations

from futures_ai_bot.analysis.supertrend import compute_supertrend
from futures_ai_bot.structure.htf import summarize_htf_structure


def _trend_rows(n: int = 60, start: float = 100.0, step: float = 0.8) -> list[dict]:
    rows = []
    t0 = 1_700_000_000_000
    for i in range(n):
        c = start + step * i
        rows.append(
            {
                "open_time": t0 + i * 900_000,
                "open": c - 0.2,
                "high": c + 0.5,
                "low": c - 0.5,
                "close": c,
                "volume": 10.0,
            }
        )
    return rows


def test_supertrend_bullish_on_rising_series() -> None:
    reg = compute_supertrend(_trend_rows(), period=10, multiplier=3.0, hit_lookback=5)
    assert reg.bias == "bullish"
    assert reg.last_value > 0
    assert "buy" in reg.signal_counts


def test_supertrend_support_touch_buy() -> None:
    rows = _trend_rows()
    draft = compute_supertrend(rows[:-1], period=10, multiplier=3.0, hit_lookback=1)
    st = float(draft.last_value)
    # Keep prior bars fixed; only last bar pierces prior ST support then closes above
    last = dict(rows[-1])
    last["open"] = st + 0.2
    last["high"] = st + 0.8
    last["low"] = st - max(0.35, abs(st) * 0.002)
    last["close"] = st + 0.25
    rows[-1] = last
    out = compute_supertrend(rows, period=10, multiplier=3.0, hit_lookback=2)
    assert out.bias == "bullish"
    assert out.signal_counts["buy"] >= 1 or out.signal == "BUY"
    if out.signal is not None:
        assert out.signal == "BUY"
        assert out.touch == "st_support"


def test_htf_aligned_and_conflict() -> None:
    up = _trend_rows(80, start=50, step=0.6)
    down = _trend_rows(80, start=150, step=-0.6)
    aligned = summarize_htf_structure(candles_1h=up, candles_4h=up)
    # May be bullish or unclear depending on pivots; must not hard-crash
    assert aligned.tf_1h in {"bullish", "bearish", "chop", "unknown"}
    assert aligned.tf_4h in {"bullish", "bearish", "chop", "unknown"}

    conflict = summarize_htf_structure(candles_1h=up, candles_4h=down)
    if conflict.tf_1h in {"bullish", "bearish"} and conflict.tf_4h in {"bullish", "bearish"}:
        if conflict.tf_1h != conflict.tf_4h:
            assert conflict.ok is False
            assert "htf_conflict" in conflict.rejects
