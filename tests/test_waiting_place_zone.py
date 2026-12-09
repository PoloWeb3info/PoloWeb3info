"""Live place-ready only when mark is inside VBR ±0.05% after 1m signal."""

from __future__ import annotations

from futures_ai_bot.analysis.breakout_retest import VbrSnapshot
from futures_ai_bot.analysis.decision import decide_from_vbr
from futures_ai_bot.analysis.vbr_1m_entry import apply_1m_entry_gate, in_place_band
from futures_ai_bot.config.settings import FuturesSettings


def _bar(i: int, o: float, h: float, l: float, c: float) -> dict:
    return {
        "open_time": 1_700_000_000_000 + i * 60_000,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": 10.0,
    }


def test_1m_signal_ok_but_place_band_rejects_far_mark() -> None:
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
    import time

    now_ms = int(time.time() * 1000)

    def _now_bar(mins_ago: int, o: float, h: float, l: float, c: float) -> dict:
        return {
            "open_time": now_ms - mins_ago * 60_000,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": 10.0,
        }

    candles = [
        _now_bar(2, 100.0, 100.1, 99.9, 100.05),
        _now_bar(1, 100.1, 100.2, 100.05, 100.12),
        _now_bar(0, 100.1, 100.5, 100.05, 100.42),  # strong forming / this minute
    ]
    gated = apply_1m_entry_gate(snap, candles, enabled=True, max_place_pct=0.0005)
    assert gated.ok is True
    assert "signal_1m_ok" in gated.notes
    # Place helper rejects far mark
    assert in_place_band(100.42, level_px=100.0, max_place_pct=0.0005) is False
    assert in_place_band(100.04, level_px=100.0, max_place_pct=0.0005) is True


def test_decide_from_vbr_passes_1m_signal() -> None:
    settings = FuturesSettings(vbr_require_choch=False, min_signal_score=80)
    vbr = {
        "ok": True,
        "state": "ENTRY_SIGNAL",
        "side": "BUY",
        "reason": "vbr_1m_retouch",
        "rejects": [],
        "notes": ["break_ok", "signal_1m_ok", "signal_1m_ok"],
        "score": 84.0,
        "break_volume_ratio": 1.8,
        "break_time": 1_700_000_000,
        "confirm_time": 1_700_000_000,
        "level": {"price": 100.0},
    }
    d = decide_from_vbr(vbr, settings=settings, now_ts=1_700_000_030)
    assert d.ok is True
    assert "1m candle" in d.honesty or "60s" in d.honesty
    assert "15m" in d.honesty
