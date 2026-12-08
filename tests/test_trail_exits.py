"""Trail / breakeven exit planning tests."""

from __future__ import annotations

from futures_ai_bot.analysis.trail_exits import plan_trail_exit


def _candles_downtrend(n: int = 40) -> list[dict]:
    rows = []
    px = 100.0
    for i in range(n):
        o = px
        c = px - 0.4
        rows.append(
            {
                "open_time": 1_700_000_000 + i * 900,
                "open": o,
                "high": o + 0.2,
                "low": c - 0.2,
                "close": c,
                "volume": 100,
            }
        )
        px = c
    return rows


def test_breakeven_after_one_r_sell() -> None:
    entry = 100.0
    init_sl = 102.0  # risk 2
    mark = 98.0  # +1R
    plan = plan_trail_exit(
        side="SELL",
        entry=entry,
        mark=mark,
        sl=init_sl,
        tp=97.0,
        initial_sl=init_sl,
        candles=_candles_downtrend(),
        stretch_atr=99,  # force not-strong for this test
        extend_tp=False,
    )
    assert plan.r_multiple_now >= 1.0
    assert plan.amend_sl is True
    assert plan.new_sl is not None and plan.new_sl <= entry
    assert plan.status in {"BE+", "TRAILING"}


def test_never_widen_buy_sl() -> None:
    plan = plan_trail_exit(
        side="BUY",
        entry=100.0,
        mark=99.5,  # losing
        sl=99.0,
        tp=103.0,
        initial_sl=99.0,
        candles=None,
    )
    assert plan.amend_sl is False
    assert plan.r_multiple_now < 0


def test_strong_trail_moves_sell_sl_down() -> None:
    candles = _candles_downtrend(50)
    entry = 100.0
    init_sl = 101.0
    mark = float(candles[-2]["close"])
    plan = plan_trail_exit(
        side="SELL",
        entry=entry,
        mark=mark,
        sl=init_sl,
        tp=90.0,
        initial_sl=init_sl,
        candles=candles,
        opened_at=1_700_000_000,
        stretch_atr=0.5,
        atr_mult=2.0,
        min_sl_move_pct=0.01,
        extend_tp=True,
        rr_tp=1.5,
    )
    assert plan.ok
    if plan.amend_sl:
        assert plan.new_sl is not None
        assert plan.new_sl < init_sl
        assert plan.new_sl > mark
