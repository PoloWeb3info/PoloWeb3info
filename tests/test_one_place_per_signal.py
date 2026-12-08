"""One successful place per 4h signal_id — durable across restart."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from futures_ai_bot.analysis.consumed_signals import (
    load_consumed_map,
    merge_consumed,
    record_consumed,
    save_consumed_map,
)
from futures_ai_bot.analysis.decision import decide_trade
from futures_ai_bot.analysis.regression import compute_regression_trend, zone_confirms_side
from futures_ai_bot.analysis.scoring import SoftContext
from futures_ai_bot.analysis.signal_arm import ArmedRegSignal, clear_armed_after_place, sync_armed_signal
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


def _zone_confirm(reg, *, side: str):
    base = float(reg.last_base)
    if side == "BUY":
        px = min((base + float(reg.last_lower)) / 2.0, base)
    else:
        px = max((base + float(reg.last_upper)) / 2.0, base)
    out = replace(reg, last_price=px, channel_hit=None, channel_signal=None)
    assert zone_confirms_side(out, side)  # type: ignore[arg-type]
    return out


def _stoch_candles(*, rising: bool, n: int = 80) -> list[dict]:
    rows: list[dict] = []
    for i in range(n):
        close = 50.0 + i * 0.4 if rising else 100.0 - i * 0.4
        rows.append(
            {
                "open_time": i * 1_800_000,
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


def test_consumed_map_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "consumed_signals.json"
    m = record_consumed({}, symbol="ESPUSDT", signal_id="BUY:reg_base_breakout:111")
    m = record_consumed(m, symbol="espusdt", signal_id="BUY:reg_base_breakout:111")
    m = record_consumed(m, symbol="ZETAUSDT", signal_id="SELL:reg_up:222")
    save_consumed_map(m, path=path)
    loaded = load_consumed_map(path=path)
    assert "ESPUSDT" in loaded
    assert "BUY:reg_base_breakout:111" in loaded["ESPUSDT"]
    assert "SELL:reg_up:222" in loaded["ZETAUSDT"]
    merged = merge_consumed({"BTCUSDT": {"BUY:x:1"}}, loaded)
    assert "BTCUSDT" in merged and "ESPUSDT" in merged


def test_place_blocks_same_id_even_after_clear_arm() -> None:
    buy = _channel_buy_reg()
    armed, discarded, event = sync_armed_signal(
        symbol="ESPUSDT",
        regression=buy,
        now=100.0,
        current=None,
        discarded_ids=set(),
    )
    assert event == "armed" and armed is not None
    _, discarded2 = clear_armed_after_place(armed=armed, discarded_ids=discarded)
    assert armed.signal_id in discarded2

    blocked, discarded3, event2 = sync_armed_signal(
        symbol="ESPUSDT",
        regression=buy,
        now=200.0,
        current=None,
        discarded_ids=discarded2,
    )
    assert blocked is None
    assert event2 == "blocked_discarded"
    assert armed.signal_id in discarded3

    no = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=40, ema_trend="bullish"),
        regression=buy,
        regression_confirm=_zone_confirm(buy, side="BUY"),
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
        armed_side=None,
        armed_age_sec=None,
    )
    assert no.ok is False
    assert no.reason == "signal_already_placed"
    assert "one_place_per_signal" in no.rejects


def test_rearm_does_not_undiscard_consumed_id() -> None:
    buy = _channel_buy_reg()
    armed, discarded, _ = sync_armed_signal(
        symbol="ETHUSDT",
        regression=buy,
        now=10.0,
        current=None,
        discarded_ids=set(),
    )
    assert armed is not None
    sid = armed.signal_id
    _, discarded = clear_armed_after_place(armed=armed, discarded_ids=discarded)
    assert sid in discarded

    other = ArmedRegSignal(
        symbol="ETHUSDT",
        side="SELL",
        signal_id="SELL:other:999",
        armed_at=11.0,
        channel_hit="reg_up",
        hit_time=999,
    )
    blocked, discarded2, event = sync_armed_signal(
        symbol="ETHUSDT",
        regression=buy,
        now=20.0,
        current=other,
        discarded_ids=discarded,
    )
    assert event == "blocked_discarded"
    assert blocked is None
    assert sid in discarded2


def test_disk_consumed_blocks_after_simulated_restart(tmp_path: Path) -> None:
    buy = _channel_buy_reg()
    armed, discarded, _ = sync_armed_signal(
        symbol="ZETAUSDT",
        regression=buy,
        now=1.0,
        current=None,
        discarded_ids=set(),
    )
    assert armed is not None
    _, discarded = clear_armed_after_place(armed=armed, discarded_ids=discarded)
    path = tmp_path / "consumed_signals.json"
    save_consumed_map({"ZETAUSDT": discarded}, path=path)

    # Fresh memory after hub restart — only disk
    loaded = load_consumed_map(path=path)
    blocked, _, event = sync_armed_signal(
        symbol="ZETAUSDT",
        regression=buy,
        now=999.0,
        current=None,
        discarded_ids=set(loaded.get("ZETAUSDT") or ()),
    )
    assert event == "blocked_discarded"
    assert blocked is None
