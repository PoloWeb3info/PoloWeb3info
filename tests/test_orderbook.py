"""Order book fetch (spot + Alpha) and volume-gen round-trip."""

from __future__ import annotations

from control_panel import orderbook
from binance_spot_grid.volume_gen import (
    VolumeGenConfig,
    VolumeGenState,
    evaluate_and_trade,
    liquidity_ok,
)
from binance_spot_grid.exchange import PaperExchange


def test_spot_orderbook_live() -> None:
    book = orderbook.fetch_spot_orderbook("BTC/USDT", limit=10)
    assert book["source"] == "spot"
    assert book["bids"] and book["asks"]
    assert book["best_bid"] < book["best_ask"]
    assert book["spread_pct"] is not None
    assert book["spread_pct"] >= 0


def test_alpha_orderbook_live() -> None:
    book = orderbook.fetch_alpha_orderbook("SHARE/USDT", limit=10)
    assert book["source"] == "alpha"
    assert book["alpha_trade_symbol"].startswith("ALPHA_")
    assert book["bids"] and book["asks"]
    assert book["spread_pct"] is not None


def test_spread_within_limit() -> None:
    tight = {"spread_pct": 0.0005}
    wide = {"spread_pct": 0.01}
    assert orderbook.spread_within_limit(tight, for_pct := 0.001) is True
    assert orderbook.spread_within_limit(wide, for_pct) is False


def _tight_book(size: float = 0.01, bid_qty: float = 1.0, ask_qty: float = 1.0) -> dict:
    mid = 100.0
    # 0.0005% spread
    bid = mid * (1 - 0.0000025 / 100)
    ask = mid * (1 + 0.0000025 / 100)
    return {
        "best_bid": bid,
        "best_ask": ask,
        "spread_pct": 0.0005,
        "bids": [{"price": bid, "qty": bid_qty}],
        "asks": [{"price": ask, "qty": ask_qty}],
    }


def test_liquidity_ok_both_sides() -> None:
    ok, bq, aq, _ = liquidity_ok(_tight_book(0.01, 1.0, 1.0), 0.01)
    assert ok and bq >= 0.01 and aq >= 0.01
    ok2, _, _, reason = liquidity_ok(_tight_book(0.01, 0.001, 1.0), 0.01)
    assert not ok2 and "bid" in reason


def test_volume_gen_skips_wide_spread() -> None:
    ex = PaperExchange(start_price=100.0, quote_balance=1000.0, base_balance=1.0)
    state = VolumeGenState()
    cfg = VolumeGenConfig(enabled=True, max_spread_pct=0.001, min_interval_sec=1, order_size=0.01)
    book = {
        "best_bid": 100.0,
        "best_ask": 100.1,
        "spread_pct": 0.1,
        "bids": [{"price": 100.0, "qty": 10}],
        "asks": [{"price": 100.1, "qty": 10}],
    }
    assert evaluate_and_trade(exchange=ex, symbol="X/USDT", book=book, cfg=cfg, state=state) == []
    assert state.skipped_wide == 1


def test_volume_gen_skips_thin_side() -> None:
    ex = PaperExchange(start_price=100.0, quote_balance=1000.0, base_balance=0.0)
    state = VolumeGenState()
    cfg = VolumeGenConfig(enabled=True, max_spread_pct=0.001, min_interval_sec=1, order_size=0.01)
    book = _tight_book(0.01, bid_qty=0.001, ask_qty=10.0)
    assert evaluate_and_trade(exchange=ex, symbol="X/USDT", book=book, cfg=cfg, state=state) == []
    assert state.skipped_liquidity == 1


def test_volume_gen_round_trip_on_tight_book() -> None:
    ex = PaperExchange(start_price=100.0, quote_balance=1000.0, base_balance=0.0)
    state = VolumeGenState()
    cfg = VolumeGenConfig(
        enabled=True,
        max_spread_pct=0.001,
        min_interval_sec=0.01,
        order_size=0.01,
        fee_rate=0.001,
    )
    book = _tight_book(0.01, 5.0, 5.0)
    quote_before = ex.quote
    base_before = ex.base
    orders = evaluate_and_trade(exchange=ex, symbol="X/USDT", book=book, cfg=cfg, state=state)
    assert len(orders) == 2
    assert orders[0].side == "buy" and orders[1].side == "sell"
    assert state.round_trips == 1
    assert state.trades == 2
    assert state.last_latency_ms is not None
    # Flat inventory after round-trip (fees drain quote)
    assert abs(ex.base - base_before) < 1e-9
    assert ex.quote < quote_before  # fees only (plus tiny micro-spread)
    # rate limit
    cfg.min_interval_sec = 60.0
    assert evaluate_and_trade(exchange=ex, symbol="X/USDT", book=book, cfg=cfg, state=state) == []
    assert state.skipped_rate >= 1
