"""1m confirm = Signal feed; ±0.05% band is place-only (not Signal suppress)."""

from __future__ import annotations

from futures_ai_bot.analysis.decision import decide_from_vbr
from futures_ai_bot.config.settings import FuturesSettings


def test_decide_marks_1m_signal_ok_without_place_band() -> None:
    settings = FuturesSettings(vbr_require_choch=False, min_signal_score=80)
    vbr = {
        "ok": True,
        "state": "ENTRY_SIGNAL",
        "side": "BUY",
        "reason": "vbr_1m_retouch",
        "rejects": [],
        "notes": ["break_ok", "signal_1m_ok", "place_when_in_0.05pct_band"],
        "score": 88.0,
        "break_volume_ratio": 1.9,
        "break_time": 1_700_000_000,
        "level": {"price": 100.0, "structure_label": "HH"},
        "signal_id": "BUY:vbr_break:1700000000",
    }
    d = decide_from_vbr(vbr, settings=settings, now_ts=1_700_001_000)
    assert d.ok is True
    assert d.side == "BUY"


def test_waiting_place_zone_still_signal_ready_semantics() -> None:
    """Hub zeros decision.ok for place band, but signal_ready must stay true.

    Mirrors the live bug: Signal tab stayed empty while 4 pairs sat in
    waiting_place_zone after 1m confirm + MTF aligned.
    """
    settings = FuturesSettings(vbr_require_choch=False, min_signal_score=80)
    vbr = {
        "ok": True,
        "state": "ENTRY_SIGNAL",
        "side": "BUY",
        "reason": "vbr_1m_retouch",
        "rejects": [],
        "notes": ["signal_1m_ok", "place_when_in_0.05pct_band"],
        "score": 86.0,
        "break_volume_ratio": 1.8,
        "break_time": 1_700_000_000,
        "level": {"price": 100.0},
        "signal_id": "BUY:vbr_break:1700000000",
    }
    d = decide_from_vbr(vbr, settings=settings, now_ts=1_700_001_000)
    assert d.ok is True
    # Simulate hub place-band gate
    from dataclasses import replace

    mark = 100.72  # 0.72% away — outside ±0.05%
    level = 100.0
    place_pct = 0.0005
    lo = level * (1.0 - place_pct)
    hi = level * (1.0 + place_pct)
    signal_ready = bool(d.ok and d.side in {"BUY", "SELL"})
    if d.ok and (mark < lo or mark > hi):
        gated = replace(
            d,
            ok=False,
            reason="waiting_place_zone",
            tier="watch",
            rejects=("waiting_place_zone", "place_when_in_0.05pct_band"),
            soft_notes=tuple([*d.soft_notes, "signal_1m_ok", "waiting_place_zone"]),
        )
    else:
        gated = d
    assert signal_ready is True
    assert gated.ok is False
    assert gated.reason == "waiting_place_zone"
    assert "signal_1m_ok" in gated.soft_notes
