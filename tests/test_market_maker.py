
from binance_spot_grid.market_maker import MMConfig, MMState, compute_quotes, update_vol, should_requote

def test_fee_floor_wider_than_touch():
    cfg = MMConfig(order_size=500, max_inventory=2500, maker_fee=0.001, min_edge=0.0003)
    st = MMState()
    mid = 0.0258
    update_vol(st, mid, cfg)
    update_vol(st, mid * 1.0002, cfg)
    q = compute_quotes(mid=mid, inventory=0, cfg=cfg, state=st)
    bids = [x for x in q if x["side"] == "buy"]
    assert bids
    best = max(b["price"] for b in bids)
    # half-spread floor 13bps → bid at most mid*(1-0.0013)
    assert best <= mid * (1 - 0.0012)

def test_inventory_enables_ask():
    cfg = MMConfig(order_size=500, max_inventory=2500)
    st = MMState(); update_vol(st, 0.0258, cfg)
    q = compute_quotes(mid=0.0258, inventory=400, cfg=cfg, state=st)
    assert any(x["side"] == "sell" for x in q)
