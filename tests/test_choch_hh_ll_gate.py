"""CHoCH place confirm requires HH (BUY) / LL (SELL) when VBR_REQUIRE_HH_LL."""

from __future__ import annotations

from futures_ai_bot.analysis.choch_chart import choch_confirms_vbr_side
from futures_ai_bot.analysis.decision import decide_from_vbr
from futures_ai_bot.config.settings import FuturesSettings


def test_choch_hh_confirms_buy() -> None:
    overlay = {
        "events": [
            {
                "event_type": "CHoCH",
                "direction": "bullish",
                "level": 1.25,
                "open_time": 1_700_000_100,
                "structure_label": "HH",
            }
        ]
    }
    got = choch_confirms_vbr_side(
        overlay, side="BUY", now_ts=1_700_000_200, max_age_sec=72 * 3600, require_hh_ll=True
    )
    assert got["ok"] is True
    assert got["structure_label"] == "HH"


def test_choch_lh_rejects_buy_place() -> None:
    overlay = {
        "events": [
            {
                "event_type": "CHoCH",
                "direction": "bullish",
                "level": 1.1,
                "open_time": 1_700_000_100,
                "structure_label": "LH",
            }
        ]
    }
    got = choch_confirms_vbr_side(
        overlay, side="BUY", now_ts=1_700_000_200, max_age_sec=72 * 3600, require_hh_ll=True
    )
    assert got["ok"] is False
    assert got["reason"] == "choch_level_not_hh"


def test_choch_ll_confirms_sell() -> None:
    overlay = {
        "events": [
            {
                "event_type": "CHoCH",
                "direction": "bearish",
                "level": 0.9,
                "open_time": 1_700_000_100,
                "structure_label": "LL",
            }
        ]
    }
    got = choch_confirms_vbr_side(
        overlay, side="SELL", now_ts=1_700_000_200, max_age_sec=72 * 3600, require_hh_ll=True
    )
    assert got["ok"] is True
    assert got["structure_label"] == "LL"


def test_decide_rejects_choch_on_lh() -> None:
    settings = FuturesSettings(
        vbr_require_choch=True, vbr_require_hh_ll=True, min_signal_score=80
    )
    vbr = {
        "ok": True,
        "state": "ENTRY_SIGNAL",
        "side": "BUY",
        "reason": "vbr_strong_break",
        "rejects": [],
        "notes": ["break_ok", "hh_ll_ok"],
        "score": 90.0,
        "break_volume_ratio": 2.0,
        "break_time": 1_700_000_000,
    }
    overlay = {
        "events": [
            {
                "event_type": "CHoCH",
                "direction": "bullish",
                "level": 1.0,
                "open_time": 1_699_999_000,
                "structure_label": "LH",
            }
        ]
    }
    d = decide_from_vbr(vbr, settings=settings, choch_overlay=overlay, now_ts=1_700_001_000)
    assert d.ok is False
    assert d.reason == "choch_level_not_hh"


def test_legacy_choch_ok_when_hh_ll_off() -> None:
    overlay = {
        "events": [
            {
                "event_type": "CHoCH",
                "direction": "bullish",
                "level": 1.25,
                "open_time": 1_700_000_100,
                "structure_label": "LH",
            }
        ]
    }
    got = choch_confirms_vbr_side(
        overlay, side="BUY", now_ts=1_700_000_200, max_age_sec=72 * 3600, require_hh_ll=False
    )
    assert got["ok"] is True
