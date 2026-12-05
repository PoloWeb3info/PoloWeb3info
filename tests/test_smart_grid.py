from binance_spot_grid.smart_grid import (
    SmartGridConfig,
    SmartGridState,
    allocate_pair_slots,
    inventory_exit_decision,
    plan_grid,
    symbol_tradeable,
    tick_bps,
)


def test_rejects_bank_like_coarse_tick():
    cfg = SmartGridConfig(max_tick_bps=50)
    ok, why = symbol_tradeable(0.01, 0.0001, cfg)  # 100 bps/tick
    assert not ok
    assert "tick_too_coarse" in why
    ok2, _ = symbol_tradeable(2.1, 0.01, cfg)  # CREAM ~47 bps — allowed for grid
    assert ok2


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
        budget_usdt=20,
        levels_override=4,
    )
    assert st.step_bps >= 60
    assert any(o["side"] == "buy" for o in orders)


def test_xpl_tick_ok():
    assert tick_bps(0.00001, 0.025) == 4.0
    ok, _ = symbol_tradeable(0.025, 0.00001, SmartGridConfig())
    assert ok


def test_allocate_4x6x3_slots_stretch_for_min_notional():
    cfg = SmartGridConfig(
        pair_budgets_usdt=(6.0, 6.0, 6.0, 6.0),
        pair_levels=(3, 3, 3, 3),
        max_active_pairs=4,
        reserve_frac=0.15,
        min_notional=5.0,
    )
    slots = allocate_pair_slots(
        symbols_meta=[
            {"symbol": "A/USDT", "score": 3, "change_15m_bps": 250, "vol_ratio_30m": 2},
            {"symbol": "B/USDT", "score": 2, "change_15m_bps": 220, "vol_ratio_30m": 1.8},
            {"symbol": "C/USDT", "score": 1.5, "change_15m_bps": 210, "vol_ratio_30m": 1.6},
            {"symbol": "D/USDT", "score": 1.2, "change_15m_bps": 200, "vol_ratio_30m": 1.5},
        ],
        equity=100,
        cfg=cfg,
    )
    assert len(slots) == 4
    assert all(s.levels == 3 for s in slots)
    # $6 alone cannot fund 3×$5 — allocator stretches so 3 orders can place
    assert all(s.budget_usdt >= 15 for s in slots)
    assert sum(s.budget_usdt for s in slots) <= 100 * 0.85 + 0.01


def test_first_bid_near_touch():
    cfg = SmartGridConfig(min_step_bps=60, first_bid_bps=18, min_notional=5, max_tick_bps=50)
    st = SmartGridState()
    orders = plan_grid(
        mid=1.0,
        inventory=0,
        quote_free=90,
        equity=90,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        budget_usdt=20,
        levels_override=3,
    )
    buys = sorted([o["price"] for o in orders if o["side"] == "buy"], reverse=True)
    assert buys
    first_bps = (1.0 - buys[0]) / 1.0 * 10_000
    assert 10 <= first_bps <= 25


def test_prearm_ignores_tight_025_trail():
    """Before +0.50% pump, −0.25% noise must NOT stop out (fee bleed)."""
    cfg = SmartGridConfig(
        trail_sl_bps=25,
        trail_arm_bps=50,
        hard_sl_bps=80,
        use_maker_tp=False,
        max_hold_sec=0,
    )
    st = SmartGridState(entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.9975)
    d = inventory_exit_decision(
        mid=0.9974,  # −26 bps — old logic sold; new pre-arm holds
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=10.0,
    )
    assert d is None
    assert st.trail_armed is False


def test_hard_sl_fires_before_arm():
    cfg = SmartGridConfig(
        trail_sl_bps=25, trail_arm_bps=50, hard_sl_bps=80, use_maker_tp=False
    )
    st = SmartGridState(entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.992)
    d = inventory_exit_decision(
        mid=0.9915,  # −85 bps dump
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=10.0,
    )
    assert d is not None and d["taker"] is True
    assert "hard" in d["reason"]


def test_trail_sl_ratchets_up_after_arm():
    cfg = SmartGridConfig(
        trail_sl_bps=25,
        trail_arm_bps=50,
        hard_sl_bps=80,
        use_maker_tp=False,
        max_hold_sec=0,
    )
    st = SmartGridState(entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.992)
    # Pump +2% → arm trail; hold
    d = inventory_exit_decision(
        mid=1.02,
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=10.0,
    )
    assert d is None
    assert st.trail_armed is True
    assert st.trail_sl_px >= 1.017
    assert st.peak_px >= 1.02
    # Pullback still above trail — hold; SL does not move down
    d_hold = inventory_exit_decision(
        mid=1.018,
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=10.5,
    )
    assert d_hold is None
    assert st.trail_sl_px >= 1.017
    d2 = inventory_exit_decision(
        mid=1.017,
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=11.0,
    )
    assert d2 is not None and d2["taker"] is True
    assert "trail" in d2["reason"]


def test_trail_sl_never_moves_down():
    cfg = SmartGridConfig(
        trail_sl_bps=25, trail_arm_bps=50, hard_sl_bps=80, use_maker_tp=False
    )
    st = SmartGridState(
        entry_px=1.0,
        entry_ts=1.0,
        peak_px=1.05,
        trail_sl_px=1.047375,
        trail_armed=True,
    )
    d = inventory_exit_decision(
        mid=1.049,  # pullback but still above SL
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=20.0,
    )
    assert d is None
    assert st.trail_sl_px >= 1.047


def test_pause_buys_when_long_no_tp():
    cfg = SmartGridConfig(
        pause_buys_when_long=True,
        use_maker_tp=False,
        max_hold_sec=0,
        trail_sl_bps=25,
        trail_arm_bps=50,
        hard_sl_bps=80,
        min_notional=5,
        max_tick_bps=50,
        first_bid_bps=18,
        min_step_bps=60,
    )
    st = SmartGridState(
        entry_px=1.0, entry_ts=100.0, peak_px=1.0, trail_sl_px=0.992, center=1.0
    )
    orders = plan_grid(
        mid=1.01,
        inventory=20.0,
        quote_free=50,
        equity=70,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        budget_usdt=20,
        levels_override=3,
        now=110.0,
    )
    assert orders == []


def test_no_sell_until_trail_armed_or_hard():
    cfg = SmartGridConfig(
        use_maker_tp=False,
        trail_sl_bps=25,
        trail_arm_bps=50,
        hard_sl_bps=80,
        max_hold_sec=0,
        min_notional=5,
    )
    st = SmartGridState(
        entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.992, entry_is_seed=False
    )
    d = inventory_exit_decision(
        mid=1.01,  # +100bps — not armed yet (need 50... wait 100>=50 arms!)
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=10.0,
    )
    # +1% arms trail; still above trail SL → hold
    assert d is None
    assert st.trail_armed is True


def test_seed_bag_still_waits_for_trail():
    cfg = SmartGridConfig(
        use_maker_tp=False, trail_sl_bps=25, trail_arm_bps=50, hard_sl_bps=80, min_notional=5
    )
    st = SmartGridState(
        entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.992, entry_is_seed=True
    )
    d = inventory_exit_decision(
        mid=1.02,
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=10.0,
    )
    assert d is None


def test_bids_anchor_to_mid_not_stale_center():
    cfg = SmartGridConfig(
        min_step_bps=60, first_bid_bps=18, min_notional=5, max_tick_bps=50, requote_bps=50
    )
    st = SmartGridState(center=1.05)  # stale high center
    orders = plan_grid(
        mid=1.0,
        inventory=0,
        quote_free=90,
        equity=90,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        budget_usdt=20,
        levels_override=3,
    )
    buys = [o["price"] for o in orders if o["side"] == "buy"]
    assert buys
    assert max(buys) < 1.0  # never cross mid / ask


def test_exit_cooloff_blocks_rebuy():
    cfg = SmartGridConfig(exit_cooloff_sec=120, min_notional=5, min_step_bps=60, first_bid_bps=18)
    st = SmartGridState(last_exit_ts=1000.0, center=1.0)
    orders = plan_grid(
        mid=1.0,
        inventory=0,
        quote_free=90,
        equity=90,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        budget_usdt=20,
        levels_override=3,
        now=1050.0,  # 50s later < 120
    )
    assert orders == []
    assert "cooloff" in (st.last_reason or "")
