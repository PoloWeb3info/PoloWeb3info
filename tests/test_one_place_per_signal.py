"""Hard one-place per signal_id (default); legacy soft 10m recheck optional."""

from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path

from futures_ai_bot.analysis.consumed_signals import (
    hard_blocked_ids,
    load_consumed_map,
    merge_consumed,
    record_consumed,
    save_consumed_map,
    soft_consumed_ids,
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


def test_consumed_map_roundtrip_with_placed_at(tmp_path: Path) -> None:
    path = tmp_path / "consumed_signals.json"
    now = 1_700_000_000.0
    m = record_consumed({}, symbol="ESPUSDT", signal_id="BUY:reg_base_breakout:111", placed_at=now)
    m = record_consumed(m, symbol="ZETAUSDT", signal_id="SELL:reg_up:222", placed_at=now + 1)
    save_consumed_map(m, path=path)
    loaded = load_consumed_map(path=path)
    assert loaded["ESPUSDT"]["BUY:reg_base_breakout:111"] == now
    assert "SELL:reg_up:222" in loaded["ZETAUSDT"]
    merged = merge_consumed({"BTCUSDT": {"BUY:x:1": now - 10}}, loaded)
    assert "BTCUSDT" in merged and "ESPUSDT" in merged


def test_legacy_v1_list_migrates(tmp_path: Path) -> None:
    path = tmp_path / "consumed_signals.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "updated_at": 1_700_000_500.0,
                "by_symbol": {"APEUSDT": ["SELL:reg_up:1"]},
            }
        ),
        encoding="utf-8",
    )
    loaded = load_consumed_map(path=path)
    assert loaded["APEUSDT"]["SELL:reg_up:1"] == 1_700_000_500.0


def test_hard_one_place_never_rearms_same_signal_id() -> None:
    buy = _channel_buy_reg()
    armed, _, event = sync_armed_signal(
        symbol="ESPUSDT",
        regression=buy,
        now=100.0,
        current=None,
        discarded_ids=set(),
    )
    assert event == "armed" and armed is not None
    sid = armed.signal_id
    placed = 1_000.0
    ledger = record_consumed({}, symbol="ESPUSDT", signal_id=sid, placed_at=placed)

    hard = hard_blocked_ids(
        ledger, symbol="ESPUSDT", now=placed + 60, hard_one_place=True
    )
    soft = soft_consumed_ids(
        ledger, symbol="ESPUSDT", now=placed + 60, hard_one_place=True
    )
    assert sid in hard and soft == set()
    blocked, _, ev = sync_armed_signal(
        symbol="ESPUSDT",
        regression=buy,
        now=placed + 60,
        current=None,
        discarded_ids=hard,
    )
    assert blocked is None and ev == "blocked_discarded"

    # Days later — still hard-blocked (no soft re-entry)
    hard2 = hard_blocked_ids(
        ledger, symbol="ESPUSDT", now=placed + 86_400, hard_one_place=True
    )
    soft2 = soft_consumed_ids(
        ledger, symbol="ESPUSDT", now=placed + 86_400, hard_one_place=True
    )
    assert sid in hard2 and soft2 == set()
    still, _, ev2 = sync_armed_signal(
        symbol="ESPUSDT",
        regression=buy,
        now=placed + 86_400,
        current=None,
        discarded_ids=hard2,
    )
    assert still is None and ev2 == "blocked_discarded"


def test_legacy_soft_recheck_when_hard_flag_off() -> None:
    buy = _channel_buy_reg()
    armed, _, event = sync_armed_signal(
        symbol="ESPUSDT",
        regression=buy,
        now=100.0,
        current=None,
        discarded_ids=set(),
    )
    assert event == "armed" and armed is not None
    sid = armed.signal_id
    placed = 1_000.0
    ledger = record_consumed({}, symbol="ESPUSDT", signal_id=sid, placed_at=placed)

    hard = hard_blocked_ids(
        ledger,
        symbol="ESPUSDT",
        now=placed + 60,
        cooldown_sec=600,
        hard_one_place=False,
    )
    soft = soft_consumed_ids(
        ledger,
        symbol="ESPUSDT",
        now=placed + 60,
        cooldown_sec=600,
        hard_one_place=False,
    )
    assert sid in hard and sid not in soft

    hard2 = hard_blocked_ids(
        ledger,
        symbol="ESPUSDT",
        now=placed + 601,
        cooldown_sec=600,
        hard_one_place=False,
    )
    soft2 = soft_consumed_ids(
        ledger,
        symbol="ESPUSDT",
        now=placed + 601,
        cooldown_sec=600,
        hard_one_place=False,
    )
    assert sid not in hard2 and sid in soft2
    rearmed, _, ev2 = sync_armed_signal(
        symbol="ESPUSDT",
        regression=buy,
        now=placed + 601,
        current=None,
        discarded_ids=hard2,
    )
    assert rearmed is not None and rearmed.signal_id == sid and ev2 == "armed"

    ok = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=40, ema_trend="bullish"),
        regression=buy,
        regression_confirm=_zone_confirm(buy, side="BUY"),
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
        armed_side="BUY",
        armed_age_sec=5.0,
    )
    assert ok.ok is True


def test_place_consumes_with_new_timestamp(tmp_path: Path) -> None:
    buy = _channel_buy_reg()
    armed, discarded, _ = sync_armed_signal(
        symbol="ETHUSDT",
        regression=buy,
        now=10.0,
        current=None,
        discarded_ids=set(),
    )
    assert armed is not None
    _, discarded = clear_armed_after_place(armed=armed, discarded_ids=discarded)
    assert armed.signal_id in discarded
    t0 = time.time()
    m = record_consumed({}, symbol="ETHUSDT", signal_id=armed.signal_id, placed_at=t0)
    m = record_consumed(m, symbol="ETHUSDT", signal_id=armed.signal_id, placed_at=t0 + 50)
    assert m["ETHUSDT"][armed.signal_id] == t0 + 50
    path = tmp_path / "c.json"
    save_consumed_map(m, path=path)
    assert load_consumed_map(path=path)["ETHUSDT"][armed.signal_id] == t0 + 50


def test_rearm_still_blocks_hard_ids() -> None:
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
    other = ArmedRegSignal(
        symbol="ETHUSDT",
        side="SELL",
        signal_id="SELL:other:999",
        armed_at=11.0,
        channel_hit="reg_up",
        hit_time=999,
    )
    blocked, _, event = sync_armed_signal(
        symbol="ETHUSDT",
        regression=buy,
        now=20.0,
        current=other,
        discarded_ids={sid},
    )
    assert event == "blocked_discarded"
    assert blocked is None
