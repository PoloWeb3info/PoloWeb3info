"""Order book fetch (spot + Alpha) and spread helper."""

from __future__ import annotations

from control_panel import orderbook
from binance_spot_grid.volume_gen import VolumeGenConfig, VolumeGenState, evaluate_and_trade, next_side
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
    assert orderbook.spread_within_limit(tight, 0.001) is True
    assert orderbook.spread_within_limit(wide, 0.001) is False


def test_volume_gen_skips_wide_spread() -> None:
    ex = PaperExchange(start_price=100.0, quote_balance=1000.0, base_balance=1.0)
    state = VolumeGenState()
    cfg = VolumeGenConfig(enabled=True, max_spread_pct=0.001, min_interval_sec=1, order_size=0.01)
    book = {
        "best_bid": 100.0,
        "best_ask": 100.1,
        "spread_pct": 0.1,
    }
    assert evaluate_and_trade(exchange=ex, symbol="X/USDT", book=book, cfg=cfg, state=state) is None
    assert state.skipped_wide == 1


def test_volume_gen_trades_on_tight_spread() -> None:
    ex = PaperExchange(start_price=100.0, quote_balance=1000.0, base_balance=0.0)
    state = VolumeGenState()
    cfg = VolumeGenConfig(
        enabled=True,
        max_spread_pct=0.001,
        min_interval_sec=0.01,
        side_mode="buy",
        order_size=0.01,
        fee_rate=0.001,
    )
    mid = 100.0
    # 0.0005% spread
    book = {
        "best_bid": mid * (1 - 0.0000025 / 100),
        "best_ask": mid * (1 + 0.0000025 / 100),
        "spread_pct": 0.0005,
    }
    order = evaluate_and_trade(exchange=ex, symbol="X/USDT", book=book, cfg=cfg, state=state)
    assert order is not None
    assert order.side == "buy"
    assert order.status == "closed"
    assert state.trades == 1
    # rate limit (force long interval)
    cfg.min_interval_sec = 60.0
    assert evaluate_and_trade(exchange=ex, symbol="X/USDT", book=book, cfg=cfg, state=state) is None
    assert state.skipped_rate >= 1


def test_next_side_never_both() -> None:
    st = VolumeGenState()
    assert next_side(st, "buy", 0.0, 0.1) == "buy"
    assert next_side(st, "sell", 0.0, 0.1) is None
    assert next_side(st, "sell", 1.0, 0.1) == "sell"
    assert next_side(st, "alternate", 0.0, 0.1) == "buy"
    st.last_side = "buy"
    assert next_side(st, "alternate", 1.0, 0.1) == "sell"
