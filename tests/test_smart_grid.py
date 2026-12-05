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
    ok, why = symbol_tradeable(0.01, 0.0001, cfg)
    assert not ok
    assert "tick_too_coarse" in why


def test_allocate_2x25x2_slots():
    cfg = SmartGridConfig(
        pair_budgets_usdt=(25.0, 25.0),
        pair_levels=(2, 2),
        max_active_pairs=2,
        reserve_frac=0.20,
        min_notional=5.0,
    )
    slots = allocate_pair_slots(
        symbols_meta=[
            {"symbol": "A/USDT", "score": 3, "change_15m_bps": 250, "vol_ratio_30m": 2},
            {"symbol": "B/USDT", "score": 2, "change_15m_bps": 220, "vol_ratio_30m": 1.8},
            {"symbol": "C/USDT", "score": 1.5, "change_15m_bps": 210, "vol_ratio_30m": 1.6},
        ],
        equity=100,
        cfg=cfg,
    )
    assert len(slots) == 2
    assert all(s.levels == 2 for s in slots)
    assert all(s.budget_usdt >= 20 for s in slots)


def test_prearm_ignores_tight_025_trail():
    cfg = SmartGridConfig(
        trail_sl_bps=25,
        trail_arm_bps=60,
        hard_sl_bps=100,
        breakeven_bps=25,
        use_maker_tp=False,
    )
    st = SmartGridState(entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.99)
    d = inventory_exit_decision(
        mid=0.9974,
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
        trail_sl_bps=25, trail_arm_bps=60, hard_sl_bps=100, use_maker_tp=False
    )
    st = SmartGridState(entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.99)
    d = inventory_exit_decision(
        mid=0.989,
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=10.0,
    )
    assert d is not None and d["taker"] is True
    assert "hard" in d["reason"]


def test_peak_giveback_hard_sl_before_arm():
    """≥1% drop from peak must sell even if still > entry−1%."""
    cfg = SmartGridConfig(
        trail_sl_bps=25, trail_arm_bps=60, hard_sl_bps=100, use_maker_tp=False
    )
    st = SmartGridState(entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.99)
    # Pump +0.40% (not enough to arm at +60bps)
    inventory_exit_decision(
        mid=1.004, inventory=20.0, tick_size=0.0001, cfg=cfg, state=st, now=10.0
    )
    assert st.trail_armed is False
    assert st.peak_px >= 1.004
    # 1% off peak → ~0.99396; still above entry−1% (0.99)
    d = inventory_exit_decision(
        mid=0.9939,
        inventory=20.0,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        now=11.0,
    )
    assert d is not None and d["taker"] is True
    assert "peak_hard" in d["reason"] or "hard" in d["reason"]


def test_breakeven_floor_keeps_sl_above_entry_fees():
    cfg = SmartGridConfig(
        trail_sl_bps=25,
        trail_arm_bps=60,
        hard_sl_bps=100,
        breakeven_bps=25,
        use_maker_tp=False,
    )
    st = SmartGridState(entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.99)
    d = inventory_exit_decision(
        mid=1.02, inventory=20.0, tick_size=0.0001, cfg=cfg, state=st, now=10.0
    )
    assert d is None and st.trail_armed
    # Armed SL must be at least breakeven (entry+25bps)
    assert st.trail_sl_px >= 1.0025
    # Giveback through trail → sell still above entry (fee-aware profit lock)
    d2 = inventory_exit_decision(
        mid=1.017, inventory=20.0, tick_size=0.0001, cfg=cfg, state=st, now=11.0
    )
    assert d2 is not None and d2["taker"] is True
    assert float(d2["price"]) > 1.0


def test_trail_sell_after_arm_when_giveback():
    cfg = SmartGridConfig(
        trail_sl_bps=25,
        trail_arm_bps=60,
        hard_sl_bps=100,
        breakeven_bps=25,
        use_maker_tp=False,
    )
    st = SmartGridState(entry_px=1.0, entry_ts=1.0, peak_px=1.0, trail_sl_px=0.99)
    inventory_exit_decision(
        mid=1.03, inventory=20.0, tick_size=0.0001, cfg=cfg, state=st, now=10.0
    )
    assert st.trail_armed
    # peak 1.03 → trail 1.027425; mid below trail but above BE
    d = inventory_exit_decision(
        mid=1.027, inventory=20.0, tick_size=0.0001, cfg=cfg, state=st, now=12.0
    )
    assert d is not None and d["taker"] is True
    assert "trail" in d["reason"]


def test_exit_cooloff_blocks_rebuy():
    cfg = SmartGridConfig(
        exit_cooloff_sec=180, min_notional=5, min_step_bps=60, first_bid_bps=28
    )
    st = SmartGridState(last_exit_ts=1000.0, center=1.0)
    orders = plan_grid(
        mid=1.0,
        inventory=0,
        quote_free=90,
        equity=90,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        budget_usdt=25,
        levels_override=2,
        now=1050.0,
    )
    assert orders == []
    assert "cooloff" in (st.last_reason or "")


def test_bids_anchor_to_mid():
    cfg = SmartGridConfig(
        min_step_bps=60, first_bid_bps=28, min_notional=5, max_tick_bps=50, requote_bps=50
    )
    st = SmartGridState(center=1.05)
    orders = plan_grid(
        mid=1.0,
        inventory=0,
        quote_free=90,
        equity=90,
        tick_size=0.0001,
        cfg=cfg,
        state=st,
        budget_usdt=25,
        levels_override=2,
    )
    buys = [o["price"] for o in orders if o["side"] == "buy"]
    assert buys and max(buys) < 1.0


def test_xpl_tick_ok():
    assert tick_bps(0.00001, 0.025) == 4.0
