"""1m strong-candle SIGNAL gate; ±0.05% is place-only (hub)."""

from __future__ import annotations

from futures_ai_bot.analysis.breakout_retest import VbrSnapshot
from futures_ai_bot.analysis.vbr_1m_entry import (
    apply_1m_entry_gate,
    in_place_band,
    is_strong_candle,
)


def _bar(mins_ago: int, o: float, h: float, l: float, c: float, *, step_ms: int = 60_000) -> dict:
    """1m bar that opened ``mins_ago`` minutes before now (0 = forming)."""
    import time

    now_ms = int(time.time() * 1000)
    return {
        "open_time": now_ms - max(0, int(mins_ago)) * step_ms,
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


def test_place_band_is_hard_005_pct() -> None:
    assert in_place_band(100.04, level_px=100.0, max_place_pct=0.0005) is True
    assert in_place_band(100.06, level_px=100.0, max_place_pct=0.0005) is False
    assert in_place_band(99.94, level_px=100.0, max_place_pct=0.0005) is False


def test_break_demoted_without_1m_strong() -> None:
    snap = VbrSnapshot(
        ok=True,
        state="ENTRY_SIGNAL",
        side="BUY",
        reason="vbr_strong_break",
        notes=("break_ok",),
        score=88.0,
        break_time=1_700_000_000,
        zone_low=99.95,
        zone_high=100.05,
        level={"price": 100.0, "time": 1_699_999_000},
    )
    candles = [_bar(4 - i, 100.01, 100.02, 100.0, 100.015) for i in range(5)]
    out = apply_1m_entry_gate(snap, candles, enabled=True, max_place_pct=0.0005)
    assert out.ok is False
    assert out.reason == "waiting_1m_strong"


def test_break_confirmed_with_1m_strong_near_level() -> None:
    snap = VbrSnapshot(
        ok=True,
        state="ENTRY_SIGNAL",
        side="BUY",
        reason="vbr_strong_break",
        notes=("break_ok",),
        score=88.0,
        break_time=1_700_000_000,
        zone_low=99.95,
        zone_high=100.05,
        level={"price": 100.0, "time": 1_699_999_000},
        markers=[],
    )
    candles = [
        _bar(2, 100.0, 100.02, 99.98, 100.01),
        _bar(1, 100.0, 100.03, 99.99, 100.02),
        _bar(0, 100.0, 100.05, 99.99, 100.04),  # strong forming 1m
    ]
    out = apply_1m_entry_gate(snap, candles, enabled=True, max_place_pct=0.0005)
    assert out.ok is True
    assert out.reason == "vbr_strong_break_1m"
    assert out.confirm_tf == "1m"
    assert "signal_1m_ok" in out.notes
    assert "place_same_1m_candle" in out.notes


def test_break_signals_1m_strong_even_outside_005() -> None:
    """1m close outside ±0.05% still signals; place gate is separate."""
    snap = VbrSnapshot(
        ok=True,
        state="ENTRY_SIGNAL",
        side="BUY",
        reason="vbr_strong_break",
        notes=("break_ok",),
        score=88.0,
        break_time=1_700_000_000,
        zone_low=99.95,
        zone_high=100.05,
        level={"price": 100.0, "time": 1_699_999_000},
        markers=[],
    )
    candles = [
        _bar(2, 100.0, 100.1, 99.9, 100.05),
        _bar(1, 100.1, 100.2, 100.05, 100.15),
        _bar(0, 100.1, 100.5, 100.05, 100.42),  # strong forming, 0.42% away
    ]
    out = apply_1m_entry_gate(snap, candles, enabled=True, max_place_pct=0.0005)
    assert out.ok is True
    assert out.reason == "vbr_strong_break_1m"
    assert "signal_1m_ok" in out.notes
    assert "place_same_1m_candle" in out.notes
    # Place helper still rejects that far mark
    assert in_place_band(100.42, level_px=100.0, max_place_pct=0.0005) is False


def test_retest_hold_needs_1m_confirm() -> None:
    snap = VbrSnapshot(
        ok=True,
        state="ENTRY_SIGNAL",
        side="BUY",
        reason="vbr_retest_hold",
        notes=("break_ok", "retest_hold"),
        score=88.0,
        break_time=1_700_000_000,
        zone_low=99.95,
        zone_high=100.05,
        level={"price": 100.0, "time": 1_699_999_000},
        markers=[],
    )
    weak = [_bar(3 - i, 100.01, 100.02, 100.0, 100.015) for i in range(4)]
    out = apply_1m_entry_gate(snap, [], candles_retouch=weak, enabled=True, max_place_pct=0.0005)
    assert out.ok is False
    assert out.reason == "waiting_1m_strong"

    strong = [
        _bar(2, 100.0, 100.02, 99.98, 100.01),
        _bar(1, 100.0, 100.03, 99.98, 100.02),
        _bar(0, 99.98, 100.05, 99.97, 100.04),  # strong bounce this minute
    ]
    out2 = apply_1m_entry_gate(snap, [], candles_retouch=strong, enabled=True, max_place_pct=0.0005)
    assert out2.ok is True
    assert out2.reason == "vbr_retest_hold_1m"
    assert out2.confirm_tf == "1m"


def test_1m_retouch_promotes_waiting_break() -> None:
    import time

    now_ms = int(time.time() * 1000)
    step = 60_000

    def _recent(mins_ago: int, o: float, h: float, l: float, c: float) -> dict:
        return {
            "open_time": now_ms - mins_ago * step,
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
        zone_low=99.95,
        zone_high=100.05,
        level={"price": 100.0, "time": break_ts - 3600},
        markers=[],
    )
    candles = [
        _recent(2, 100.2, 100.3, 100.1, 100.2),
        _recent(1, 100.1, 100.15, 99.97, 100.0),  # tags HH (~1m)
        _recent(0, 100.0, 100.06, 99.98, 100.04),  # strong forming / this minute
    ]
    out = apply_1m_entry_gate(
        snap,
        candles,
        candles_retouch=candles,
        enabled=True,
        retouch_body_frac=0.45,
        retouch_touch_pct=0.004,
        max_place_pct=0.0005,
    )
    assert out.ok is True
    assert out.reason == "vbr_1m_retouch"
    assert out.confirm_tf == "1m"
    assert "fresh_retouch" in out.notes
    assert "signal_1m_ok" in out.notes
    assert "place_same_1m_candle" in out.notes


def test_newest_retouch_wins_over_stale() -> None:
    """Oldest bounce must not starve a fresh 1m confirm at level."""
    import time

    now_ms = int(time.time() * 1000)
    step = 60_000

    def _t(mins_ago: int, o: float, h: float, l: float, c: float) -> dict:
        return {
            "open_time": now_ms - mins_ago * step,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": 10.0,
        }

    break_ts = int((now_ms - 90 * step) / 1000)
    snap = VbrSnapshot(
        ok=False,
        state="BREAK_WATCH",
        side="BUY",
        reason="vbr_waiting_retest",
        notes=("break_ok",),
        break_time=break_ts,
        break_volume_ratio=2.0,
        atr=1.0,
        zone_low=99.95,
        zone_high=100.05,
        level={"price": 100.0, "time": break_ts - 3600},
        markers=[],
    )
    candles = [
        _t(80, 100.1, 100.2, 99.96, 100.04),  # old strong retouch (stale)
        _t(70, 100.1, 100.15, 100.0, 100.1),
        _t(1, 100.05, 100.1, 99.97, 100.0),  # fresh tag
        _t(0, 100.0, 100.06, 99.98, 100.04),  # fresh strong this minute
    ]
    out = apply_1m_entry_gate(
        snap,
        candles,
        candles_retouch=candles,
        enabled=True,
        retouch_body_frac=0.45,
        retouch_touch_pct=0.004,
        max_place_pct=0.0005,
        lookback_retouch=90,
        signal_max_age_sec=60,
    )
    assert out.ok is True, (out.reason, out.rejects, out.notes)
    assert out.reason == "vbr_1m_retouch"
    assert "fresh_retouch" in out.notes
    # Confirm must be this-minute candle, not the 80m-old one
    assert out.confirm_time is not None
    assert abs(float(time.time()) - float(out.confirm_time)) < 60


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


def test_human_mode_waits_when_extended() -> None:
    """Human path must not tip-chase a 1m confirm far above HH."""
    import time

    now_ms = int(time.time() * 1000)
    step = 60_000
    break_ts = int((now_ms - 5 * step) / 1000)
    snap = VbrSnapshot(
        ok=False,
        state="BREAK_WATCH",
        side="BUY",
        reason="vbr_waiting_retest",
        notes=("break_ok",),
        break_time=break_ts,
        break_volume_ratio=2.0,
        atr=1.0,
        zone_low=99.95,
        zone_high=100.05,
        level={"price": 100.0, "time": break_ts - 3600},
        markers=[],
    )
    candles = [
        {
            "open_time": now_ms - step,
            "open": 100.8,
            "high": 101.0,
            "low": 100.7,
            "close": 100.95,
            "volume": 10,
        },
        {
            "open_time": now_ms,
            "open": 100.9,
            "high": 101.1,
            "low": 100.85,
            "close": 101.05,
            "volume": 10,
        },
    ]
    out = apply_1m_entry_gate(
        snap,
        candles,
        enabled=True,
        human_mode=True,
        human_zone_pct=0.8,
        mark=101.05,
        lookback_retouch=6,
        signal_max_age_sec=120,
    )
    assert out.ok is False
    assert out.reason == "waiting_pullback_to_level"
    assert "waiting_human_zone" in out.notes


def test_human_mode_places_when_in_zone_strong_1m() -> None:
    """Once mark is near HH, a fresh strong 1m is enough (no tip chase)."""
    import time

    now_ms = int(time.time() * 1000)
    step = 60_000
    break_ts = int((now_ms - 10 * step) / 1000)
    snap = VbrSnapshot(
        ok=False,
        state="BREAK_WATCH",
        side="BUY",
        reason="waiting_pullback_to_level",
        notes=("break_ok", "waiting_human_zone"),
        break_time=break_ts,
        break_volume_ratio=2.0,
        atr=1.0,
        zone_low=99.9,
        zone_high=100.1,
        level={"price": 100.0, "time": break_ts - 3600},
        markers=[],
    )
    candles = [
        {
            "open_time": now_ms - step,
            "open": 100.2,
            "high": 100.3,
            "low": 100.05,
            "close": 100.1,
            "volume": 10,
        },
        {
            "open_time": now_ms,
            "open": 100.0,
            "high": 100.08,
            "low": 99.97,
            "close": 100.06,
            "volume": 10,
        },
    ]
    out = apply_1m_entry_gate(
        snap,
        candles,
        enabled=True,
        human_mode=True,
        human_zone_pct=0.8,
        mark=100.06,
        lookback_retouch=6,
        retouch_body_frac=0.45,
        signal_max_age_sec=120,
    )
    assert out.ok is True, (out.reason, out.rejects, out.notes)
    assert out.reason == "vbr_1m_human_zone"
    assert "human_in_zone_1m" in out.notes
    assert "signal_1m_ok" in out.notes
