"""4h Reg arms → 15m window → 30m Reg + 2h Stoch confirm."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from futures_ai_bot.analysis.decision import decide_trade
from futures_ai_bot.analysis.regression import compute_regression_trend
from futures_ai_bot.analysis.scoring import SoftContext
from futures_ai_bot.analysis.signal_arm import clear_armed_after_place, sync_armed_signal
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
        regression_confirm_window_sec=900,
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


def test_sync_arms_on_4h_break() -> None:
    buy = _channel_buy_reg()
    assert buy.channel_signal == "BUY"
    armed, discarded, event = sync_armed_signal(
        symbol="BTCUSDT",
        regression=buy,
        now=1_000.0,
        window_sec=900,
        current=None,
        discarded_ids=set(),
    )
    assert event == "armed"
    assert armed is not None and armed.side == "BUY"
    assert discarded == set()


def test_wait_for_30m_while_armed() -> None:
    buy = _channel_buy_reg()
    sell = _channel_sell_reg()
    decision = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=55),
        regression=buy,
        regression_confirm=sell,  # wrong side → wait, do not place
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
        armed_side="BUY",
        armed_age_sec=10.0,
    )
    assert decision.ok is False
    assert decision.reason == "waiting_30m_confirm"


def test_arm_plus_30m_plus_stoch_places() -> None:
    buy = _channel_buy_reg()
    ok = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=55, ema_trend="bullish"),
        regression=buy,
        regression_confirm=buy,
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
        armed_side="BUY",
        armed_age_sec=5.0,
    )
    assert ok.ok is True
    assert ok.side == "BUY"
    assert ok.reason == "reg_arm_confirmed"


def test_timeout_discards_arm() -> None:
    buy = _channel_buy_reg()
    armed, discarded, event = sync_armed_signal(
        symbol="BTCUSDT",
        regression=buy,
        now=1_000.0,
        window_sec=900,
        current=None,
        discarded_ids=set(),
    )
    assert armed is not None
    expired, discarded2, event2 = sync_armed_signal(
        symbol="BTCUSDT",
        regression=buy,
        now=1_000.0 + 901.0,
        window_sec=900,
        current=armed,
        discarded_ids=discarded,
    )
    assert event2 in {"expired", "blocked_discarded"}
    assert expired is None
    assert armed.signal_id in discarded2

    decision = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=55),
        regression=buy,
        regression_confirm=buy,
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
        armed_side=None,
        armed_age_sec=None,
    )
    assert decision.ok is False
    assert decision.reason == "signal_discarded"


def test_place_consumes_arm_id() -> None:
    buy = _channel_buy_reg()
    armed, discarded, _ = sync_armed_signal(
        symbol="ETHUSDT",
        regression=buy,
        now=50.0,
        window_sec=900,
        current=None,
        discarded_ids=set(),
    )
    assert armed is not None
    cleared, discarded2 = clear_armed_after_place(armed=armed, discarded_ids=discarded)
    assert cleared is None
    assert armed.signal_id in discarded2
    blocked, _, event = sync_armed_signal(
        symbol="ETHUSDT",
        regression=buy,
        now=60.0,
        window_sec=900,
        current=None,
        discarded_ids=discarded2,
    )
    assert blocked is None
    assert event == "blocked_discarded"
