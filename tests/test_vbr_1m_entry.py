"""1m break + 5m retouch entry gate for VBR."""

from __future__ import annotations

from futures_ai_bot.analysis.breakout_retest import VbrSnapshot
from futures_ai_bot.analysis.vbr_1m_entry import (
    apply_1m_entry_gate,
    find_retouch_strong,
    is_strong_candle,
)


def _bar(i: int, o: float, h: float, l: float, c: float, *, step_ms: int = 60_000) -> dict:
    return {
        "open_time": 1_700_000_000_000 + i * step_ms,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": 10.0,
    }


def test_strong_bull_and_bear_body() -> None:
    bull = _bar(0, 100, 101, 99.9, 100.9)
    bear = _bar(1, 100, 100.1, 99.0, 99.1)
    assert is_strong_candle(bull, side="BUY") is True
    assert is_strong_candle(bull, side="SELL") is False
    assert is_strong_candle(bear, side="SELL") is True
    assert is_strong_candle(bear, side="BUY") is False


def test_break_demoted_without_1m_strong() -> None:
    snap = VbrSnapshot(
        ok=True,
        state="ENTRY_SIGNAL",
        side="BUY",
        reason="vbr_strong_break",
        notes=("break_ok",),
        score=88.0,
        break_time=1_700_000_000,
        zone_low=99.0,
        zone_high=100.0,
        level={"price": 100.0, "time": 1_699_999_000},
    )
    candles = [_bar(i, 100.2, 100.3, 100.1, 100.22) for i in range(5)]
    out = apply_1m_entry_gate(snap, candles, enabled=True)
    assert out.ok is False
    assert out.reason == "waiting_1m_strong"


def test_break_confirmed_with_1m_strong() -> None:
    snap = VbrSnapshot(
        ok=True,
        state="ENTRY_SIGNAL",
        side="BUY",
        reason="vbr_strong_break",
        notes=("break_ok",),
        score=88.0,
        break_time=1_700_000_000,
        zone_low=99.0,
        zone_high=100.0,
        level={"price": 100.0, "time": 1_699_999_000},
        markers=[],
    )
    candles = [
        _bar(0, 100.1, 100.2, 100.0, 100.15),
        _bar(1, 100.2, 101.2, 100.15, 101.1),
        _bar(2, 101.1, 101.2, 101.0, 101.15),
    ]
    out = apply_1m_entry_gate(snap, candles, enabled=True)
    assert out.ok is True
    assert out.reason == "vbr_strong_break_1m"
    assert out.confirm_tf == "1m"


def test_retest_hold_needs_5m_confirm() -> None:
    snap = VbrSnapshot(
        ok=True,
        state="ENTRY_SIGNAL",
        side="BUY",
        reason="vbr_retest_hold",
        notes=("break_ok", "retest_hold"),
        score=88.0,
        break_time=1_700_000_000,
        zone_low=99.8,
        zone_high=100.2,
        level={"price": 100.0, "time": 1_699_999_000},
        markers=[],
    )
    weak_5m = [_bar(i, 100.2, 100.3, 100.1, 100.22, step_ms=300_000) for i in range(4)]
    out = apply_1m_entry_gate(snap, [], candles_retouch=weak_5m, enabled=True)
    assert out.ok is False
    assert out.reason == "waiting_5m_confirm"

    strong_5m = [
        _bar(0, 100.2, 100.3, 100.1, 100.22, step_ms=300_000),
        _bar(1, 100.2, 101.2, 100.1, 101.05, step_ms=300_000),
        _bar(2, 101.0, 101.1, 100.9, 101.05, step_ms=300_000),
    ]
    out2 = apply_1m_entry_gate(snap, [], candles_retouch=strong_5m, enabled=True)
    assert out2.ok is True
    assert out2.reason == "vbr_retest_hold_5m"
    assert out2.confirm_tf == "5m"


def test_5m_retouch_promotes_waiting_break() -> None:
    snap = VbrSnapshot(
        ok=False,
        state="BREAK_WATCH",
        side="BUY",
        reason="vbr_waiting_retest",
        notes=("break_ok",),
        break_time=1_700_000_000,
        break_volume_ratio=1.8,
        zone_low=99.8,
        zone_high=100.2,
        level={"price": 100.0, "time": 1_699_999_000},
        markers=[],
    )
    candles_5m = [
        _bar(0, 100.5, 100.7, 100.4, 100.6, step_ms=300_000),
        _bar(1, 100.4, 100.5, 99.9, 100.0, step_ms=300_000),
        _bar(2, 100.0, 100.9, 99.95, 100.85, step_ms=300_000),
        _bar(3, 100.85, 100.9, 100.8, 100.88, step_ms=300_000),
    ]
    out = apply_1m_entry_gate(
        snap, [], candles_retouch=candles_5m, enabled=True, retouch_tf="5m"
    )
    assert out.ok is True
    assert out.reason == "vbr_5m_retouch"
    assert out.confirm_tf == "5m"
    assert find_retouch_strong(
        candles_5m,
        side="BUY",
        after_ts=1_700_000_000,
        zone_low=99.8,
        zone_high=100.2,
    )


def test_gate_disabled_passthrough() -> None:
    snap = VbrSnapshot(
        ok=True,
        state="ENTRY_SIGNAL",
        side="SELL",
        reason="vbr_strong_break",
        break_time=1_700_000_000,
    )
    out = apply_1m_entry_gate(snap, [], enabled=False)
    assert out.ok is True
    assert out.reason == "vbr_strong_break"
