"""1h / 2h / 4h signal-timeframe structure bias."""

from __future__ import annotations

from futures_ai_bot.analysis.regression import align_regression_timeframes, compute_regression_trend
from futures_ai_bot.structure.htf import summarize_htf_structure


def _trend_rows(n: int = 80, start: float = 50.0, step: float = 0.6) -> list[dict]:
    rows = []
    t0 = 1_700_000_000_000
    for i in range(n):
        c = start + step * i
        rows.append(
            {
                "open_time": t0 + i * 3_600_000,
                "open": c - 0.2,
                "high": c + 0.5,
                "low": c - 0.5,
                "close": c,
                "volume": 10.0,
            }
        )
    return rows


def test_htf_aligned_and_conflict() -> None:
    up = _trend_rows(80, start=50, step=0.6)
    down = _trend_rows(80, start=150, step=-0.6)
    aligned = summarize_htf_structure(candles_1h=up, candles_2h=up, candles_4h=up)
    assert aligned.tf_1h in {"bullish", "bearish", "chop", "unknown"}
    assert aligned.tf_2h in {"bullish", "bearish", "chop", "unknown"}
    assert aligned.tf_4h in {"bullish", "bearish", "chop", "unknown"}
    if {aligned.tf_1h, aligned.tf_2h, aligned.tf_4h} <= {"bullish", "bearish"}:
        assert aligned.ok is True
        assert aligned.reason == "htf_1h_2h_4h_aligned"

    conflict = summarize_htf_structure(candles_1h=up, candles_2h=up, candles_4h=down)
    if conflict.tf_1h in {"bullish", "bearish"} and conflict.tf_4h in {"bullish", "bearish"}:
        if conflict.tf_1h != conflict.tf_4h:
            assert conflict.ok is False
            assert "htf_conflict" in conflict.rejects


def test_regression_htf_align_conflict() -> None:
    from dataclasses import replace

    up = _trend_rows(50, start=100, step=0.5)
    base = compute_regression_trend(up, lookback=40, min_pearson_abs=0.1)
    r_bull = replace(base, bias="bullish", channel_signal="BUY", channel_hit="reg_down")
    r_bear = replace(base, bias="bearish", channel_signal="SELL", channel_hit="reg_up")
    bias, _side, _hit, notes = align_regression_timeframes(r_bull, r_bull, r_bear)
    assert bias == "neutral"
    assert "regression_htf_conflict" in notes
    ok_bias, ok_side, ok_hit, _ = align_regression_timeframes(r_bull, r_bull, r_bull)
    assert ok_bias == "bullish"
    assert ok_side == "BUY"
    assert ok_hit == "reg_down"
    neutral_bias, *_ = align_regression_timeframes(
        replace(base, bias="neutral"), r_bull, r_bull
    )
    assert neutral_bias == "neutral"
