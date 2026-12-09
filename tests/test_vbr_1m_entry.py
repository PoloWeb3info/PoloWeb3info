"""1m strong-candle entry gate for VBR break + retouch."""

from __future__ import annotations

from futures_ai_bot.analysis.breakout_retest import VbrSnapshot
from futures_ai_bot.analysis.vbr_1m_entry import (
    apply_1m_entry_gate,
    find_1m_retouch_strong,
    is_strong_1m_candle,
)


def _m(i: int, o: float, h: float, l: float, c: float) -> dict:
    return {
        "open_time": 1_700_000_000_000 + i * 60_000,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": 10.0,
    }


def test_strong_bull_and_bear_body() -> None:
    bull = _m(0, 100, 101, 99.9, 100.9)  # body ~0.91 of range
    bear = _m(1, 100, 100.1, 99.0, 99.1)
    assert is_strong_1m_candle(bull, side="BUY") is True
    assert is_strong_1m_candle(bull, side="SELL") is False
    assert is_strong_1m_candle(bear, side="SELL") is True
    assert is_strong_1m_candle(bear, side="BUY") is False
    doj = _m(2, 100, 101, 99, 100.05)
    assert is_strong_1m_candle(doj, side="BUY") is False


def test_entry_demoted_without_1m_strong() -> None:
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
        confirm_tf="1h",
    )
    # Only dojis after break
    candles = [_m(i, 100.2, 100.3, 100.1, 100.22) for i in range(5)]
    out = apply_1m_entry_gate(snap, candles, enabled=True)
    assert out.ok is False
    assert out.reason == "waiting_1m_strong"
    assert "waiting_1m_strong_candle" in out.rejects


def test_entry_confirmed_with_1m_strong() -> None:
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
        _m(0, 100.1, 100.2, 100.0, 100.15),
        _m(1, 100.2, 101.2, 100.15, 101.1),  # strong bull
        _m(2, 101.1, 101.2, 101.0, 101.15),  # forming
    ]
    out = apply_1m_entry_gate(snap, candles, enabled=True)
    assert out.ok is True
    assert out.reason == "vbr_strong_break_1m"
    assert out.confirm_tf == "1m"
    assert out.confirm_time == 1_700_000_000 + 60
    assert any(m.get("text") == "1m" for m in out.markers)


def test_1m_retouch_promotes_waiting_break() -> None:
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
    candles = [
        _m(0, 100.5, 100.7, 100.4, 100.6),
        _m(1, 100.4, 100.5, 99.9, 100.0),  # tags zone
        _m(2, 100.0, 100.9, 99.95, 100.85),  # strong bull bounce
        _m(3, 100.85, 100.9, 100.8, 100.88),
    ]
    out = apply_1m_entry_gate(snap, candles, enabled=True)
    assert out.ok is True
    assert out.reason == "vbr_1m_retouch"
    assert out.state == "ENTRY_SIGNAL"
    assert out.retest_time is not None
    assert find_1m_retouch_strong(
        candles,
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
