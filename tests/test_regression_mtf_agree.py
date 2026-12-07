"""4h + 30m Regression must agree; 2h Stochastic confirms before place."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from futures_ai_bot.analysis.decision import decide_trade
from futures_ai_bot.analysis.regression import compute_regression_trend
from futures_ai_bot.analysis.scoring import SoftContext
from futures_ai_bot.analysis.stochastic import summarize_stochastic
from futures_ai_bot.config.settings import FuturesSettings

FIXTURES = Path(__file__).parent / "fixtures"


def _bull_rows():
    return json.loads((FIXTURES / "structure_bullish_bos.json").read_text(encoding="utf-8"))[
        "candles"
    ]


def _channel_buy_reg():
    rows = [dict(c) for c in _bull_rows()]
    prev = dict(rows[-2])
    last = dict(rows[-1])
    px = float(prev.get("close") or last.get("close") or 0.0) or 1.0
    prev["close"] = px
    last["open"] = px
    last["high"] = px
    last["low"] = px * 0.55
    last["close"] = px * 0.60
    rows[-2] = prev
    rows[-1] = last
    return compute_regression_trend(rows, lookback=40, min_pearson_abs=0.1, hit_lookback=5)


def _channel_sell_reg():
    rows = [dict(c) for c in _bull_rows()]
    prev = dict(rows[-2])
    last = dict(rows[-1])
    px = float(prev.get("close") or last.get("close") or 0.0) or 1.0
    prev["close"] = px
    last["open"] = px
    last["low"] = px
    last["high"] = px * 1.45
    last["close"] = px * 1.40
    rows[-2] = prev
    rows[-1] = last
    return compute_regression_trend(rows, lookback=40, min_pearson_abs=0.1, hit_lookback=5)


def _settings(**kwargs) -> FuturesSettings:
    base = dict(
        require_htf_align=False,
        require_structure_align=False,
        require_triple_align=False,
        require_stochastic_confirm=True,
        require_regression_mtf_agree=True,
    )
    base.update(kwargs)
    return replace(FuturesSettings(), **base)


def _stoch_candles(*, rising: bool, n: int = 80) -> list[dict]:
    rows: list[dict] = []
    for i in range(n):
        close = 50.0 + i * 0.4 if rising else 100.0 - i * 0.4
        rows.append(
            {
                "open_time": i * 7_200_000,
                "open": close,
                "high": close + 5.0,
                "low": close - 5.0,
                "close": close,
                "volume": 1000.0,
            }
        )
    tip = rows[-6:-1]
    for j, r in enumerate(tip):
        c = 90.0 + j * 2.0 if rising else 20.0 - j * 2.0
        r["close"] = c
        r["open"] = c
        r["high"] = c + 3.0
        r["low"] = c - 3.0
    return rows


def test_missing_30m_rejects() -> None:
    reg = _channel_buy_reg()
    assert reg.channel_signal == "BUY"
    decision = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=55),
        regression=reg,
        regression_confirm=None,
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
    )
    assert decision.ok is False
    assert decision.reason == "reg_tf_not_ready"
    assert "missing_reg_confirm_tf" in decision.rejects


def test_4h_30m_disagree_rejects() -> None:
    buy = _channel_buy_reg()
    sell = _channel_sell_reg()
    assert buy.channel_signal == "BUY"
    assert sell.channel_signal == "SELL"
    decision = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=55),
        regression=buy,
        regression_confirm=sell,
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
    )
    assert decision.ok is False
    assert decision.reason == "reg_tf_not_aligned"


def test_4h_30m_agree_plus_stoch_places() -> None:
    buy = _channel_buy_reg()
    assert buy.channel_signal == "BUY"
    soft = SoftContext(rsi=55, ema_trend="bullish")
    ok = decide_trade(
        None,
        settings=_settings(),
        soft=soft,
        regression=buy,
        regression_confirm=buy,
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
    )
    assert ok.ok is True
    assert ok.side == "BUY"
    assert ok.reason == "reg_mtf_stoch_confirmed"

    no_stoch = decide_trade(
        None,
        settings=_settings(),
        soft=soft,
        regression=buy,
        regression_confirm=buy,
        stochastic=summarize_stochastic(_stoch_candles(rising=False)),
    )
    assert no_stoch.ok is False
    assert no_stoch.reason == "stoch_not_confirming"
