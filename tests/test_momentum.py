from binance_spot_grid.momentum import (
    MomentumConfig,
    MomentumState,
    decide,
    fuse_score,
    note_momentum_fill,
    update_multi_venue,
)


def test_pump_buy_needs_venue_consensus():
    cfg = MomentumConfig(buy_score=0.35, position_frac=0.5, min_notional=5, min_venue_agree=2)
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
        score=0.50,
    )
    assert action == "buy"
    assert size > 0
    assert "pump" in reason


def test_blocks_buy_without_venue_votes():
    cfg = MomentumConfig(buy_score=0.35, min_venue_agree=2, min_notional=5)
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


def test_small_bag_still_sells_on_down():
    """Regression: ~$5.5 inventory was treated as flat and never sold."""
    cfg = MomentumConfig(sell_score=-0.25, min_notional=5.0, min_venue_agree=2)
    st = MomentumState()
    st.entry_px = 0.02556
    st.venue_votes_sell = 3
    # 215 * 0.02548 ≈ 5.48 — must count as long
    action, reason, size = decide(
        st,
        mid=0.02548,
        inventory=215.1,
        quote_free=90,
        equity=96,
        cfg=cfg,
        score=-0.3,
    )
    assert action == "sell"
    assert "down" in reason
    assert size > 0


def test_cooloff_blocks_buy_not_sell():
    cfg = MomentumConfig(min_notional=5, sell_score=-0.25, min_venue_agree=2, cooloff_sec=60)
    st = MomentumState()
    note_momentum_fill(st, side="buy", price=0.025, amount=2000, cfg=cfg)
    # cooloff_until set by note_fill — sell must still work
    st.venue_votes_sell = 2
    action, reason, size = decide(
        st,
        mid=0.0249,
        inventory=2000,
        quote_free=10,
        equity=60,
        cfg=cfg,
        score=-0.4,
    )
    assert action == "sell"
    assert size > 0


def test_hold_up_when_green():
    cfg = MomentumConfig(take_profit_bps=25, min_notional=5, sell_score=-0.25)
    st = MomentumState()
    st.entry_px = 0.025
    st.venue_votes_sell = 0
    action, reason, size = decide(
        st,
        mid=0.02505,  # +2bps — hold (below TP)
        inventory=2000,
        quote_free=10,
        equity=60,
        cfg=cfg,
        score=0.2,
    )
    assert action == "hold"
    assert "hold_up" in reason


def test_flat_dump_arms_bounce_then_buys():
    cfg = MomentumConfig(
        bounce_buy_score=0.28,
        min_venue_agree=2,
        bounce_arm_sec=180,
        min_notional=5,
    )
    st = MomentumState()
    st.venues_ok = 4
    st.venue_votes_sell = 3
    a1, r1, _ = decide(
        st, mid=0.025, inventory=0, quote_free=100, equity=100, cfg=cfg, score=-0.5
    )
    assert a1 == "hold" and "dump_watch" in r1
    st.venue_votes_sell = 0
    st.venue_votes_buy = 1
    a2, r2, size = decide(
        st, mid=0.0251, inventory=0, quote_free=100, equity=100, cfg=cfg, score=0.30
    )
    assert a2 == "buy"
    assert ("bounce" in r2) or ("pump" in r2) or ("lead" in r2)
    assert size > 0


def test_multi_venue_updates_votes():
    cfg = MomentumConfig(venue_basis_bps=5, venue_ret_bps=6)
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


def test_min_hold_blocks_instant_whipsaw_sell():
    """Regression: buy then sell ~26s later at same px locked fees."""
    import time

    cfg = MomentumConfig(
        min_hold_sec=45,
        stop_loss_bps=40,
        min_notional=5,
        min_venue_agree=2,
        sell_score=-0.30,
    )
    st = MomentumState()
    st.entry_px = 0.02531
    st.entry_ts = time.time() - 10  # 10s into hold
    st.venue_votes_sell = 3
    action, reason, size = decide(
        st,
        mid=0.02531,
        inventory=2000,
        quote_free=40,
        equity=90,
        cfg=cfg,
        score=-0.21,
    )
    assert action == "hold"
    assert "min_hold" in reason
    assert size == 0


def test_strong_pump_buys_at_lower_score():
    cfg = MomentumConfig(
        buy_score=0.28,
        strong_buy_score=0.15,
        min_venue_agree=2,
        min_notional=5,
        position_frac=0.65,
    )
    st = MomentumState()
    st.venues_ok = 4
    st.venue_votes_buy = 4
    st.venue_votes_sell = 0
    action, reason, size = decide(
        st,
        mid=0.0254,
        inventory=0,
        quote_free=96,
        equity=96,
        cfg=cfg,
        score=0.18,  # below old 0.35 / even 0.28 — must still buy
    )
    assert action == "buy"
    assert "strong_pump" in reason or "pump" in reason
    assert size * 0.0254 >= 50  # ~65% of 96


def test_green_bag_holds_soft_dump_votes():
    cfg = MomentumConfig(
        min_hold_sec=0,
        min_notional=5,
        min_venue_agree=2,
        sell_score=-0.30,
        take_profit_bps=28,
    )
    st = MomentumState()
    st.entry_px = 0.025
    st.entry_ts = 0
    st.venue_votes_sell = 2
    action, reason, size = decide(
        st,
        mid=0.02501,  # +4 bps green — don't fee-churn sell
        inventory=2000,
        quote_free=40,
        equity=90,
        cfg=cfg,
        score=-0.1,
    )
    assert action == "hold"
    assert "hold_up" in reason


def test_local_pump_overrides_dump_watch():
    """Regression: dump_watch_arm blocked Binance tape pumps."""
    cfg = MomentumConfig(
        local_pump_bps=6,
        local_flow_buy=0.25,
        local_pump_enabled=True,
        min_venue_agree=2,
        min_notional=5,
        position_frac=0.65,
        bounce_arm_sec=120,
    )
    st = MomentumState()
    st.venues_ok = 4
    st.venue_votes_sell = 1  # lagging soft dump — local tape still buys
    st.venue_votes_buy = 0
    st.local_impulse_bps = 10.0
    st.local_ret_bps = 8.0
    st.flow = 0.4
    st.bounce_armed_until = 1e18
    action, reason, size = decide(
        st,
        mid=0.0255,
        inventory=0,
        quote_free=96,
        equity=96,
        cfg=cfg,
        score=0.05,
    )
    assert action == "buy"
    assert "local_pump" in reason
    assert size * 0.0255 >= 50


def test_local_pump_skips_hard_venue_dump():
    cfg = MomentumConfig(local_pump_bps=6, min_notional=5, min_venue_agree=2)
    st = MomentumState()
    st.venue_votes_sell = 3
    st.local_impulse_bps = 12.0
    st.flow = 0.5
    action, reason, _ = decide(
        st, mid=0.0255, inventory=0, quote_free=96, equity=96, cfg=cfg, score=-0.3
    )
    assert action == "hold"
    assert "dump_watch" in reason or "wait" in reason


def test_flow_alone_without_mid_rise_no_local_buy():
    cfg = MomentumConfig(local_pump_bps=6, local_flow_buy=0.25, min_notional=5, min_venue_agree=2)
    st = MomentumState()
    st.venues_ok = 4
    st.venue_votes_buy = 0
    st.venue_votes_sell = 0
    st.local_impulse_bps = 0.0
    st.local_ret_bps = 0.0
    st.flow = 0.49
    action, reason, size = decide(
        st, mid=0.0255, inventory=0, quote_free=96, equity=96, cfg=cfg, score=0.32
    )
    assert action == "hold"
    assert size == 0
    assert "local_pump" not in reason


def test_lead_pump_with_one_venue_vote():
    cfg = MomentumConfig(buy_score=0.28, min_venue_agree=2, min_notional=5, position_frac=0.65)
    st = MomentumState()
    st.venues_ok = 4
    st.venue_votes_buy = 1
    st.venue_votes_sell = 0
    action, reason, size = decide(
        st,
        mid=0.0255,
        inventory=0,
        quote_free=96,
        equity=96,
        cfg=cfg,
        score=0.40,
    )
    assert action == "buy"
    assert "lead_pump" in reason or "pump" in reason
    assert size > 0
