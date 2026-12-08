"""Smart SL/TP: structure + ATR buffer, $0.50 cash cap, extreme-clamp skip."""

from __future__ import annotations

from futures_ai_bot.analysis.smart_exits import compute_smart_sl_tp


def _bars_trend(n: int = 40, *, start: float = 100.0, step: float = 0.2) -> list[dict]:
    rows: list[dict] = []
    px = start
    for i in range(n):
        o = px
        c = px + step
        rows.append(
            {
                "open": o,
                "high": max(o, c) + 0.15,
                "low": min(o, c) - 0.15,
                "close": c,
                "volume": 1000.0,
            }
        )
        px = c
    rows.append(
        {
            "open": px,
            "high": px + 0.1,
            "low": px - 0.1,
            "close": px,
            "volume": 900.0,
        }
    )
    return rows


def test_extreme_clamp_skips_place() -> None:
    """Structure SL >> cash cap (ratio > 2) → skip, not fake 2% scalp."""
    entry = 100.0
    plan = compute_smart_sl_tp(
        side="BUY",
        entry=entry,
        margin_usdt=5.0,
        leverage=5.0,
        last_base=90.0,
        last_upper=105.0,
        last_lower=88.0,
        candles=_bars_trend(start=95.0, step=0.15),
        max_sl_usd=0.5,
        rr_tp=1.5,
        atr_buffer=0.25,
        max_clamp_ratio=2.0,
    )
    assert plan.ok is False, plan.as_dict()
    assert plan.reason == "structure_sl_too_wide"
    assert plan.metrics.get("clamp_ratio", 0) > 2.0


def test_mild_clamp_still_ok() -> None:
    """Structure just past max_dist (ratio ≤ 2) may clamp and still place."""
    entry = 100.0
    # max_dist = 0.5 / 0.25 = 2.0; base ~97 → raw ~3 → ratio 1.5
    plan = compute_smart_sl_tp(
        side="BUY",
        entry=entry,
        margin_usdt=5.0,
        leverage=5.0,
        last_base=97.2,
        last_upper=103.0,
        last_lower=96.0,
        candles=_bars_trend(start=96.5, step=0.08),
        max_sl_usd=0.5,
        rr_tp=1.5,
        atr_buffer=0.0,
        max_clamp_ratio=2.0,
        swing_lookback=5,
    )
    assert plan.ok, plan.as_dict()
    assert plan.sl is not None and plan.sl < entry
    assert plan.risk_usd is not None and plan.risk_usd <= 0.5 + 1e-6
    ratio = float((plan.metrics or {}).get("clamp_ratio") or 0)
    assert ratio <= 2.0 + 1e-6


def test_no_structure_skips() -> None:
    plan = compute_smart_sl_tp(
        side="BUY",
        entry=100.0,
        margin_usdt=5.0,
        leverage=5.0,
        last_base=101.0,
        last_upper=110.0,
        last_lower=100.5,
        candles=None,
        max_sl_usd=0.5,
        atr_buffer=0.0,
    )
    assert plan.ok is False
    assert plan.reason == "no_usable_structure_sl"


def test_sell_direction_and_rr_tp() -> None:
    entry = 50.0
    plan = compute_smart_sl_tp(
        side="SELL",
        entry=entry,
        margin_usdt=5.0,
        leverage=5.0,
        last_base=50.8,
        last_upper=55.0,
        last_lower=48.5,
        candles=_bars_trend(start=48.0, step=0.05),
        max_sl_usd=0.5,
        rr_tp=1.5,
        atr_buffer=0.0,
        max_clamp_ratio=3.0,
        swing_lookback=5,
    )
    assert plan.ok, plan.as_dict()
    assert plan.sl is not None and plan.sl > entry
    assert plan.tp is not None and plan.tp < entry
    assert plan.risk_usd is not None and plan.risk_usd <= 0.5 + 1e-6


def test_prefer_rr_when_band_below_min_r() -> None:
    entry = 100.0
    plan = compute_smart_sl_tp(
        side="BUY",
        entry=entry,
        margin_usdt=5.0,
        leverage=5.0,
        last_base=98.5,
        last_upper=101.0,  # +1.0 < 1R when sl_dist=1.5 → prefer 1.5R
        last_lower=96.0,
        candles=_bars_trend(start=97.0, step=0.08),
        max_sl_usd=0.5,
        rr_tp=1.5,
        atr_buffer=0.0,
        min_r_for_band=1.0,
        max_clamp_ratio=2.0,
        swing_lookback=5,
    )
    assert plan.ok, plan.as_dict()
    assert plan.tp_source == "rr_1_5"
    assert plan.tp is not None and abs(plan.tp - (entry + 1.5 * abs(entry - plan.sl))) < 1e-6
