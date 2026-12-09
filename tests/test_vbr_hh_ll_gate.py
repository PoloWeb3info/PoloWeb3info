"""VBR place/Live only on prior HH (BUY) or prior LL (SELL) breaks."""

from __future__ import annotations

from futures_ai_bot.analysis.breakout_retest import (
    compute_breakout_retest,
    find_resistance_level,
    find_support_level,
)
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


def _flat(n: int = 50, base: float = 100.0) -> list[dict]:
    return [_c(i, base, base + 0.8, base - 0.8, base + 0.1) for i in range(n)]


def _carve_high(rows: list[dict], idx: int, high: float) -> None:
    rows[idx] = _c(idx, high - 2, high, high - 3, high - 1.5)
    for j in range(idx - 5, idx):
        rows[j] = _c(j, high - 6, high - 4, high - 7, high - 5)
    for j in range(idx + 1, idx + 6):
        rows[j] = _c(j, high - 6, high - 4, high - 7, high - 5)


def _carve_low(rows: list[dict], idx: int, low: float) -> None:
    rows[idx] = _c(idx, low + 2, low + 3, low, low + 1.5)
    for j in range(idx - 5, idx):
        rows[j] = _c(j, low + 5, low + 7, low + 4, low + 6)
    for j in range(idx + 1, idx + 6):
        rows[j] = _c(j, low + 5, low + 7, low + 4, low + 6)


def test_resistance_require_hh_skips_lh() -> None:
    rows = _flat(55)
    _carve_high(rows, 18, 120.0)  # first high (unlabeled)
    _carve_high(rows, 32, 112.0)  # LH vs 120
    rows.append(_c(55, 110, 111, 109.5, 110.2))
    lvl_any = find_resistance_level(
        rows, pivot_n=5, lookback=40, min_swing_atr=0.0, mode="latest", require_hh_ll=False
    )
    lvl_hh = find_resistance_level(
        rows, pivot_n=5, lookback=40, min_swing_atr=0.0, mode="latest", require_hh_ll=True
    )
    assert lvl_any is not None
    assert lvl_any.get("structure_label") == "LH"
    # No HH in lookback after first unlabeled high → HH gate returns None or only HH
    assert lvl_hh is None or lvl_hh.get("structure_label") == "HH"


def test_strong_break_hh_places() -> None:
    rows = _flat(55, base=95.0)
    _carve_high(rows, 16, 100.0)  # prior high
    _carve_high(rows, 30, 108.0)  # HH
    # Forming candle breaks HH 108 with volume — close at HH ±0.05%
    rows.append(_c(55, 107, 108.6, 106.5, 108.04, v=400))
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        level_mode="latest",
        vol_mult=1.5,
        allow_break_entry=True,
        max_chase_pct=0.0005,
        min_break_atr=0.0,
        require_hh_ll=True,
    )
    assert snap.ok is True
    assert snap.reason == "vbr_strong_break"
    assert snap.side == "BUY"
    assert (snap.level or {}).get("structure_label") == "HH"
    assert "hh_ll_ok" in snap.notes
    assert any(m.get("text") == "HH" for m in snap.markers)
    assert any(m.get("text") == "ENTRY" for m in snap.markers)
    d = decide_from_vbr(
        snap,
        settings=FuturesSettings(vbr_require_choch=False, min_signal_score=80.0),
    )
    assert d.ok is True


def test_lh_break_misses_when_higher_hh_exists() -> None:
    """LH below a real HH still misses — only HH break is Live when HH exists."""
    rows = _flat(55, base=95.0)
    _carve_high(rows, 16, 100.0)  # first high (unlabeled)
    _carve_high(rows, 28, 108.0)  # HH
    _carve_high(rows, 40, 104.0)  # LH below HH
    rows.append(_c(55, 103.5, 105.0, 103.0, 104.04, v=400))  # breaks LH only
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        # latest → raw level is newest LH; HH gate still selects HH@108
        level_mode="latest",
        vol_mult=1.5,
        allow_break_entry=True,
        max_chase_pct=0.0005,
        min_break_atr=0.0,
        require_hh_ll=True,
    )
    assert snap.ok is False, (snap.reason, snap.rejects, snap.notes, snap.level)
    assert snap.reason == "vbr_level_not_hh"
    assert "level_not_hh" in snap.rejects
    assert any(m.get("text") == "MISS" for m in snap.markers)
    assert not any(m.get("text") == "ENTRY" for m in snap.markers)
    assert any(m.get("kind") == "hh_ll" for m in snap.markers)


def test_no_hh_does_not_place_on_lh_or_extreme() -> None:
    """No HH → wait (no BUY place on LH/extreme). Also no false MISS."""
    rows = _flat(55, base=95.0)
    _carve_high(rows, 30, 100.0)  # only swing high → unlabeled / not HH
    rows.append(_c(55, 99.5, 100.8, 99.2, 100.04, v=400))
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        level_mode="extreme",
        vol_mult=1.5,
        allow_break_entry=True,
        max_chase_pct=0.0005,
        min_break_atr=0.0,
        require_hh_ll=True,
    )
    assert snap.ok is False, (snap.reason, snap.rejects, snap.notes)
    assert snap.reason != "vbr_strong_break"
    assert "MISS" not in [m.get("text") for m in snap.markers]
    assert not any(m.get("text") == "ENTRY" for m in snap.markers)
    assert "hh_fallback_extreme" not in snap.notes
    assert "no_hh_wait_extreme_chart_only" in snap.notes or snap.reason in {
        "vbr_waiting_break",
        "vbr_waiting_hh_ll",
        "vbr_waiting_retest",
        "vbr_retest_disabled",
        "vbr_late_pump",
    }


def test_ll_strong_break_sell() -> None:
    rows = _flat(55, base=110.0)
    _carve_low(rows, 16, 100.0)
    _carve_low(rows, 30, 90.0)  # LL
    rows.append(_c(55, 91, 91.2, 89.6, 89.96, v=400))  # close at LL ±0.05%
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        level_mode="latest",
        vol_mult=1.5,
        allow_break_entry=True,
        max_chase_pct=0.0005,
        min_break_atr=0.0,
        require_hh_ll=True,
    )
    assert snap.ok is True
    assert snap.side == "SELL"
    assert (snap.level or {}).get("structure_label") == "LL"
    assert any(m.get("text") == "LL" for m in snap.markers)


def test_support_require_ll() -> None:
    rows = _flat(55, base=110.0)
    _carve_low(rows, 18, 90.0)
    _carve_low(rows, 34, 95.0)  # HL
    rows.append(_c(55, 96, 97, 95.5, 96.2))
    lvl = find_support_level(
        rows, pivot_n=5, lookback=40, min_swing_atr=0.0, mode="latest", require_hh_ll=True
    )
    # HL must not qualify; only LL
    assert lvl is None or lvl.get("structure_label") == "LL"
