from binance_spot_grid.momentum import (
    MomentumConfig,
    MomentumState,
    decide,
    fuse_score,
    note_momentum_fill,
    update_multi_venue,
)


def test_pump_buy_needs_venue_consensus():
    cfg = MomentumConfig(buy_score=0.48, position_frac=0.5, min_notional=6, min_venue_agree=2)
    st = MomentumState()
    st.venues_ok = 3
    st.venue_votes_buy = 2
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
    assert "consensus" in reason or "pump" in reason


def test_blocks_buy_without_venue_votes():
    cfg = MomentumConfig(buy_score=0.48, min_venue_agree=2, min_notional=6)
    st = MomentumState()
    st.venues_ok = 3
    st.venue_votes_buy = 0
    st.venue_votes_sell = 0
    action, reason, size = decide(
        st,
        mid=0.025,
        inventory=0,
        quote_free=100,
        equity=100,
        cfg=cfg,
        score=0.80,
    )
    assert action == "hold"
    assert "venue_votes" in reason
    assert size == 0


def test_flat_dump_arms_bounce_then_buys():
    cfg = MomentumConfig(
        bounce_buy_score=0.35,
        min_venue_agree=2,
        bounce_arm_sec=180,
        min_notional=6,
    )
    st = MomentumState()
    st.venues_ok = 4
    st.venue_votes_sell = 3
    a1, r1, _ = decide(
        st, mid=0.025, inventory=0, quote_free=100, equity=100, cfg=cfg, score=-0.5
    )
    assert a1 == "hold" and "dump_watch" in r1
    assert st.bounce_armed_until > 0
    # Rebound: sell votes clear, buy votes appear
    st.venue_votes_sell = 0
    st.venue_votes_buy = 1
    a2, r2, size = decide(
        st, mid=0.0251, inventory=0, quote_free=100, equity=100, cfg=cfg, score=0.40
    )
    assert a2 == "buy"
    assert "bounce" in r2
    assert size > 0


def test_dump_exits_long_with_votes():
    cfg = MomentumConfig(sell_score=-0.40, min_notional=6, min_venue_agree=2)
    st = MomentumState()
    note_momentum_fill(st, side="buy", price=0.025, amount=2000, cfg=cfg)
    st.cooloff_until = 0
    st.venue_votes_sell = 2
    action, reason, size = decide(
        st,
        mid=0.02495,  # mild red — not SL yet
        inventory=2000,
        quote_free=10,
        equity=60,
        cfg=cfg,
        score=-0.50,
    )
    assert action == "sell"
    assert "dump" in reason


def test_take_profit_sell():
    cfg = MomentumConfig(take_profit_bps=28, min_notional=6)
    st = MomentumState()
    note_momentum_fill(st, side="buy", price=0.025, amount=2000, cfg=cfg)
    st.cooloff_until = 0
    mid = 0.025 * (1 + 0.0035)  # +35 bps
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


def test_multi_venue_updates_votes():
    cfg = MomentumConfig(venue_basis_bps=8, venue_ret_bps=10)
    st = MomentumState()
    update_multi_venue(
        st,
        binance_mid=0.0250,
        venue_mids={"bybit": 0.0250, "mexc": 0.0250, "okx": 0.0250},
        cfg=cfg,
    )
    update_multi_venue(
        st,
        binance_mid=0.0250,
        venue_mids={"bybit": 0.0254, "mexc": 0.02535, "okx": 0.0253},
        cfg=cfg,
    )
    assert st.venues_ok == 3
    assert st.venue_votes_buy >= 2
    score = fuse_score(st, flow=0.3, imbalance=0.2, trend_bps=5, cfg=cfg)
    assert score > 0.2
