
from binance_spot_grid.market_maker import (
    MMConfig,
    MMState,
    book_imbalance,
    compute_quotes,
    note_fill,
    update_vol,
)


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
    # half-spread floor ~ fee+edge → bid below mid
    assert best <= mid * (1 - 0.0010)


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
    # Must clear 2×fee + edge above cost
    floor = 0.026 * (1 + 0.002 + 0.0003)
    assert min(a["price"] for a in asks) >= floor * 0.999


def test_book_imbalance_sign():
    imb = book_imbalance([[0.1, 100], [0.09, 100]], [[0.11, 10]], depth=5)
    assert imb > 0
