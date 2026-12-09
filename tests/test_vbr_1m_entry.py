"""5m strong-candle entry gate for VBR break + retouch."""

from __future__ import annotations

from futures_ai_bot.analysis.breakout_retest import VbrSnapshot
from futures_ai_bot.analysis.vbr_1m_entry import (
    apply_1m_entry_gate,
    find_retouch_strong,
    is_strong_candle,
)


def _bar(i: int, o: float, h: float, l: float, c: float, *, step_ms: int = 300_000) -> dict:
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
    assert is_strong_candle(bear, side="SELL") is True


def test_break_demoted_without_5m_strong() -> None:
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
    assert out.reason == "waiting_5m_confirm"


def test_break_confirmed_with_5m_strong() -> None:
    snap = VbrSnapshot(
        ok=True,
        state="ENTRY_SIGNAL",
        side="BUY",
        reason="vbr_strong_break",
        notes=("break_ok",),
        score=88.0,
        break_time=1_700_000_000,
        zone_low=100.0,
        zone_high=100.5,
        level={"price": 100.0, "time": 1_699_999_000},
        markers=[],
    )
    candles = [
        _bar(0, 100.05, 100.15, 100.0, 100.12),
        _bar(1, 100.12, 100.45, 100.1, 100.42),  # strong, still inside zone
        _bar(2, 100.42, 100.48, 100.4, 100.45),
    ]
    out = apply_1m_entry_gate(snap, candles, enabled=True)
    assert out.ok is True
    assert out.reason == "vbr_strong_break_5m"
    assert out.confirm_tf == "5m"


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
        zone_high=100.5,
        level={"price": 100.0, "time": 1_699_999_000},
        markers=[],
    )
    weak = [_bar(i, 100.2, 100.3, 100.1, 100.22) for i in range(4)]
    out = apply_1m_entry_gate(snap, [], candles_retouch=weak, enabled=True)
    assert out.ok is False
    assert out.reason == "waiting_5m_confirm"

    strong = [
        _bar(0, 100.05, 100.15, 99.95, 100.1),
        _bar(1, 100.0, 100.32, 99.98, 100.30),  # strong bounce inside zone
        _bar(2, 100.28, 100.32, 100.2, 100.3),
    ]
    out2 = apply_1m_entry_gate(snap, [], candles_retouch=strong, enabled=True)
    assert out2.ok is True
    assert out2.reason == "vbr_retest_hold_5m"
    assert out2.confirm_tf == "5m"


def test_5m_retouch_promotes_waiting_break() -> None:
    import time

    now_ms = int(time.time() * 1000)
    step = 300_000

    def _recent(i: int, o: float, h: float, l: float, c: float) -> dict:
        return {
            "open_time": now_ms - (4 - i) * step,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": 10.0,
        }

    break_ts = int((now_ms - 5 * step) / 1000)
    snap = VbrSnapshot(
        ok=False,
        state="BREAK_WATCH",
        side="BUY",
        reason="vbr_waiting_retest",
        notes=("break_ok",),
        break_time=break_ts,
        break_volume_ratio=1.8,
        atr=1.0,
        zone_low=99.8,
        zone_high=100.2,
        level={"price": 100.0, "time": break_ts - 3600},
        markers=[],
    )
    candles = [
        _recent(0, 100.5, 100.7, 100.4, 100.6),
        _recent(1, 100.4, 100.5, 99.85, 100.05),  # tags HH band
        _recent(2, 100.05, 100.55, 100.0, 100.40),  # strong bounce reclaim near level
        _recent(3, 100.40, 100.45, 100.35, 100.42),  # forming
    ]
    out = apply_1m_entry_gate(
        snap,
        candles,
        candles_retouch=candles,
        enabled=True,
        retouch_body_frac=0.45,
        retouch_touch_pct=0.004,
    )
    assert out.ok is True
    assert out.reason == "vbr_5m_retouch"
    assert out.confirm_tf == "5m"
    assert "fresh_retouch" in out.notes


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
