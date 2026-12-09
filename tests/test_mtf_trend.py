"""15m ∧ 30m sticky structure trend — flip only on strong swing break."""

from __future__ import annotations

from futures_ai_bot.analysis.mtf_trend import (
    mtf_trend_allows,
    tf_ema_trend,
    tf_structure_trend,
)


def _bars(n: int, *, start: float, step: float) -> list[dict]:
    rows = []
    px = start
    for i in range(n):
        o = px
        c = px + step
        h = max(o, c) + abs(step) * 0.35
        l = min(o, c) - abs(step) * 0.35
        rows.append(
            {
                "open_time": 1_700_000_000_000 + i * 900_000,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": 10.0,
            }
        )
        px = c
    return rows


def _swing_series(
    legs: list[tuple[int, float]],
    *,
    start: float = 100.0,
) -> list[dict]:
    """Build OHLC with clear pivot extremes (strict local hi/lo)."""
    rows: list[dict] = []
    px = start
    t0 = 1_700_000_000_000
    i = 0
    for n, step in legs:
        for j in range(n):
            o = px
            c = px + step
            # Exaggerate extremes at turn bars so pivot_n=2 confirms
            spike = 0.45 if j == n - 1 else 0.08
            if step > 0:
                h = max(o, c) + spike
                l = min(o, c) - 0.05
            else:
                h = max(o, c) + 0.05
                l = min(o, c) - spike
            rows.append(
                {
                    "open_time": t0 + i * 900_000,
                    "open": o,
                    "high": h,
                    "low": l,
                    "close": c,
                    "volume": 12.0,
                }
            )
            px = c
            i += 1
    # pad flat-ish continuation so last pivots confirm (right-side bars)
    for _ in range(6):
        o = px
        c = px + 0.02
        rows.append(
            {
                "open_time": t0 + i * 900_000,
                "open": o,
                "high": max(o, c) + 0.03,
                "low": min(o, c) - 0.03,
                "close": c,
                "volume": 8.0,
            }
        )
        px = c
        i += 1
    return rows


def _wave_hh_hl() -> list[dict]:
    # Higher highs + higher lows: up, shallow down, higher up, shallow down, ...
    return _swing_series(
        [
            (7, 0.7),
            (4, -0.25),
            (7, 0.75),
            (4, -0.22),
            (7, 0.8),
            (4, -0.2),
            (6, 0.7),
            (3, -0.15),
        ],
        start=100.0,
    )


def _wave_ll_lh() -> list[dict]:
    return _swing_series(
        [
            (7, -0.7),
            (4, 0.25),
            (7, -0.75),
            (4, 0.22),
            (7, -0.8),
            (4, 0.2),
            (6, -0.7),
            (3, 0.15),
        ],
        start=140.0,
    )


def test_ema_legacy_still_works() -> None:
    rows = _bars(80, start=100.0, step=0.4)
    t = tf_ema_trend(rows, timeframe="15m", ema_len=50, slope_bars=5)
    assert t.bias == "bullish"
    assert t.mode == "ema"


def test_structure_bull_on_hh_hl_wave() -> None:
    rows = _wave_hh_hl()
    t = tf_structure_trend(rows, timeframe="15m", pivot_n=2, min_break_pct=0.15)
    assert t.bias == "bullish", t
    assert t.ok is True
    assert t.mode == "structure"


def test_structure_bear_on_ll_lh_wave() -> None:
    rows = _wave_ll_lh()
    t = tf_structure_trend(rows, timeframe="30m", pivot_n=2, min_break_pct=0.15)
    assert t.bias == "bearish", t
    assert t.ok is True


def test_soft_dip_does_not_flip_bull() -> None:
    """Tiny dip must NOT flip bull → bear (user: need strong down move)."""
    rows = _wave_hh_hl()
    last = float(rows[-1]["close"])
    for i in range(3):
        o = last
        c = last - 0.04
        rows.append(
            {
                "open_time": int(rows[-1]["open_time"]) + 900_000,
                "open": o,
                "high": o + 0.02,
                "low": c - 0.02,
                "close": c,
                "volume": 8.0,
            }
        )
        last = c
    t = tf_structure_trend(rows, timeframe="15m", pivot_n=2, min_break_pct=0.15)
    assert t.bias == "bullish", t


def test_buy_allowed_only_when_both_structure_bull() -> None:
    up = _wave_hh_hl()
    down = _wave_ll_lh()
    ok = mtf_trend_allows("BUY", candles_a=up, candles_b=up, mode="structure", pivot_n=2)
    assert ok.ok is True
    assert ok.reason == "mtf_trend_aligned"

    blocked = mtf_trend_allows(
        "BUY", candles_a=up, candles_b=down, mode="structure", pivot_n=2
    )
    assert blocked.ok is False
    assert blocked.reason == "mtf_trend_against"


def test_sell_blocked_on_bull_structure() -> None:
    up = _wave_hh_hl()
    gate = mtf_trend_allows("SELL", candles_a=up, candles_b=up, mode="structure", pivot_n=2)
    assert gate.ok is False
    assert gate.reason == "mtf_trend_against"


def test_strong_break_flips_bull_to_bear() -> None:
    rows = _wave_hh_hl()
    t0 = tf_structure_trend(rows, timeframe="15m", pivot_n=2, min_break_pct=0.15)
    assert t0.bias == "bullish" and t0.guard is not None
    # Crash hard through guard
    px = float(rows[-1]["close"])
    target = float(t0.guard) * 0.97
    while px > target:
        step = min(1.5, px - target)
        o = px
        c = px - step
        rows.append(
            {
                "open_time": int(rows[-1]["open_time"]) + 900_000,
                "open": o,
                "high": o + 0.05,
                "low": c - 0.2,
                "close": c,
                "volume": 20.0,
            }
        )
        px = c
    # confirm bars
    for _ in range(3):
        rows.append(
            {
                "open_time": int(rows[-1]["open_time"]) + 900_000,
                "open": px,
                "high": px + 0.05,
                "low": px - 0.05,
                "close": px - 0.02,
                "volume": 10.0,
            }
        )
        px -= 0.02
    t1 = tf_structure_trend(rows, timeframe="15m", pivot_n=2, min_break_pct=0.15)
    assert t1.bias == "bearish", t1
