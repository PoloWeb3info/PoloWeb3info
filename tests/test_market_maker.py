
from binance_spot_grid.market_maker import (
    MMConfig,
    MMState,
    book_imbalance,
    compute_quotes,
    note_fill,
    update_trend,
    update_vol,
)


def test_fee_floor_wider_than_touch_in_range():
    cfg = MMConfig(order_size=500, max_inventory=2500, maker_fee=0.001, min_edge=0.0003)
    st = MMState()
    mid = 0.0258
    for _ in range(5):
        update_vol(st, mid, cfg)
        update_trend(st, mid, cfg, 0.0)
    assert st.regime == "range"
    q = compute_quotes(mid=mid, inventory=0, cfg=cfg, state=st)
    bids = [x for x in q if x["side"] == "buy"]
    assert bids
    best = max(b["price"] for b in bids)
    assert best <= mid * (1 - 0.0008)


def test_inventory_enables_ask():
    cfg = MMConfig(order_size=500, max_inventory=2500, target_inventory_frac=0.45)
    st = MMState()
    update_vol(st, 0.0258, cfg)
    q = compute_quotes(mid=0.0258, inventory=400, cfg=cfg, state=st)
    assert any(x["side"] == "sell" for x in q)


def test_cost_basis_raises_ask():
    cfg = MMConfig(order_size=500, max_inventory=2500, maker_fee=0.001, min_edge=0.0003)
    st = MMState()
    update_vol(st, 0.026, cfg)
    note_fill(st, side="buy", price=0.026, amount=500)
    q = compute_quotes(mid=0.026, inventory=500, cfg=cfg, state=st)
    asks = [x for x in q if x["side"] == "sell"]
    assert asks
    floor = 0.026 * (1 + 0.002 + 0.0003)
    assert min(a["price"] for a in asks) >= floor * 0.999


def test_book_imbalance_sign():
    imb = book_imbalance([[0.1, 100], [0.09, 100]], [[0.11, 10]], depth=5)
    assert imb > 0


def test_bull_joins_touch_for_fills():
    cfg = MMConfig(order_size=1800, max_inventory=3800, tick_size=0.00001)
    st = MMState()
    # Drive bullish EMA
    px = 0.0270
    for _ in range(30):
        px *= 1.0008
        update_vol(st, px, cfg)
        update_trend(st, px, cfg, imbalance=0.4)
    assert st.regime == "bull"
    mid = px
    bb, ba = mid - 0.00001, mid + 0.00001
    q = compute_quotes(
        mid=mid, inventory=0, cfg=cfg, state=st, imbalance=0.4, best_bid=bb, best_ask=ba
    )
    bids = [x for x in q if x["side"] == "buy"]
    assert bids
    best = max(b["price"] for b in bids)
    # Must sit on/near touch — not 50bps away
    assert best >= bb - cfg.tick_size
    assert (mid - best) / mid * 10_000 < 15


def test_bear_suppresses_outer_buys():
    cfg = MMConfig(order_size=1800, max_inventory=3800, quote_levels=3)
    st = MMState()
    px = 0.028
    for _ in range(30):
        px *= 0.9992
        update_vol(st, px, cfg)
        update_trend(st, px, cfg, imbalance=-0.4)
    assert st.regime == "bear"
    q = compute_quotes(
        mid=px,
        inventory=800,
        cfg=cfg,
        state=st,
        imbalance=-0.4,
        best_bid=px - 0.00001,
        best_ask=px + 0.00001,
    )
    buys = [x for x in q if x["side"] == "buy"]
    sells = [x for x in q if x["side"] == "sell"]
    assert sells  # lose-safe exit
    assert len(buys) <= 1  # outer buys suppressed


def test_flow_signal_blends_tape():
    from binance_spot_grid.market_maker import combine_flow_signal

    s = combine_flow_signal(depth_imb=0.5, trade_flow=0.5, large_flow=0.0)
    assert s > 0.4


def test_hard_stop_dumps_at_touch():
    cfg = MMConfig(
        order_size=1800,
        max_inventory=3800,
        inv_soft_stop_bps=25,
        inv_hard_stop_bps=90,
        tick_size=0.00001,
        safe_alpha=False,
    )
    st = MMState()
    note_fill(st, side="buy", price=0.02726, amount=2000)
    mid = 0.02726 * (1 - 0.0100)  # −100 bps → hard stop
    bb, ba = mid - 0.00001, mid + 0.00001
    q = compute_quotes(
        mid=mid, inventory=2000, cfg=cfg, state=st, best_bid=bb, best_ask=ba
    )
    assert st.stop_level == "hard"
    assert not any(x["side"] == "buy" for x in q)
    asks = [x for x in q if x["side"] == "sell"]
    assert asks
    assert min(a["price"] for a in asks) <= ba + cfg.tick_size


def test_soft_stop_does_not_sell_below_cost_plus_fees():
    cfg = MMConfig(
        order_size=1800,
        max_inventory=3800,
        inv_soft_stop_bps=25,
        inv_hard_stop_bps=90,
        maker_fee=0.001,
        tick_size=0.00001,
        safe_alpha=False,
        no_average_down=True,
    )
    st = MMState()
    note_fill(st, side="buy", price=0.02726, amount=2000)
    mid = 0.02726 * (1 - 0.0030)  # −30 bps → soft only (< hard 90)
    q = compute_quotes(mid=mid, inventory=2000, cfg=cfg, state=st)
    assert st.stop_level == "soft"
    floor = 0.02726 * (1 + 0.002 + 0.0001)
    asks = [x for x in q if x["side"] == "sell"]
    assert asks
    assert min(a["price"] for a in asks) >= floor * 0.999
    assert not any(x["side"] == "buy" for x in q)


def test_dust_inventory_clears_hard_stop_and_allows_bids():
    """Leftover dust + stale avg_cost must not lock hard-stop / block entries."""
    cfg = MMConfig(
        order_size=1800,
        max_inventory=3800,
        inv_soft_stop_bps=20,
        inv_hard_stop_bps=55,
        min_stop_notional_usdt=5.0,
        tick_size=0.00001,
        safe_alpha=False,
    )
    st = MMState()
    st.avg_cost = 0.02742
    st.inv_base = 0.0104
    mid = 0.02592  # would be −547bps if stops applied to dust
    # Drive bear tape
    px = 0.0275
    for _ in range(25):
        px *= 0.999
        update_vol(st, px, cfg)
        update_trend(st, px, cfg, imbalance=-0.3)
    q = compute_quotes(
        mid=mid,
        inventory=0.0104,
        cfg=cfg,
        state=st,
        imbalance=-0.3,
        best_bid=mid - 0.00001,
        best_ask=mid + 0.00001,
    )
    assert st.avg_cost == 0.0
    assert st.stop_level == ""
    assert any(x["side"] == "buy" for x in q)


def test_bybit_buy_lead_chases_binance_bid():
    from binance_spot_grid.market_maker import update_bybit_lead

    cfg = MMConfig(
        order_size=1800,
        max_inventory=3800,
        bybit_lead=True,
        bybit_lead_bps=12.0,
        bybit_ret_bps=15.0,
        tick_size=0.00001,
        safe_alpha=False,
        bybit_buy_needs_uptrend=False,
    )
    st = MMState()
    st.regime = "range"
    mid = 0.02600
    # Two ticks so ret EWMA confirms upward move + basis
    update_bybit_lead(st, binance_mid=mid, bybit_mid=mid, cfg=cfg)
    bybit = mid * 1.0020  # +20bps ahead
    update_bybit_lead(st, binance_mid=mid, bybit_mid=bybit, cfg=cfg)
    assert st.lead_side == "buy"
    bb, ba = mid - 0.00001, mid + 0.00001
    q = compute_quotes(
        mid=mid,
        inventory=0,
        cfg=cfg,
        state=st,
        best_bid=bb,
        best_ask=ba,
        bybit_mid=bybit,
    )
    bids = [x for x in q if x["side"] == "buy"]
    assert bids
    assert max(b["price"] for b in bids) >= bb - cfg.tick_size


def test_vol_brake_skips_quotes():
    cfg = MMConfig(order_size=1800, max_inventory=3800, safe_alpha=True, vol_brake_sigma=0.001)
    st = MMState()
    st.sigma = 0.005
    q = compute_quotes(mid=0.026, inventory=0, cfg=cfg, state=st)
    assert q == []
    assert st.vol_brake is True


def test_no_average_down_while_underwater():
    cfg = MMConfig(
        order_size=1800,
        max_inventory=3800,
        inv_soft_stop_bps=25,
        inv_hard_stop_bps=90,
        no_average_down=True,
        safe_alpha=False,
        bybit_lead=False,
        tick_size=0.00001,
    )
    st = MMState()
    note_fill(st, side="buy", price=0.0260, amount=2000)
    mid = 0.02595  # mild red, not soft stop yet
    q = compute_quotes(mid=mid, inventory=2000, cfg=cfg, state=st)
    assert not any(x["side"] == "buy" for x in q)


def test_hard_stop_sets_cooloff_blocks_rebuy():
    cfg = MMConfig(
        order_size=1800,
        max_inventory=3800,
        inv_soft_stop_bps=25,
        inv_hard_stop_bps=90,
        hard_cooloff_sec=300,
        safe_alpha=False,
        bybit_lead=False,
        tick_size=0.00001,
    )
    st = MMState()
    note_fill(st, side="buy", price=0.027, amount=2000)
    mid = 0.027 * (1 - 0.01)
    bb, ba = mid - 0.00001, mid + 0.00001
    compute_quotes(mid=mid, inventory=2000, cfg=cfg, state=st, best_bid=bb, best_ask=ba)
    assert st.stop_level == "hard"
    assert st.cooloff_until > 0
    # After flatten dust, cooloff must still block bids
    st.avg_cost = 0.0
    st.inv_base = 0.0
    q2 = compute_quotes(mid=mid, inventory=0, cfg=cfg, state=st, best_bid=bb, best_ask=ba)
    assert st.stop_level == "cooloff"
    assert not any(x["side"] == "buy" for x in q2)
