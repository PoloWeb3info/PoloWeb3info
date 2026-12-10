"""Upgrade 2 — Late Entry Protection."""

from ai_futures_pro.decision.late_entry import (
    LATE_ENTRY,
    MissedEntryTracker,
    entry_extension_atr,
    nearest_support_resistance,
    run_late_entry_protection,
)


def _base_long(*, last: float, ema: float = 100.0, atr: float = 1.0, **extra):
    rep = {
        "symbol": "BTCUSDT",
        "decision": "LONG",
        "last_close": last,
        "technical": {"indicators": {"rsi14": 55.0, "ema21": ema, "atr14": atr}},
        "market_structure": {
            "bias": "bullish",
            "labels": ["HL", "HH"],
            "levels": {
                "last_hl": ema - atr * 0.2,
                "last_hh": last + atr * 2,
                "last_ll": ema - atr,
                "last_lh": last + atr,
            },
        },
        "candle_behavior": {
            "location": {"zone": "mid_range"},
            "anatomy": {
                "open": last - atr * 0.1,
                "high": last + atr * 0.05,
                "low": last - atr * 0.15,
                "close": last,
                "body_frac": 0.35,
                "side": "bull",
                "range": atr * 0.2,
            },
        },
        "pattern_context": {"zone": "mid_range"},
        "multi_timeframe": {"classification": {"gates": {}, "narrative": []}},
        "anatomy": {
            "open": last - atr * 0.1,
            "high": last + atr * 0.05,
            "low": last - atr * 0.15,
            "close": last,
            "body_frac": 0.35,
            "side": "bull",
            "range": atr * 0.2,
        },
        "analysis_on_closed_bars": True,
        "primary_candle_closed": True,
        "entry_candle_closed": True,
    }
    rep.update(extra)
    return rep


def test_long_already_far_is_late_entry_block():
    # Price 2.2 ATR above EMA/HL without pullback confirm → WAIT
    rep = _base_long(last=102.2, ema=100.0, atr=1.0)
    out = run_late_entry_protection(rep, decision="LONG")
    assert out["late"] is True
    assert out["status"] == "late_entry_block"
    assert out["ok"] is False
    assert out["decision"] == "WAIT"
    assert any(
        b["id"] in {"late_entry_no_pullback_confirm", "price_already_far_atr"}
        for b in out["blocks"]
    )


def test_hard_extension_blocks_even_with_confirm():
    rep = _base_long(
        last=103.0,
        ema=100.0,
        atr=1.0,
        candle_behavior={
            "location": {"zone": "demand", "near_demand": True},
            "anatomy": {
                "open": 102.8,
                "high": 103.1,
                "low": 102.7,
                "close": 103.0,
                "body_frac": 0.4,
                "side": "bull",
                "range": 0.4,
            },
        },
        pattern_context={"zone": "demand", "usable": True, "bias": "bull"},
    )
    candle = {
        "ok": True,
        "gates": {"pullback_zone": True, "pressure_fade": True, "candle_confirm": True},
        "confirm": "Hammer",
    }
    out = run_late_entry_protection(rep, decision="LONG", candle=candle)
    assert out["extension"]["hard_extended"] is True
    assert out["late"] is True
    assert any(b["id"] == "price_already_far_atr" for b in out["blocks"])


def test_pullback_plus_confirm_eligible_after_soft_extension():
    # Soft extension (~1.6 ATR) but demand + pullback + confirm → eligible
    rep = _base_long(
        last=101.6,
        ema=100.0,
        atr=1.0,
        market_structure={
            "bias": "bullish",
            "labels": ["HL", "HL"],
            "levels": {
                "last_hl": 100.0,
                "last_hh": 104.0,
                "last_ll": 99.0,
                "last_lh": 103.0,
            },
        },
        candle_behavior={
            "location": {"zone": "demand", "near_demand": True},
            "psychology": {"rejection_down": True},
            "anatomy": {
                "open": 101.5,
                "high": 101.7,
                "low": 101.3,
                "close": 101.6,
                "body_frac": 0.3,
                "side": "bull",
                "range": 0.4,
            },
        },
        pattern_context={"zone": "demand", "usable": True, "bias": "bull"},
        multi_timeframe={
            "classification": {
                "gates": {"setup_1h": "pullback"},
                "narrative": ["1H Pullback"],
            }
        },
    )
    candle = {
        "ok": True,
        "gates": {"pullback_zone": True, "pressure_fade": True, "candle_confirm": True},
        "confirm": "rejection_down",
        "pullback_flag": True,
    }
    out = run_late_entry_protection(rep, decision="LONG", candle=candle)
    assert out["extension"]["soft_extended"] is True
    assert out["extension"]["hard_extended"] is False
    assert out["pullback_confirmation"]["ok"] is True
    assert out["late"] is False
    assert out["eligible"] is True
    assert out["status"] == "eligible"
    assert out["ok"] is True


def test_nearest_sr_room_too_small_blocks():
    # Opposing resistance only 0.3 ATR away
    rep = _base_long(
        last=100.5,
        ema=100.0,
        atr=1.0,
        market_structure={
            "bias": "bullish",
            "labels": ["HL"],
            "levels": {
                "last_hl": 100.0,
                "last_hh": 100.8,
                "last_ll": 99.0,
                "last_lh": 100.8,
            },
        },
    )
    sr = nearest_support_resistance(rep, "LONG")
    assert sr["room_to_sr_atr"] is not None
    assert sr["room_to_sr_atr"] < LATE_ENTRY["min_room_to_sr_atr"]
    out = run_late_entry_protection(rep, decision="LONG")
    assert out["late"] is True
    assert any(b["id"] == "too_close_to_opposing_sr" for b in out["blocks"])


def test_candle_mostly_moved_waits_next_confirmation():
    rep = _base_long(
        last=100.8,
        ema=100.0,
        atr=1.0,
        anatomy={
            "open": 100.0,
            "high": 100.85,
            "low": 99.95,
            "close": 100.8,
            "body_frac": 0.85,
            "side": "bull",
            "range": 0.9,
        },
        candle_behavior={
            "location": {"zone": "mid_range"},
            "anatomy": {
                "open": 100.0,
                "high": 100.85,
                "low": 99.95,
                "close": 100.8,
                "body_frac": 0.85,
                "side": "bull",
                "range": 0.9,
            },
        },
    )
    out = run_late_entry_protection(rep, decision="LONG")
    assert out["candle_progress"]["wait_next_confirmation"] is True
    assert out["late"] is True
    assert any(
        b["id"] in {"candle_already_mostly_moved", "candle_impulse_spent"}
        for b in out["blocks"]
    )


def test_missed_entry_no_fomo_reentry():
    tracker = MissedEntryTracker()
    # First: miss the setup (extended, no pullback)
    rep = _base_long(last=101.8, ema=100.0, atr=1.0)
    first = run_late_entry_protection(
        rep, decision="LONG", tracker=tracker, symbol="BTCUSDT"
    )
    assert first["late"] is True
    assert first["missed_entry"]["missed"] is True
    assert tracker.status("BTCUSDT", "LONG") is not None

    # Still extended — FOMO blocked even if labels quiet
    rep2 = _base_long(
        last=101.7,
        ema=100.0,
        atr=1.0,
        market_structure={
            "bias": "bullish",
            "labels": ["HL"],
            "levels": {
                "last_hl": 100.0,
                "last_hh": 104.0,
                "last_ll": 99.0,
                "last_lh": 103.0,
            },
        },
    )
    second = run_late_entry_protection(
        rep2, decision="LONG", tracker=tracker, symbol="BTCUSDT"
    )
    assert second["late"] is True
    assert any(b["id"] == "missed_entry_no_fomo" for b in second["blocks"]) or second[
        "missed_entry"
    ]["fomo_blocked"]

    # Fresh pullback + confirm clears FOMO lock
    rep3 = _base_long(
        last=100.4,
        ema=100.0,
        atr=1.0,
        market_structure={
            "bias": "bullish",
            "labels": ["HL", "HL"],
            "levels": {
                "last_hl": 100.0,
                "last_hh": 104.0,
                "last_ll": 99.0,
                "last_lh": 103.0,
            },
        },
        candle_behavior={
            "location": {"zone": "demand", "near_demand": True},
            "psychology": {"rejection_down": True},
            "anatomy": {
                "open": 100.3,
                "high": 100.5,
                "low": 100.1,
                "close": 100.4,
                "body_frac": 0.3,
                "side": "bull",
                "range": 0.4,
            },
        },
        pattern_context={"zone": "demand"},
        multi_timeframe={
            "classification": {
                "gates": {"setup_1h": "pullback"},
                "narrative": ["1H Pullback"],
            }
        },
    )
    candle = {
        "ok": True,
        "gates": {"pullback_zone": True, "pressure_fade": True, "candle_confirm": True},
        "confirm": "rejection_down",
        "pullback_flag": True,
    }
    third = run_late_entry_protection(
        rep3, decision="LONG", candle=candle, tracker=tracker, symbol="BTCUSDT"
    )
    assert third["late"] is False
    assert third["eligible"] is True
    assert tracker.status("BTCUSDT", "LONG") is None


def test_entry_extension_atr_math():
    rep = _base_long(last=102.0, ema=100.0, atr=1.0)
    ext = entry_extension_atr(rep, "LONG")
    assert ext["extension_atr"] is not None
    assert ext["extension_atr"] >= 1.5
    assert ext["soft_extended"] is True
