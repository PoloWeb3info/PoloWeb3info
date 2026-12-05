from binance_spot_grid.momentum import (
    MomentumConfig,
    MomentumState,
    decide,
    fuse_score,
    note_momentum_fill,
    update_bybit,
)


def test_pump_buy_when_flat_strong_score():
    cfg = MomentumConfig(buy_score=0.55, position_frac=0.5, min_notional=6)
    st = MomentumState()
    action, reason, size = decide(
        st,
        mid=0.025,
        inventory=0,
        quote_free=100,
        equity=100,
        cfg=cfg,
        score=0.70,
    )
    assert action == "buy"
    assert size > 0
    assert "pump" in reason


def test_dump_exits_long():
    cfg = MomentumConfig(sell_score=-0.45, min_notional=6)
    st = MomentumState()
    note_momentum_fill(st, side="buy", price=0.025, amount=2000, cfg=cfg)
    st.cooloff_until = 0  # allow immediate decide
    action, reason, size = decide(
        st,
        mid=0.0249,
        inventory=2000,
        quote_free=10,
        equity=60,
        cfg=cfg,
        score=-0.60,
    )
    assert action == "sell"
    assert "dump" in reason


def test_take_profit_sell():
    cfg = MomentumConfig(take_profit_bps=35, min_notional=6)
    st = MomentumState()
    note_momentum_fill(st, side="buy", price=0.025, amount=2000, cfg=cfg)
    st.cooloff_until = 0
    mid = 0.025 * (1 + 0.0040)  # +40 bps
    action, reason, size = decide(
        st,
        mid=mid,
        inventory=2000,
        quote_free=10,
        equity=60,
        cfg=cfg,
        score=0.0,
    )
    assert action == "sell"
    assert "take_profit" in reason


def test_fuse_score_bybit_pump():
    cfg = MomentumConfig(bybit_lead_bps=10, bybit_ret_bps=12)
    st = MomentumState()
    update_bybit(st, 0.025, 0.025)
    update_bybit(st, 0.025, 0.025 * 1.002)  # +20bps bybit move
    score = fuse_score(st, flow=0.4, imbalance=0.3, trend_bps=10, cfg=cfg)
    assert score > 0.3
