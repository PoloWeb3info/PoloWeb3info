"""Regression trend + BOS/CHoCH/Regression triple alignment."""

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


def test_regression_bullish_on_up_fixture() -> None:
    reg = compute_regression_trend(_bull_rows(), lookback=40, min_pearson_abs=0.1)
    assert reg.bias == "bullish"
    assert abs(reg.pearson_r) > 0.1
    lines = reg.chart_lines()
    assert "base" in lines and len(lines["base"]) == 2
    assert "up" in lines and "down" in lines


def test_triple_aligns_on_bull_fixture() -> None:
    rows = _bull_rows()
    mtf = summarize_mtf_structure(
        direction_candles=rows, confirmation_candles=rows, pivot_n=2, break_mode="close"
    )
    reg = compute_regression_trend(rows, lookback=40, min_pearson_abs=0.1)
    tri = align_bos_choch_regression(mtf, reg)
    assert tri.ok is True
    assert tri.bias == "bullish"
    assert tri.bos_direction == "bullish"
    assert tri.choch_direction == "bullish"


def test_decide_trade_requires_triple() -> None:
    rows = _bull_rows()
    mtf = summarize_mtf_structure(
        direction_candles=rows, confirmation_candles=rows, pivot_n=2, break_mode="close"
    )
    reg = compute_regression_trend(rows, lookback=40, min_pearson_abs=0.1)
    ok = decide_trade(mtf, settings=FuturesSettings(), soft=SoftContext(rsi=55), regression=reg)
    assert ok.ok is True
    assert ok.reason == "bos_choch_regression_aligned"
    assert ok.side == "BUY"

    missing = decide_trade(mtf, settings=FuturesSettings(), regression=None)
    assert missing.ok is False
    assert missing.reason == "regression_not_ready"
