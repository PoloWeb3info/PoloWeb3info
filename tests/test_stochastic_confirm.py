"""4h Regression + 30m Stochastic confirmation gate."""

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


def _bull_reg():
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


def _settings(**kwargs) -> FuturesSettings:
    base = dict(
        require_htf_align=False,
        require_structure_align=False,
        require_triple_align=False,
        require_stochastic_confirm=True,
        require_regression_mtf_agree=False,
    )
    base.update(kwargs)
    return replace(FuturesSettings(), **base)


def _stoch_candles(*, rising: bool, n: int = 80) -> list[dict]:
    """Synthetic OHLC that makes %K move up or down after warm-up."""
    rows: list[dict] = []
    for i in range(n):
        # Wide range so Stochastic can move; late bars tip direction.
        if rising:
            close = 50.0 + i * 0.4
        else:
            close = 100.0 - i * 0.4
        hi = close + 5.0
        lo = close - 5.0
        rows.append(
            {
                "open_time": i * 7_200_000,
                "open": close,
                "high": hi,
                "low": lo,
                "close": close,
                "volume": 1000.0,
            }
        )
    # Extra closed-bar tip: force last two closed closes in desired direction
    # (summarize drops forming bar, so tip rows[-2] vs rows[-3] after drop = rows[-3] vs rows[-4]
    # Wait: wait_for_close drops last → compare among remaining. Make last few clearly directional.)
    tip = rows[-6:-1]  # will keep these after drop of last
    for j, r in enumerate(tip):
        if rising:
            c = 90.0 + j * 2.0
        else:
            c = 20.0 - j * 2.0
        r["close"] = c
        r["open"] = c
        r["high"] = c + 3.0
        r["low"] = c - 3.0
    return rows


def test_stoch_move_up_and_down() -> None:
    up = summarize_stochastic(_stoch_candles(rising=True), timeframe="30m")
    down = summarize_stochastic(_stoch_candles(rising=False), timeframe="30m")
    assert up.ok and up.move == "up" and up.side == "BUY", up.as_dict()
    assert down.ok and down.move == "down" and down.side == "SELL", down.as_dict()


def test_reg_buy_requires_stoch_up() -> None:
    reg = _bull_reg()
    assert reg.channel_signal == "BUY" or reg.bias == "bullish"
    soft = SoftContext(rsi=55, ema_trend="bullish")

    reject = decide_trade(
        None,
        settings=_settings(),
        soft=soft,
        regression=reg,
        stochastic=summarize_stochastic(_stoch_candles(rising=False)),
    )
    assert reject.ok is False
    assert reject.reason == "stoch_not_confirming"

    ok = decide_trade(
        None,
        settings=_settings(),
        soft=soft,
        regression=reg,
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
    )
    assert ok.ok is True
    assert ok.side == "BUY"
    assert ok.reason == "reg_stoch_confirmed"


def test_missing_stoch_rejects_when_required() -> None:
    decision = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=55),
        regression=_bull_reg(),
        stochastic=None,
    )
    assert decision.ok is False
    assert decision.reason == "stoch_not_ready"
