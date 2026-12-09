"""Clean VBR LVL: extreme swing + ATR prominence, not newest mid-chop pivot."""

from __future__ import annotations

from futures_ai_bot.analysis.breakout_retest import (
    atr_wilder,
    find_resistance_level,
    find_support_level,
)


def _c(i: int, o: float, h: float, l: float, c: float, v: float = 100.0) -> dict:
    return {
        "open_time": 1_700_000_000_000 + i * 3_600_000,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": v,
    }


def _series_with_major_and_chop_high() -> list[dict]:
    """Major swing high at 120, then a tiny mid-chop pivot near 110 (newer)."""
    rows: list[dict] = []
    for i in range(30):
        rows.append(_c(i, 100, 101, 99, 100.5))
    # Major high ~120 with wide wings (pivot_n=5)
    maj = 20
    rows[maj] = _c(maj, 115, 120, 114, 116)
    for j in range(maj - 5, maj):
        rows[j] = _c(j, 105, 108, 104, 106)
    for j in range(maj + 1, maj + 6):
        rows[j] = _c(j, 105, 108, 104, 106)
    # Later chop with a weak newer high ~111
    for i in range(26, 45):
        base = 108 + (i % 3) * 0.4
        rows.append(_c(i, base, base + 1.0, base - 0.8, base + 0.2)) if i >= len(rows) else None
    while len(rows) < 45:
        i = len(rows)
        base = 108 + (i % 3) * 0.4
        rows.append(_c(i, base, base + 1.0, base - 0.8, base + 0.2))
    # Tiny newer pivot high
    weak = 38
    rows[weak] = _c(weak, 109, 111.2, 108.5, 109.5)
    for j in range(weak - 5, weak):
        rows[j] = _c(j, 108, 109.5, 107.5, 108.5)
    for j in range(weak + 1, weak + 6):
        if j < len(rows):
            rows[j] = _c(j, 108, 109.5, 107.5, 108.5)
        else:
            rows.append(_c(j, 108, 109.5, 107.5, 108.5))
    rows.append(_c(len(rows), 108.5, 109, 108, 108.7))  # forming
    return rows


def test_extreme_mode_picks_major_high_not_newer_chop() -> None:
    rows = _series_with_major_and_chop_high()
    atr = atr_wilder(rows, 14)
    assert atr is not None
    lvl = find_resistance_level(
        rows,
        pivot_n=5,
        lookback=40,
        atr=atr,
        min_swing_atr=1.0,
        mode="extreme",
    )
    assert lvl is not None
    assert float(lvl["price"]) >= 119.0  # major 120, not weak 111


def test_latest_mode_can_pick_newer_weak_high() -> None:
    rows = _series_with_major_and_chop_high()
    atr = atr_wilder(rows, 14)
    lvl = find_resistance_level(
        rows,
        pivot_n=5,
        lookback=40,
        atr=atr,
        min_swing_atr=0.0,  # allow weak
        mode="latest",
    )
    assert lvl is not None
    # Newest clean-enough pivot should be the weak ~111 area
    assert float(lvl["price"]) < 115.0


def test_support_extreme_picks_lowest_swing() -> None:
    rows: list[dict] = []
    for i in range(40):
        rows.append(_c(i, 50, 51, 49, 50.2))
    deep = 18
    rows[deep] = _c(deep, 42, 43, 40, 41)
    for j in range(deep - 5, deep):
        rows[j] = _c(j, 46, 47, 45, 46)
    for j in range(deep + 1, deep + 6):
        rows[j] = _c(j, 46, 47, 45, 46)
    # Newer shallow low
    sh = 32
    rows[sh] = _c(sh, 47, 48, 46.5, 47.2)
    for j in range(sh - 5, sh):
        rows[j] = _c(j, 48, 49, 47.5, 48.2)
    for j in range(sh + 1, min(sh + 6, len(rows))):
        rows[j] = _c(j, 48, 49, 47.5, 48.2)
    rows.append(_c(40, 48, 48.5, 47.8, 48.1))
    atr = atr_wilder(rows, 14)
    lvl = find_support_level(
        rows, pivot_n=5, lookback=40, atr=atr, min_swing_atr=0.5, mode="extreme"
    )
    assert lvl is not None
    assert float(lvl["price"]) <= 41.0
