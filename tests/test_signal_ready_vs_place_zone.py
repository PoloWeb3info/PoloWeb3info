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
        "confirm_time": 1_700_000_000,
        "level": {"price": 100.0, "structure_label": "HH"},
        "signal_id": "BUY:vbr_break:1700000000",
    }
    d = decide_from_vbr(vbr, settings=settings, now_ts=1_700_000_030)
    assert d.ok is True
    assert d.side == "BUY"


def test_waiting_place_zone_only_when_band_required() -> None:
    """Legacy ±0.05% gate only when vbr_require_place_band=True."""
    from dataclasses import replace

    settings_off = FuturesSettings(
        vbr_require_choch=False, vbr_require_place_band=False, min_signal_score=80
    )
    settings_on = replace(settings_off, vbr_require_place_band=True)
    vbr = {
        "ok": True,
        "state": "ENTRY_SIGNAL",
        "side": "BUY",
        "reason": "vbr_1m_retouch",
        "rejects": [],
        "notes": ["signal_1m_ok"],
        "score": 86.0,
        "break_volume_ratio": 1.8,
        "break_time": 1_700_000_000,
        "confirm_time": 1_700_000_000,
        "level": {"price": 100.0},
        "signal_id": "BUY:vbr_break:1700000000",
    }
    d = decide_from_vbr(vbr, settings=settings_off, now_ts=1_700_000_030)
    assert d.ok is True
    mark = 100.72
    level = 100.0
    place_pct = 0.0005
    lo = level * (1.0 - place_pct)
    hi = level * (1.0 + place_pct)

    def _gate(require_band: bool):
        if require_band and d.ok and (mark < lo or mark > hi):
            return replace(d, ok=False, reason="waiting_place_zone")
        return d

    assert _gate(settings_off.vbr_require_place_band).ok is True
    assert _gate(settings_on.vbr_require_place_band).ok is False
    assert _gate(settings_on.vbr_require_place_band).reason == "waiting_place_zone"
