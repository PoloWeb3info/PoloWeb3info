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


def test_allocate_20_10_6_slots():
    cfg = SmartGridConfig(
        pair_budgets_usdt=(20.0, 10.0, 6.0),
        pair_levels=(5, 4, 3),
        max_active_pairs=3,
        reserve_frac=0.25,
        min_notional=5.0,
    )
    slots = allocate_pair_slots(
        symbols_meta=[
            {"symbol": "A/USDT", "score": 3, "change_15m_bps": 250, "vol_ratio_30m": 2},
            {"symbol": "B/USDT", "score": 2, "change_15m_bps": 220, "vol_ratio_30m": 1.8},
            {"symbol": "C/USDT", "score": 1.5, "change_15m_bps": 210, "vol_ratio_30m": 1.6},
        ],
        equity=90,
        cfg=cfg,
    )
    assert len(slots) == 3
    assert slots[0].budget_usdt >= slots[1].budget_usdt >= slots[2].budget_usdt
    assert slots[0].levels >= 3
    assert sum(s.budget_usdt for s in slots) <= 90 * 0.75 + 0.01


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


def test_trail_sl_starts_at_entry_minus_025():
    cfg = SmartGridConfig(trail_sl_bps=25, stop_loss_bps=25, take_profit_bps=35, max_hold_sec=0)
    st = SmartGridState(entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.9975)
    d = inventory_exit_decision(
        mid=0.9974,  # below 0.9975
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=10.0,
    )
    assert d is not None and d["taker"] is True
    assert "trail_sl" in d["reason"]


def test_trail_sl_ratchets_up_with_pump():
    cfg = SmartGridConfig(
        trail_sl_bps=25, stop_loss_bps=25, use_maker_tp=False, max_hold_sec=0
    )
    st = SmartGridState(entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.9975)
    # Pump to 1.02 → SL rises; no maker TP → hold (None)
    d = inventory_exit_decision(
        mid=1.02,
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=10.0,
    )
    assert d is None
    assert st.trail_sl_px >= 1.017
    assert st.peak_px >= 1.02
    d2 = inventory_exit_decision(
        mid=1.017,
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=11.0,
    )
    assert d2 is not None and d2["taker"] is True


def test_trail_sl_never_moves_down():
    cfg = SmartGridConfig(trail_sl_bps=25, max_hold_sec=0, use_maker_tp=False)
    st = SmartGridState(entry_px=1.0, entry_ts=1.0, peak_px=1.05, trail_sl_px=1.047375)
    d = inventory_exit_decision(
        mid=1.049,  # pullback but still above SL 1.047375
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=20.0,
    )
    assert d is None  # still above trail SL, no TP
    assert st.trail_sl_px >= 1.047


def test_pause_buys_when_long_no_tp():
    cfg = SmartGridConfig(
        pause_buys_when_long=True,
        use_maker_tp=False,
        max_hold_sec=0,
        trail_sl_bps=25,
        stop_loss_bps=25,
        min_notional=5,
        max_tick_bps=50,
        first_bid_bps=18,
        min_step_bps=60,
    )
    st = SmartGridState(
        entry_px=1.0, entry_ts=100.0, peak_px=1.0, trail_sl_px=0.9975, center=1.0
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
    # Hold only — no buys, no maker sells until trail hits
    assert orders == []
    assert "trail" in (st.last_reason or st.inv_guard_reason)


def test_maker_tp_places_resting_sell():
    cfg = SmartGridConfig(
        use_maker_tp=True,
        take_profit_bps=35,
        trail_sl_bps=25,
        max_hold_sec=0,
        min_notional=5,
    )
    st = SmartGridState(
        entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.9975, entry_is_seed=False
    )
    d = inventory_exit_decision(
        mid=1.01,
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=10.0,
    )
    assert d is not None and d["taker"] is False
    assert d["side"] == "sell"
    assert d["price"] > 1.01


def test_orphan_bag_flattens_ioc():
    cfg = SmartGridConfig(use_maker_tp=True, trail_sl_bps=25, min_notional=5)
    st = SmartGridState(
        entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.9975, entry_is_seed=True
    )
    d = inventory_exit_decision(
        mid=1.02,
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=10.0,
    )
    assert d is not None and d["taker"] is True
    assert "orphan" in d["reason"]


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
