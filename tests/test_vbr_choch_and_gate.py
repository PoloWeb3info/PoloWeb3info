"""VBR place requires same-side CHoCH when VBR_REQUIRE_CHOCH is on."""

from __future__ import annotations

from futures_ai_bot.analysis.choch_chart import choch_confirms_vbr_side
from futures_ai_bot.analysis.decision import decide_from_vbr
from futures_ai_bot.config.settings import FuturesSettings


def _vbr_ok(side: str = "BUY", *, confirm_time: int = 1_700_000_980) -> dict:
    return {
        "ok": True,
        "state": "ENTRY_SIGNAL",
        "side": side,
        "reason": "vbr_retest_hold",
        "rejects": [],
        "notes": ["break_ok", "retest_hold"],
        "score": 88.0,
        "break_volume_ratio": 1.7,
        "break_time": 1_700_000_000,
        "confirm_time": confirm_time,
    }


def test_choch_confirms_same_side() -> None:
    overlay = {
        "events": [
            {"event_type": "CHoCH", "direction": "bullish", "level": 1.25, "open_time": 1_700_000_100}
        ],
        "active": {"price": 1.25, "direction": "bullish", "side": "BUY", "time": 1_700_000_100},
    }
    got = choch_confirms_vbr_side(overlay, side="BUY", now_ts=1_700_000_200, max_age_sec=72 * 3600,
        require_hh_ll=False,
    )
    assert got["ok"] is True
    assert got["level"] == 1.25


def test_choch_rejects_against_side() -> None:
    overlay = {
        "events": [
            {"event_type": "CHoCH", "direction": "bearish", "level": 1.1, "open_time": 1_700_000_100}
        ]
    }
    got = choch_confirms_vbr_side(overlay, side="BUY", now_ts=1_700_000_200, max_age_sec=72 * 3600,
        require_hh_ll=False,
    )
    assert got["ok"] is False
    assert got["reason"] == "choch_against_side"


def test_newest_choch_wins_not_older_same_side() -> None:
    """Older bearish must not confirm SELL if newest CHoCH is bullish."""
    overlay = {
        "events": [
            {"event_type": "CHoCH", "direction": "bearish", "level": 1.0, "open_time": 1_700_000_000},
            {"event_type": "CHoCH", "direction": "bullish", "level": 1.2, "open_time": 1_700_000_500},
        ],
        "active": {"price": 1.2, "direction": "bullish", "side": "BUY", "time": 1_700_000_500},
    }
    sell = choch_confirms_vbr_side(overlay, side="SELL", now_ts=1_700_000_600, max_age_sec=72 * 3600,
        require_hh_ll=False,
    )
    assert sell["ok"] is False
    assert sell["reason"] == "choch_against_side"
    buy = choch_confirms_vbr_side(overlay, side="BUY", now_ts=1_700_000_600, max_age_sec=72 * 3600,
        require_hh_ll=False,
    )
    assert buy["ok"] is True
    assert buy["level"] == 1.2


def test_decide_requires_choch_when_enabled() -> None:
    settings = FuturesSettings(vbr_require_choch=True, vbr_require_hh_ll=False, min_signal_score=80)
    now = 1_700_001_000
    rejected = decide_from_vbr(
        _vbr_ok("BUY", confirm_time=now - 10),
        settings=settings,
        choch_overlay={"events": []},
        now_ts=now,
    )
    assert rejected.ok is False
    assert rejected.reason == "missing_choch_confirm"

    overlay = {
        "events": [
            {"event_type": "CHoCH", "direction": "bullish", "level": 0.5, "open_time": 1_699_999_000}
        ]
    }
    ok = decide_from_vbr(
        _vbr_ok("BUY", confirm_time=now - 10),
        settings=settings,
        choch_overlay=overlay,
        now_ts=now,
    )
    assert ok.ok is True
    assert ok.reason == "vbr_choch_confirmed"
    assert ok.mtf_reason == "vbr_choch_and"


def test_decide_skips_choch_when_disabled() -> None:
    settings = FuturesSettings(vbr_require_choch=False, min_signal_score=80)
    now = 1_700_001_000
    ok = decide_from_vbr(
        _vbr_ok("SELL", confirm_time=now - 5),
        settings=settings,
        choch_overlay={"events": []},
        now_ts=now,
    )
    assert ok.ok is True
    assert ok.reason == "vbr_retest_hold"
