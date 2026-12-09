"""±0.05% place band OFF — 1m confirm is place-ready immediately."""

from __future__ import annotations

from dataclasses import replace

from futures_ai_bot.analysis.decision import decide_from_vbr
from futures_ai_bot.config.settings import FuturesSettings, load_settings


def test_require_place_band_defaults_off() -> None:
    s = FuturesSettings()
    assert s.vbr_require_place_band is False


def test_1m_signal_stays_place_ready_when_far_from_level() -> None:
    settings = FuturesSettings(
        vbr_require_choch=False,
        vbr_require_place_band=False,
        min_signal_score=80,
    )
    vbr = {
        "ok": True,
        "state": "ENTRY_SIGNAL",
        "side": "BUY",
        "reason": "vbr_1m_retouch",
        "rejects": [],
        "notes": ["break_ok", "signal_1m_ok", "1m_confirm_signal"],
        "score": 88.0,
        "break_volume_ratio": 4.5,
        "break_time": 1_700_000_000,
        "confirm_time": 1_700_000_000,
        "level": {"price": 0.004148, "structure_label": "HH"},
        "signal_id": "BUY:vbr_break:1700000000",
    }
    d = decide_from_vbr(vbr, settings=settings, now_ts=1_700_000_030)
    assert d.ok is True
    # Simulate hub: band gate skipped when require_place_band=False
    mark = 0.004167  # ~0.46% away — would have blocked under old ±0.05%
    level = 0.004148
    require_band = settings.vbr_require_place_band
    place_pct = 0.0005 if require_band else 0.0
    gated = d
    if require_band and place_pct > 0:
        lo = level * (1 - place_pct)
        hi = level * (1 + place_pct)
        if mark < lo or mark > hi:
            gated = replace(d, ok=False, reason="waiting_place_zone")
    assert gated.ok is True
    assert gated.reason != "waiting_place_zone"
    assert "1m candle" in d.honesty or "60s" in d.honesty


def test_env_can_reenable_place_band(monkeypatch) -> None:
    monkeypatch.setenv("VBR_REQUIRE_PLACE_BAND", "1")
    s = load_settings()
    assert s.vbr_require_place_band is True
