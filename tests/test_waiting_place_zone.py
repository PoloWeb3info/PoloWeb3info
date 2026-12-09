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
    candles = [
        _bar(0, 100.0, 100.1, 99.9, 100.05),
        _bar(1, 100.1, 100.5, 100.05, 100.42),  # strong 1m far from level
        _bar(2, 100.4, 100.5, 100.3, 100.45),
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
        "notes": ["break_ok", "signal_1m_ok", "place_when_in_0.05pct_band"],
        "score": 84.0,
        "break_volume_ratio": 1.8,
        "break_time": 1_700_000_000,
        "level": {"price": 100.0},
    }
    d = decide_from_vbr(vbr, settings=settings, now_ts=1_700_001_000)
    assert d.ok is True
    assert "1m strong" in d.honesty or "instant" in d.honesty
    assert "15m" in d.honesty
