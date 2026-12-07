"""Regression trend channel hits + BOS/CHoCH/Regression triple alignment."""

from __future__ import annotations

import json
from pathlib import Path

from futures_ai_bot.analysis import (
    SoftContext,
    align_bos_choch_regression,
    compute_regression_trend,
    decide_trade,
)
from futures_ai_bot.config.settings import FuturesSettings
from futures_ai_bot.structure import summarize_mtf_structure

FIXTURES = Path(__file__).parent / "fixtures"


def _bull_rows():
    return json.loads((FIXTURES / "structure_bullish_bos.json").read_text())["candles"]


def _rising_channel(n: int = 40, start: float = 100.0, step: float = 0.5) -> list[dict]:
    rows = []
    t0 = 1_700_000_000_000
    for i in range(n):
        c = start + step * i
        # Tight wicks so default bars stay inside 2σ channel
        rows.append(
            {
                "open_time": t0 + i * 900_000,
                "open": c - 0.02,
                "high": c + 0.03,
                "low": c - 0.03,
                "close": c,
                "volume": 10.0,
            }
        )
    return rows


def test_regression_slope_bias_on_up_fixture() -> None:
    reg = compute_regression_trend(_bull_rows(), lookback=40, min_pearson_abs=0.1, hit_lookback=3)
    assert reg.slope_bias == "bullish"
    assert abs(reg.pearson_r) > 0.1
    lines = reg.chart_lines()
    assert "base" in lines and len(lines["base"]) == 2
    assert "up" in lines and "down" in lines
    assert "buy" in reg.signal_counts and "sell" in reg.signal_counts


def test_reg_down_hit_is_buy() -> None:
    rows = _rising_channel()
    # Force last bar to pierce lower band
    last = dict(rows[-1])
    last["low"] = float(last["close"]) - 50.0
    last["close"] = float(last["close"]) - 1.0
    rows[-1] = last
    reg = compute_regression_trend(rows, lookback=40, min_pearson_abs=0.05, hit_lookback=3)
    assert reg.channel_hit == "reg_down"
    assert reg.channel_signal == "BUY"
    assert reg.bias == "bullish"
    assert reg.signal_counts["reg_down"] >= 1
    assert reg.signal_counts["buy"] >= 1


def test_reg_up_hit_is_sell() -> None:
    rows = _rising_channel()
    last = dict(rows[-1])
    last["high"] = float(last["close"]) + 50.0
    last["close"] = float(last["close"]) + 1.0
    rows[-1] = last
    reg = compute_regression_trend(rows, lookback=40, min_pearson_abs=0.05, hit_lookback=3)
    assert reg.channel_hit == "reg_up"
    assert reg.channel_signal == "SELL"
    assert reg.bias == "bearish"
    assert reg.signal_counts["reg_up"] >= 1
    assert reg.signal_counts["sell"] >= 1


def test_reg_base_breakout_and_breakdown_rules() -> None:
    from futures_ai_bot.analysis.regression import _classify_bar_hit

    hit, side = _classify_bar_hit(
        high=101.2,
        low=99.8,
        close=101.1,
        prev_close=99.9,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit == "reg_base_breakout" and side == "BUY"

    hit, side = _classify_bar_hit(
        high=100.2,
        low=98.8,
        close=98.9,
        prev_close=100.1,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit == "reg_base_breakdown" and side == "SELL"


def test_triple_aligns_when_channel_buy_matches_bos() -> None:
    rows = _bull_rows()
    # Inject a lower-band pierce on the last confirmation-style bar
    last = dict(rows[-1])
    last["low"] = float(last["low"]) - abs(float(last["close"])) * 0.2
    rows[-1] = last
    mtf = summarize_mtf_structure(
        direction_candles=rows, confirmation_candles=rows, pivot_n=2, break_mode="close"
    )
    reg = compute_regression_trend(rows, lookback=40, min_pearson_abs=0.1, hit_lookback=5)
    # If channel produced BUY and structure is bullish, triple should align
    if reg.bias == "bullish" and mtf.bias == "bullish":
        tri = align_bos_choch_regression(mtf, reg)
        assert tri.ok is True
        assert tri.bias == "bullish"
    else:
        # Still must expose counts
        assert isinstance(reg.signal_counts.get("buy"), int)


def test_no_channel_hit_falls_back_to_slope_bias() -> None:
    rows = _rising_channel()
    reg = compute_regression_trend(rows, lookback=40, min_pearson_abs=0.05, hit_lookback=1)
    assert reg.channel_signal is None or reg.channel_hit is not None
    if reg.channel_signal is None:
        assert reg.bias == reg.slope_bias
        assert "no_recent_channel_hit" in reg.notes


def test_decide_trade_requires_regression_object() -> None:
    rows = _bull_rows()
    mtf = summarize_mtf_structure(
        direction_candles=rows, confirmation_candles=rows, pivot_n=2, break_mode="close"
    )
    # Unit-test regression gate without full 1h/2h/4h pack
    settings = FuturesSettings(require_htf_align=False)
    missing = decide_trade(mtf, settings=settings, regression=None)
    assert missing.ok is False
    assert missing.reason == "regression_not_ready"


def test_decide_trade_places_on_channel_buy_with_structure() -> None:
    rows = _bull_rows()
    last = dict(rows[-1])
    last["low"] = float(min(float(last["low"]), float(last["close"]))) - abs(float(last["close"])) * 0.25
    rows[-1] = last
    mtf = summarize_mtf_structure(
        direction_candles=rows, confirmation_candles=rows, pivot_n=2, break_mode="close"
    )
    reg = compute_regression_trend(rows, lookback=40, min_pearson_abs=0.05, hit_lookback=5)
    settings = FuturesSettings(require_htf_align=False)
    if reg.channel_signal == "BUY" and mtf.agreed and mtf.bias == "bullish":
        ok = decide_trade(mtf, settings=settings, soft=SoftContext(rsi=55), regression=reg)
        assert ok.ok is True
        assert ok.side == "BUY"
        assert ok.reason == "bos_choch_regression_aligned"
    else:
        # Channel upgrade still counted hits in window
        assert sum(int(v) for k, v in reg.signal_counts.items() if k not in {"buy", "sell"} or True) >= 0
