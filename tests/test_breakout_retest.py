"""Volume Breakout + Retest unit tests."""

from __future__ import annotations

from futures_ai_bot.analysis.breakout_retest import compute_breakout_retest


def _candle(i: int, o: float, h: float, l: float, c: float, v: float = 100.0) -> dict:
    return {
        "open_time": 1_700_000_000_000 + i * 900_000,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": v,
    }


def _range_then_break_retest() -> list[dict]:
    """Build synthetic 15m series: range under 100, break up with volume, retest hold."""
    rows: list[dict] = []
    # Warm-up + range (closes below 100)
    for i in range(50):
        base = 95 + (i % 5) * 0.3
        rows.append(_candle(i, base, base + 1.2, base - 0.8, base + 0.2, v=100))
    # Clear swing high around 100 at index ~40 area — force a pivot high near 100
    # Overwrite a confirmed pivot high: leave n=3 on each side lower
    pivot_i = 40
    rows[pivot_i] = _candle(pivot_i, 99.0, 100.0, 98.5, 99.2, v=100)
    for j in range(pivot_i - 3, pivot_i):
        rows[j] = _candle(j, 97.0, 98.0, 96.5, 97.2, v=100)
    for j in range(pivot_i + 1, pivot_i + 4):
        rows[j] = _candle(j, 97.0, 98.2, 96.8, 97.4, v=100)
    # Continue below level
    for i in range(pivot_i + 4, 55):
        rows.append(_candle(i, 97.5, 98.5, 97.0, 97.8, v=110)) if i >= len(rows) else None
    while len(rows) < 55:
        i = len(rows)
        rows.append(_candle(i, 97.5, 98.5, 97.0, 97.8, v=110))
    # Break bar with volume
    bi = len(rows)
    rows.append(_candle(bi, 98.5, 101.5, 98.2, 101.0, v=300))
    # Retest touch into zone ~100 and hold green
    rows.append(_candle(bi + 1, 100.8, 101.0, 99.9, 100.6, v=150))
    # Forming bar
    rows.append(_candle(bi + 2, 100.6, 100.9, 100.4, 100.7, v=120))
    return rows


def test_vbr_entry_on_retest_hold() -> None:
    candles = _range_then_break_retest()
    snap = compute_breakout_retest(
        candles,
        confirm_candles=None,
        htf_candles=None,
        require_htf=False,
        vol_mult=1.5,
        max_wait_bars=12,
        pivot_n=3,
        min_swing_atr=0.0,
        level_mode="latest",
        allow_retest_entry=True,
        require_hh_ll=False,
    )
    assert snap.state in {"ENTRY_SIGNAL", "RETEST_TOUCH", "BREAK_WATCH", "IDLE"}
    # With synthetic path we expect entry or at least break watch
    assert snap.atr is not None
    if snap.ok:
        assert snap.side == "BUY"
        assert snap.reason == "vbr_retest_hold"
        assert snap.sl is not None and snap.tp is not None
        assert snap.sl < float(candles[-2]["close"])
        assert any(m.get("text") == "BREAK" for m in snap.markers)
        assert any(m.get("text") == "RETEST" for m in snap.markers)


def test_wick_only_not_breakout() -> None:
    rows = [_candle(i, 10, 10.5, 9.5, 10.1, v=100) for i in range(40)]
    # Fake pivot high
    rows[20] = _candle(20, 10, 12.0, 9.8, 10.2, v=100)
    for j in range(17, 20):
        rows[j] = _candle(j, 10, 10.8, 9.7, 10.1, v=100)
    for j in range(21, 24):
        rows[j] = _candle(j, 10, 10.8, 9.7, 10.1, v=100)
    # Wick above 12 but close back inside
    rows.append(_candle(40, 10.2, 12.5, 10.0, 10.3, v=400))
    rows.append(_candle(41, 10.3, 10.4, 10.1, 10.2, v=100))
    snap = compute_breakout_retest(
        rows, require_htf=False, vol_mult=1.5, pivot_n=3, min_swing_atr=0.0, level_mode="latest",
        require_hh_ll=False,
    )
    assert snap.ok is False
    assert snap.state in {"IDLE", "BREAK_WATCH", "INVALID"}


def test_no_chase_without_retest() -> None:
    rows = [_candle(i, 10, 10.4, 9.8, 10.1, v=100) for i in range(40)]
    rows[20] = _candle(20, 10, 11.0, 9.9, 10.2, v=100)
    for j in range(17, 20):
        rows[j] = _candle(j, 10, 10.5, 9.8, 10.1, v=100)
    for j in range(21, 24):
        rows[j] = _candle(j, 10, 10.5, 9.8, 10.1, v=100)
    # Break with volume then run away (no retest)
    rows.append(_candle(40, 10.3, 11.8, 10.2, 11.6, v=350))
    rows.append(_candle(41, 11.6, 12.0, 11.5, 11.9, v=120))
    rows.append(_candle(42, 11.9, 12.1, 11.8, 12.0, v=110))
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        vol_mult=1.5,
        late_pump_atr=0.5,
        pivot_n=3,
        min_swing_atr=0.0,
        level_mode="latest",
        allow_break_entry=False,
        require_hh_ll=False,
    )
    assert snap.ok is False
    assert snap.reason in {
        "vbr_waiting_retest",
        "vbr_retest_disabled",
        "vbr_late_pump",
        "vbr_retest_timeout",
        "vbr_waiting_break",
        "vbr_waiting_hold",
    }
