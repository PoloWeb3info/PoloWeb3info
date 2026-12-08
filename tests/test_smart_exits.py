"""Smart SL/TP: structure + ATR buffer, $0.50 cash cap, 1.5R / opposite band."""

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
    # forming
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


def test_buy_sl_clamped_to_max_cash_risk() -> None:
    """Wide structure SL must clamp so risk_usd ≤ max_sl_usd at $5×5x."""
    entry = 100.0
    # Base far below → raw SL wider than 2%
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
    )
    assert plan.ok, plan.as_dict()
    assert plan.sl is not None and plan.tp is not None
    assert plan.sl < entry
    assert plan.tp > entry
    assert plan.risk_usd is not None and plan.risk_usd <= 0.5 + 1e-6
    assert plan.clamped is True
    # ~2% max at $25 notional
    assert abs(entry - plan.sl) <= entry * 0.02 + 1e-6
    assert plan.r_multiple is not None and plan.r_multiple >= 1.4


def test_sell_direction_and_rr_tp() -> None:
    entry = 50.0
    plan = compute_smart_sl_tp(
        side="SELL",
        entry=entry,
        margin_usdt=5.0,
        leverage=5.0,
        last_base=51.0,
        last_upper=55.0,
        last_lower=48.5,
        candles=_bars_trend(start=48.0, step=0.05),
        max_sl_usd=0.5,
        rr_tp=1.5,
        atr_buffer=0.1,
    )
    assert plan.ok, plan.as_dict()
    assert plan.sl is not None and plan.sl > entry
    assert plan.tp is not None and plan.tp < entry
    assert plan.risk_usd is not None and plan.risk_usd <= 0.5 + 1e-6


def test_prefer_nearer_band_when_ge_1r() -> None:
    entry = 100.0
    # max_dist = 0.5 / (25/100) = 2.0 → SL at 98 if clamped or structure
    plan = compute_smart_sl_tp(
        side="BUY",
        entry=entry,
        margin_usdt=5.0,
        leverage=5.0,
        last_base=97.0,
        last_upper=101.5,  # 1.5 above = 0.75R if SL dist=2 → below 1R? 
        # If SL clamped to 98 (dist=2), 1R=2, band dist=1.5 < 1R → prefer rr 1.5R=103
        last_lower=96.0,
        candles=_bars_trend(start=96.0, step=0.1),
        max_sl_usd=0.5,
        rr_tp=1.5,
        atr_buffer=0.0,
        min_r_for_band=1.0,
    )
    assert plan.ok, plan.as_dict()
    # Band 101.5 is only +1.5 vs SL dist ~2+ → below 1R → rr preferred
    assert plan.tp_source == "rr_1_5"
    assert plan.tp is not None and abs(plan.tp - (entry + 1.5 * abs(entry - plan.sl))) < 1e-6


def test_wrong_side_structure_skips() -> None:
    # BUY but only structure above entry → falls back to cap SL (still ok)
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
    assert plan.ok, plan.as_dict()
    assert plan.sl is not None and plan.sl < 100.0
    assert "no_structure_below_entry" in plan.notes
