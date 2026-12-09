"""Human pullback entry — near level, not tip-chase."""

from __future__ import annotations

from futures_ai_bot.analysis.human_entry import evaluate_human_pullback


def _bars_up_then_flat() -> list[dict]:
    rows = []
    px = 100.0
    t0 = 1_700_000_000_000
    for i in range(30):
        step = 0.4 if i < 20 else -0.05
        o = px
        c = px + step
        rows.append(
            {
                "open_time": t0 + i * 300_000,
                "open": o,
                "high": max(o, c) + 0.1,
                "low": min(o, c) - 0.1,
                "close": c,
                "volume": 10,
            }
        )
        px = c
    return rows


def test_blocks_when_far_from_level() -> None:
    rows = _bars_up_then_flat()
    g = evaluate_human_pullback(
        side="BUY",
        mark=102.0,
        level_px=100.0,
        candles=rows,
        max_level_dist_pct=0.45,
        min_pullback_atr=0.35,
    )
    assert g.ok is False
    assert g.reason == "waiting_pullback_to_level"


def test_ok_near_level_after_pull() -> None:
    rows = _bars_up_then_flat()
    # mark near level after mild pull from highs
    mark = float(rows[-1]["close"])
    level = mark  # sitting on level
    g = evaluate_human_pullback(
        side="BUY",
        mark=level,
        level_px=level,
        candles=rows,
        max_level_dist_pct=0.45,
        min_pullback_atr=0.2,
    )
    assert g.ok is True
    assert g.reason in {"human_pullback_ok", "human_near_level"}


def test_sell_blocks_when_far_below_level() -> None:
    rows = []
    px = 100.0
    for i in range(30):
        step = -0.4 if i < 20 else 0.05
        o = px
        c = px + step
        rows.append(
            {
                "open": o,
                "high": max(o, c) + 0.1,
                "low": min(o, c) - 0.1,
                "close": c,
                "volume": 10,
            }
        )
        px = c
    g = evaluate_human_pullback(
        side="SELL",
        mark=96.0,
        level_px=100.0,
        candles=rows,
        max_level_dist_pct=0.45,
        min_pullback_atr=0.35,
    )
    assert g.ok is False
    assert g.reason == "waiting_pullback_to_level"


def test_sell_ok_near_level() -> None:
    rows = []
    px = 100.0
    for i in range(28):
        step = -0.35 if i < 18 else 0.08
        o = px
        c = px + step
        rows.append(
            {
                "open": o,
                "high": max(o, c) + 0.12,
                "low": min(o, c) - 0.12,
                "close": c,
                "volume": 10,
            }
        )
        px = c
    mark = float(rows[-1]["close"])
    g = evaluate_human_pullback(
        side="SELL",
        mark=mark,
        level_px=mark,
        candles=rows,
        max_level_dist_pct=0.45,
        min_pullback_atr=0.2,
    )
    assert g.ok is True


def test_blocks_buy_sitting_on_swing_high() -> None:
    rows = []
    px = 100.0
    for i in range(25):
        o = px
        c = px + 0.5
        rows.append(
            {
                "open": o,
                "high": c + 0.05,
                "low": o - 0.05,
                "close": c,
                "volume": 8,
            }
        )
        px = c
    # forming tip
    tip = px + 0.5
    rows.append({"open": px, "high": tip + 0.02, "low": px, "close": tip, "volume": 8})
    g = evaluate_human_pullback(
        side="BUY",
        mark=tip,
        level_px=tip,  # level coincidentally at tip — still need pull from high
        candles=rows,
        max_level_dist_pct=0.45,
        min_pullback_atr=0.35,
    )
    assert g.ok is False
    assert g.reason == "waiting_pullback_from_high"
