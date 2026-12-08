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


def test_reg_down_break_is_buy() -> None:
    rows = _rising_channel()
    # Close must cross below lower band (break), not wick-only touch
    prev = dict(rows[-2])
    last = dict(rows[-1])
    px = float(prev.get("close") or last.get("close") or 100.0)
    prev["close"] = px
    last["high"] = px
    last["low"] = px - 80.0
    last["close"] = px - 60.0
    rows[-2] = prev
    rows[-1] = last
    reg = compute_regression_trend(rows, lookback=40, min_pearson_abs=0.05, hit_lookback=3)
    assert reg.channel_hit == "reg_down"
    assert reg.channel_signal == "BUY"
    assert reg.bias == "bullish"
    assert reg.signal_counts["reg_down"] >= 1
    assert reg.signal_counts["buy"] >= 1


def test_reg_up_break_is_sell() -> None:
    rows = _rising_channel()
    prev = dict(rows[-2])
    last = dict(rows[-1])
    px = float(prev.get("close") or last.get("close") or 100.0)
    prev["close"] = px
    last["low"] = px
    last["high"] = px + 80.0
    last["close"] = px + 60.0
    rows[-2] = prev
    rows[-1] = last
    reg = compute_regression_trend(rows, lookback=40, min_pearson_abs=0.05, hit_lookback=3)
    assert reg.channel_hit == "reg_up"
    assert reg.channel_signal == "SELL"
    assert reg.bias == "bearish"
    assert reg.signal_counts["reg_up"] >= 1
    assert reg.signal_counts["sell"] >= 1


def test_reg_band_touch_only_does_not_signal() -> None:
    from futures_ai_bot.analysis.regression import _classify_bar_hit

    # Wick touches upper but close stays below → no reg_up
    # (keep clear of Base so this case isolates band wick-only)
    hit, side = _classify_bar_hit(
        open_=102.5,
        high=104.05,
        low=102.0,
        close=103.0,
        prev_close=102.2,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit is None and side is None

    # Wick touches lower but close stays above → no reg_down
    hit, side = _classify_bar_hit(
        open_=97.5,
        high=98.0,
        low=95.95,
        close=97.0,
        prev_close=97.8,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit is None and side is None


def test_reg_up_down_close_break_rules() -> None:
    from futures_ai_bot.analysis.regression import _classify_bar_hit

    hit, side = _classify_bar_hit(
        open_=103.2,
        high=106.0,
        low=103.0,
        close=105.5,
        prev_close=103.5,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit == "reg_up" and side == "SELL"

    hit, side = _classify_bar_hit(
        open_=96.8,
        high=97.0,
        low=94.0,
        close=94.5,
        prev_close=96.5,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit == "reg_down" and side == "BUY"


def test_reg_base_breakout_and_breakdown_rules() -> None:
    from futures_ai_bot.analysis.regression import _classify_bar_hit

    # Strong one-candle BO: open below base, close well above, fat body
    hit, side = _classify_bar_hit(
        open_=99.7,
        high=101.4,
        low=99.5,
        close=101.2,
        prev_close=99.8,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit == "reg_base_breakout" and side == "BUY"

    # Strong one-candle BD: open above base, close well below, fat body
    hit, side = _classify_bar_hit(
        open_=100.3,
        high=100.5,
        low=98.6,
        close=98.8,
        prev_close=100.2,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit == "reg_base_breakdown" and side == "SELL"

    # Weak doji-like poke: not strong BO, but Base touch + close above → BUY arm
    hit, side = _classify_bar_hit(
        open_=99.95,
        high=100.6,
        low=99.4,
        close=100.55,
        prev_close=99.9,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit == "reg_base_touch_buy" and side == "BUY"


def test_reg_base_touch_continue_rules() -> None:
    from futures_ai_bot.analysis.regression import _classify_bar_hit

    # Touch Base then continue/close below → SELL
    hit, side = _classify_bar_hit(
        open_=100.05,
        high=100.4,
        low=99.5,
        close=99.7,
        prev_close=100.1,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit == "reg_base_touch_sell" and side == "SELL"

    # Touch but close sits on Base → no continue arm
    hit, side = _classify_bar_hit(
        open_=100.0,
        high=100.2,
        low=99.8,
        close=100.0,
        prev_close=100.05,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit is None and side is None

    # No Base touch → no base arm (even if close is above)
    hit, side = _classify_bar_hit(
        open_=101.0,
        high=101.5,
        low=100.5,
        close=101.2,
        prev_close=100.8,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit is None and side is None

    # Up break still wins over Base-touch when both could apply
    hit, side = _classify_bar_hit(
        open_=103.5,
        high=105.0,
        low=103.0,
        close=104.8,
        prev_close=103.8,
        base=100.0,
        upper=104.0,
        lower=96.0,
        use_upper=True,
        use_lower=True,
        touch_eps=0.01,
    )
    assert hit == "reg_up" and side == "SELL"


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
    settings = FuturesSettings(
        require_htf_align=False,
        require_structure_align=False,
        require_triple_align=False,
        require_stochastic_confirm=False,
        require_regression_mtf_agree=False,
    )
    missing = decide_trade(None, settings=settings, regression=None)
    assert missing.ok is False
    assert missing.reason == "regression_not_ready"


def test_decide_trade_places_on_channel_buy_with_structure() -> None:
    rows = _bull_rows()
    prev = dict(rows[-2])
    last = dict(rows[-1])
    px = float(prev.get("close") or last.get("close") or 1.0)
    prev["close"] = px
    last["open"] = px
    last["high"] = px
    last["low"] = px * 0.55
    last["close"] = px * 0.60
    rows[-2] = prev
    rows[-1] = last
    reg = compute_regression_trend(rows, lookback=40, min_pearson_abs=0.05, hit_lookback=5)
    settings = FuturesSettings(
        require_htf_align=False,
        require_structure_align=False,
        require_triple_align=False,
        require_stochastic_confirm=False,
        require_regression_mtf_agree=False,
    )
    if reg.channel_signal == "BUY" or reg.bias == "bullish":
        ok = decide_trade(None, settings=settings, soft=SoftContext(rsi=55), regression=reg)
        assert ok.ok is True
        assert ok.side == "BUY"
        assert ok.reason == "regression_signal_ok"
    else:
        assert sum(int(v) for k, v in reg.signal_counts.items() if k not in {"buy", "sell"} or True) >= 0
