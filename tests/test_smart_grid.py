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
    # 90 * 0.75 = 67.5 deployable ≥ 36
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
    assert 10 <= first_bps <= 25  # near-touch, not full 60


def test_max_hold_disabled_by_default():
    cfg = SmartGridConfig(
        max_hold_sec=0,  # off
        stop_loss_bps=10,
        take_profit_bps=28,
        giveback_bps=12,
        min_notional=5,
        max_tick_bps=50,
    )
    st = SmartGridState(entry_px=1.0, entry_ts=1000.0, peak_bps=5)
    d = inventory_exit_decision(
        mid=1.001,
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=2000.0,  # long hold — must NOT force exit
    )
    assert d is not None
    assert d.get("taker") is False  # maker TP only
    assert "max_hold" not in str(d.get("reason") or "")


def test_stop_loss_at_0_1_percent():
    cfg = SmartGridConfig(
        max_hold_sec=0,
        stop_loss_bps=10,  # 0.1%
        take_profit_bps=28,
        giveback_bps=50,
        min_notional=5,
        max_tick_bps=50,
    )
    st = SmartGridState(entry_px=1.0, entry_ts=100.0, peak_bps=0)
    d = inventory_exit_decision(
        mid=0.9989,  # −11 bps
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=110.0,
    )
    assert d is not None and d["taker"] is True
    assert "stop_loss" in d["reason"]


def test_trail_giveback_exits():
    cfg = SmartGridConfig(
        max_hold_sec=9999,
        take_profit_bps=28,
        giveback_bps=12,
        stop_loss_bps=70,
        min_notional=5,
        max_tick_bps=50,
    )
    st = SmartGridState(entry_px=1.0, entry_ts=1.0, peak_bps=40)
    d = inventory_exit_decision(
        mid=1.002,  # +20 bps now, peak was 40 → giveback 20 > 12
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=10.0,
    )
    assert d is not None and d["taker"] is True
    assert "giveback" in d["reason"]


def test_pause_buys_when_long():
    cfg = SmartGridConfig(
        pause_buys_when_long=True,
        max_hold_sec=9999,
        take_profit_bps=28,
        stop_loss_bps=200,
        giveback_bps=50,
        min_notional=5,
        max_tick_bps=50,
        first_bid_bps=18,
        min_step_bps=60,
    )
    st = SmartGridState(entry_px=1.0, entry_ts=100.0, peak_bps=0, center=1.0)
    orders = plan_grid(
        mid=1.0,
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
    assert orders
    assert all(o["side"] == "sell" for o in orders)
    assert not any(o["side"] == "buy" for o in orders)
