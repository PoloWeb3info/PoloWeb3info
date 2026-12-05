from binance_spot_grid.smart_grid import (
    SmartGridConfig,
    SmartGridState,
    plan_grid,
    symbol_tradeable,
    tick_bps,
)


def test_rejects_bank_like_coarse_tick():
    cfg = SmartGridConfig(max_tick_bps=10)
    ok, why = symbol_tradeable(0.01, 0.0001, cfg)  # 100 bps/tick
    assert not ok
    assert "tick_too_coarse" in why


def test_step_at_least_3x_fees():
    cfg = SmartGridConfig(maker_fee=0.001, taker_fee=0.001, fee_mult=3, min_step_bps=60)
    st = SmartGridState()
    orders = plan_grid(
        mid=0.025,
        inventory=0,
        quote_free=90,
        equity=90,
        tick_size=0.00001,
        cfg=cfg,
        state=st,
    )
    assert st.step_bps >= 60
    assert any(o["side"] == "buy" for o in orders)
    # spacing between first two buys ~ step
    buys = sorted([o["price"] for o in orders if o["side"] == "buy"], reverse=True)
    assert len(buys) >= 2
    gap_bps = (buys[0] - buys[1]) / buys[0] * 10_000
    assert gap_bps >= 50


def test_xpl_tick_ok():
    assert tick_bps(0.00001, 0.025) == 4.0
    ok, _ = symbol_tradeable(0.025, 0.00001, SmartGridConfig())
    assert ok
