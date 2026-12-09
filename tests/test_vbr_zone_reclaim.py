"""Invalidate VBR ENTRY when price reclaims zone without a new retest."""

from __future__ import annotations

from futures_ai_bot.analysis.breakout_retest import compute_breakout_retest


def _c(i: int, o: float, h: float, l: float, c: float, v: float = 100.0) -> dict:
    return {
        "open_time": 1_700_000_000_000 + i * 3_600_000,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": v,
    }


def test_sell_setup_invalidated_when_forming_reclaims_zone() -> None:
    rows: list[dict] = []
    for i in range(40):
        rows.append(_c(i, 10.2, 10.4, 10.0, 10.2, v=100))
    # Support pivot ~10.0
    piv = 25
    rows[piv] = _c(piv, 10.1, 10.2, 10.0, 10.05, v=100)
    for j in range(piv - 5, piv):
        rows[j] = _c(j, 10.3, 10.5, 10.2, 10.35, v=100)
    for j in range(piv + 1, piv + 6):
        rows[j] = _c(j, 10.3, 10.5, 10.2, 10.35, v=100)
    # Break down with volume
    rows.append(_c(40, 10.2, 10.25, 9.7, 9.75, v=400))
    # Retest touch up into zone ~10.0 and hold red
    rows.append(_c(41, 9.9, 10.05, 9.85, 9.88, v=150))
    # Forming bar rips UP through zone (no new retest) — must invalidate
    rows.append(_c(42, 9.9, 10.6, 9.88, 10.4, v=200))
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        level_mode="latest",
        vol_mult=1.5,
        late_pump_atr=3.0,
        allow_retest_entry=True,
        require_hh_ll=False,
    )
    assert snap.ok is False
    assert snap.reason in {"vbr_setup_invalidated", "vbr_retest_failed", "vbr_waiting_break"}
