"""Strong-break entry: only on the forming breakout candle (+ CHoCH upstream)."""

from __future__ import annotations

from futures_ai_bot.analysis.breakout_retest import compute_breakout_retest
from futures_ai_bot.analysis.decision import decide_from_vbr
from futures_ai_bot.config.settings import FuturesSettings


def _c(i: int, o: float, h: float, l: float, c: float, v: float = 100.0) -> dict:
    return {
        "open_time": 1_700_000_000_000 + i * 3_600_000,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": v,
    }


def _base_with_resistance() -> list[dict]:
    rows: list[dict] = []
    for i in range(40):
        rows.append(_c(i, 95, 96, 94.5, 95.2, v=100))
    piv = 28
    rows[piv] = _c(piv, 98, 100, 97.5, 98.5, v=100)
    for j in range(piv - 5, piv):
        rows[j] = _c(j, 96, 97.5, 95.5, 96.5, v=100)
    for j in range(piv + 1, piv + 6):
        rows[j] = _c(j, 96, 97.5, 95.5, 96.5, v=100)
    return rows


def test_strong_break_on_forming_candle_only() -> None:
    rows = _base_with_resistance()
    # Forming candle IS the break — close must sit at HH ±0.05%
    rows.append(_c(40, 98, 100.6, 97.8, 100.04, v=350))
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        level_mode="latest",
        vol_mult=1.5,
        allow_break_entry=True,
        break_sl_atr=0.15,
        entry_zone_atr=0.45,
        max_chase_pct=0.0005,
        min_break_atr=0.0,
        max_risk_atr=0.75,
        require_hh_ll=False,
    )
    assert snap.ok is True
    assert snap.reason == "vbr_strong_break"
    assert snap.side == "BUY"
    assert "same_candle_only" in snap.notes
    assert "near_hh_ll_level" in snap.notes
    assert "entry_zone_gate" in snap.notes
    assert any(m.get("text") == "ENTRY" for m in snap.markers)
    assert snap.atr is not None and snap.sl is not None and snap.tp is not None
    mark = 100.04
    risk = mark - float(snap.sl)
    assert risk <= 0.75 * float(snap.atr) + 1e-6
    assert float(snap.tp) - mark <= 1.5 * risk + 1e-6
    assert float(snap.zone_low) <= 100.0 <= float(snap.zone_high)
    assert abs(float(snap.zone_high) - 100.0) / 100.0 <= 0.0005 + 1e-9
    assert abs(100.0 - float(snap.zone_low)) / 100.0 <= 0.0005 + 1e-9


def test_extended_break_does_not_chase_past_hh_ll() -> None:
    """Close far past HH/LL → arm waiting_retest (place later in ±0.05%), not hard miss."""
    rows = _base_with_resistance()
    rows.append(_c(40, 98, 120, 97.8, 118.0, v=400))
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        level_mode="latest",
        vol_mult=1.5,
        allow_break_entry=True,
        entry_zone_atr=0.45,
        max_chase_pct=0.0005,
        require_hh_ll=False,
    )
    assert snap.ok is False
    assert snap.reason == "vbr_waiting_retest"
    assert "wait_place_in_band" in snap.rejects
    assert "wait_place_zone_0.05pct" in snap.notes
    assert snap.signal_id is not None


def test_dollar_risk_pct_cap_keeps_sl_tight() -> None:
    """$0.55 on $30 notional ≈ 1.83% — must beat wide ATR-only SL."""
    rows = _base_with_resistance()
    rows.append(_c(40, 98, 100.5, 97.8, 100.04, v=400))  # in ±0.05% band
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        level_mode="latest",
        vol_mult=1.5,
        allow_break_entry=True,
        entry_zone_atr=0.8,
        max_chase_pct=0.0005,
        min_break_atr=0.0,
        max_risk_atr=5.0,  # deliberately loose ATR
        max_risk_pct=0.55 / 30.0,  # ~$0.55 / $30
        rr_tp=1.5,
        require_hh_ll=False,
    )
    assert snap.ok is True
    assert snap.sl is not None
    risk_pct = (100.04 - float(snap.sl)) / 100.04 * 100.0
    assert risk_pct <= 1.85 + 0.05


def test_next_candle_after_break_has_no_strong_signal() -> None:
    rows = _base_with_resistance()
    rows.append(_c(40, 98, 102, 97.8, 101.5, v=350))  # closed break
    rows.append(_c(41, 101.5, 102.2, 101.2, 101.8, v=120))  # next / forming
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        level_mode="latest",
        vol_mult=1.5,
        allow_break_entry=True,
        allow_retest_entry=False,
        require_hh_ll=False,
    )
    assert snap.reason != "vbr_strong_break"
    assert snap.ok is False
    assert snap.reason in {
        "vbr_waiting_retest",
        "vbr_retest_disabled",
        "vbr_late_pump",
        "vbr_setup_invalidated",
        "vbr_entry_zone_missed",
    }


def test_retest_place_can_be_disabled() -> None:
    rows = _base_with_resistance()
    rows.append(_c(40, 98, 100.5, 97.8, 100.4, v=350))
    rows.append(_c(41, 100.2, 100.3, 99.9, 100.0, v=120))  # retest-ish next bar
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        level_mode="latest",
        vol_mult=1.5,
        allow_break_entry=False,
        allow_retest_entry=False,
        require_hh_ll=False,
    )
    assert snap.ok is False
    assert snap.reason == "vbr_retest_disabled"


def test_break_entry_disabled_no_forming_entry() -> None:
    rows = _base_with_resistance()
    rows.append(_c(40, 98, 102, 97.8, 101.5, v=350))
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        level_mode="latest",
        vol_mult=1.5,
        allow_break_entry=False,
        require_hh_ll=False,
    )
    assert snap.ok is False
    assert snap.reason != "vbr_strong_break"


def test_decide_strong_break_needs_choch() -> None:
    settings = FuturesSettings(
        vbr_require_choch=True, vbr_require_hh_ll=True, min_signal_score=80
    )
    vbr = {
        "ok": True,
        "state": "ENTRY_SIGNAL",
        "side": "BUY",
        "reason": "vbr_strong_break",
        "rejects": [],
        "notes": ["break_ok", "strong_break_entry", "same_candle_only"],
        "score": 88.0,
        "break_volume_ratio": 2.1,
        "break_time": 1_700_000_000,
    }
    rejected = decide_from_vbr(vbr, settings=settings, choch_overlay={"events": []}, now_ts=1_700_001_000)
    assert rejected.ok is False
    overlay = {
        "events": [
            {
                "event_type": "CHoCH",
                "direction": "bullish",
                "level": 99.0,
                "open_time": 1_699_999_000,
                "structure_label": "HH",
            }
        ]
    }
    ok = decide_from_vbr(vbr, settings=settings, choch_overlay=overlay, now_ts=1_700_001_000)
    assert ok.ok is True
    assert ok.reason == "vbr_strong_break_choch"
