"""1h Reg arms → wait (no time limit) for 30m Stoch confirm (4h Reg display-only)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from dataclasses import replace as dc_replace

from futures_ai_bot.analysis.decision import decide_trade
from futures_ai_bot.analysis.regression import compute_regression_trend, zone_confirms_side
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
        regression_confirm_window_sec=0,
        require_anti_chase=True,
    )
    base.update(kwargs)
    return replace(FuturesSettings(), **base)


def _zone_confirm(reg, *, side: str, beyond_band: bool = False):
    """1h zone: BUY = below Base; SELL = above Base (optional: beyond Up/Down)."""
    base = float(reg.last_base)
    if side == "BUY":
        px = float(reg.last_lower) * 0.98 if beyond_band else min((base + float(reg.last_lower)) / 2.0, base)
    else:
        px = float(reg.last_upper) * 1.02 if beyond_band else max((base + float(reg.last_upper)) / 2.0, base)
    out = dc_replace(reg, last_price=px, channel_hit=None, channel_signal=None)
    assert zone_confirms_side(out, side)  # type: ignore[arg-type]
    return out


def test_zone_includes_beyond_up_down_lines() -> None:
    buy = _channel_buy_reg()
    below_down = _zone_confirm(buy, side="BUY", beyond_band=True)
    assert below_down.last_price < float(buy.last_lower)
    assert zone_confirms_side(below_down, "BUY")
    above_up = _zone_confirm(buy, side="SELL", beyond_band=True)
    assert above_up.last_price > float(buy.last_upper)
    assert zone_confirms_side(above_up, "SELL")
    # Opposite side of Base must miss
    assert not zone_confirms_side(above_up, "BUY")
    assert not zone_confirms_side(below_down, "SELL")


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
        current=None,
        discarded_ids=set(),
    )
    assert event == "armed"
    assert armed is not None and armed.side == "BUY"
    assert discarded == set()


def test_1h_zone_not_required_for_place() -> None:
    buy = _channel_buy_reg()
    # Wrong 1h zone must NOT block — 1h is display-only; Stoch same-side places
    wrong_zone = _zone_confirm(buy, side="SELL")
    decision = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=55, ema_trend="bullish"),
        regression=buy,
        regression_confirm=wrong_zone,
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
        armed_side="BUY",
        armed_age_sec=10.0,
    )
    assert decision.ok is True
    assert decision.side == "BUY"
    assert decision.reason == "reg_arm_confirmed"
    assert "reg_confirm_zone_miss" not in decision.rejects


def test_arm_plus_stoch_places() -> None:
    buy = _channel_buy_reg()
    confirm = _zone_confirm(buy, side="BUY")
    ok = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=55, ema_trend="bullish"),
        regression=buy,
        regression_confirm=confirm,
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
        armed_side="BUY",
        armed_age_sec=5.0,
    )
    assert ok.ok is True
    assert ok.side == "BUY"
    assert ok.reason == "reg_arm_confirmed"


def test_arm_never_expires_without_window() -> None:
    buy = _channel_buy_reg()
    armed, discarded, _ = sync_armed_signal(
        symbol="BTCUSDT",
        regression=buy,
        now=1_000.0,
        current=None,
        discarded_ids=set(),
    )
    assert armed is not None
    kept, discarded2, event2 = sync_armed_signal(
        symbol="BTCUSDT",
        regression=buy,
        now=1_000.0 + 10_000.0,
        current=armed,
        discarded_ids=discarded,
        window_sec=0,
    )
    assert event2 == "kept"
    assert kept is not None and kept.signal_id == armed.signal_id
    assert discarded2 == set()

    # Even a very old armed_age still places when confirms are present (window=0)
    ok = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=55, ema_trend="bullish"),
        regression=buy,
        regression_confirm=_zone_confirm(buy, side="BUY"),
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
        armed_side="BUY",
        armed_age_sec=50_000.0,
    )
    assert ok.ok is True
    assert ok.reason == "reg_arm_confirmed"


def test_place_consumes_arm_id() -> None:
    buy = _channel_buy_reg()
    armed, discarded, _ = sync_armed_signal(
        symbol="ETHUSDT",
        regression=buy,
        now=50.0,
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
        current=None,
        discarded_ids=discarded2,
    )
    assert blocked is None
    assert event == "blocked_discarded"
