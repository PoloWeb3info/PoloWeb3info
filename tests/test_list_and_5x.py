"""Signal-range coins stay tradeable, and a coin that cannot do 10x may trade at 5x."""

import time

import pytest

from tests.fake_futures import FakeFutures, refuse
from tests.test_live_trade_review import COIN, make_book, settle
from trend_bot import ban_guard
from trend_bot.binance import BinancePublic
from trend_bot.live import LiveBook


@pytest.fixture(autouse=True)
def _no_pause():
    ban_guard.reset()
    yield
    ban_guard.reset()


def enter(book, side="LONG", coin=COIN):
    return book.open_signal(coin, side, 1.0, 0, 0, 50_000_000)


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_refused_10x_falls_back_to_5x_and_keeps_the_dollar_exits(tmp_path, side):
    exchange = FakeFutures({COIN: 1.0})
    exchange.max_leverage[COIN] = 5
    book = make_book(tmp_path, exchange)
    trade = enter(book, side)
    assert trade, book.last_error
    assert trade["leverage"] == 5 and trade["margin"] == 6
    assert exchange.leverage[COIN] == 5
    amt, fill = exchange.pos[COIN]
    stop = next(o for o in exchange.algo[COIN] if o["orderType"] == "STOP_MARKET")
    take = next(o for o in exchange.algo[COIN] if o["orderType"] == "TAKE_PROFIT_MARKET")
    assert abs(abs(float(stop["triggerPrice"]) - fill) * abs(amt) - 0.20) < 0.02
    assert abs(abs(float(take["triggerPrice"]) - fill) * abs(amt) - 0.60) < 0.02
    if side == "LONG":
        assert float(stop["triggerPrice"]) < fill < float(take["triggerPrice"])
    else:
        assert float(take["triggerPrice"]) < fill < float(stop["triggerPrice"])


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_refused_5x_skips_with_the_max_leverage(tmp_path, side):
    exchange = FakeFutures({COIN: 1.0})
    exchange.max_leverage[COIN] = 3
    book = make_book(tmp_path, exchange)
    assert enter(book, side) is None
    assert exchange.entries == []
    assert "max leverage 3x" in (book.last_error or "")


@pytest.mark.parametrize("side", ["LONG", "SHORT"])
def test_unknown_leverage_error_does_not_fall_back_to_5x(tmp_path, side):
    exchange = FakeFutures({COIN: 1.0})
    exchange.faults[("ok", "*")] = lambda: refuse(-1001, "Internal error")
    book = make_book(tmp_path, exchange)
    assert enter(book, side) is None
    assert exchange.entries == []
    assert exchange.leverage.get(COIN) != 5


def test_restart_keeps_a_5x_trade_and_its_margin(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    exchange.max_leverage[COIN] = 5
    book = make_book(tmp_path, exchange)
    assert enter(book)
    again = LiveBook(tmp_path / "live.json")
    again.client = exchange.client()
    again.recover_unmanaged()
    settle(again)
    saved = again.state["open"][0]
    assert saved["leverage"] == 5 and saved["margin"] == 6
    assert exchange.without_stop() == []


def test_flip_on_a_5x_coin_opens_the_other_side_at_5x(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    exchange.max_leverage[COIN] = 5
    book = make_book(tmp_path, exchange)
    assert enter(book, "LONG")
    assert book.close_symbol(COIN)
    trade = enter(book, "SHORT")
    assert trade and trade["leverage"] == 5 and trade["margin"] == 6
    assert exchange.pos[COIN][0] < 0 and exchange.without_stop() == []


def test_eight_trades_can_mix_10x_and_5x(tmp_path):
    coins = {f"C{i}USDT": 1.0 for i in range(8)}
    exchange = FakeFutures(coins)
    for name in list(coins)[:4]:
        exchange.max_leverage[name] = 5
    book = make_book(tmp_path, exchange)
    for i, name in enumerate(coins):
        assert enter(book, "LONG" if i % 2 == 0 else "SHORT", name), book.last_error
    assert len(exchange.pos) == 8 and exchange.without_stop() == []
    margins = sorted(p["margin"] for p in book.state["open"])
    assert margins == [3, 3, 3, 3, 6, 6, 6, 6]


def test_5x_entry_skips_when_free_balance_is_below_6(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    exchange.max_leverage[COIN] = 5
    book = make_book(tmp_path, exchange)
    book.available = 5
    exchange._account = lambda q: {"totalWalletBalance": "5", "availableBalance": "5"}
    assert enter(book) is None
    assert exchange.entries == []
    assert "6.00" in (book.last_error or "")


def test_signal_range_coin_stays_when_rank_is_past_50():
    import threading

    api = BinancePublic.__new__(BinancePublic)
    api._cache_lock = threading.Lock()
    api._ticker_cache = None
    api.crypto_perps = lambda: {f"C{i}USDT" for i in range(4)} | {"LOWUSDT"}
    api._get = lambda path: [
        {"symbol": "C0USDT", "lastPrice": "1", "priceChangePercent": "20", "quoteVolume": "25000000"},
        {"symbol": "C1USDT", "lastPrice": "1", "priceChangePercent": "15", "quoteVolume": "25000000"},
        {"symbol": "LOWUSDT", "lastPrice": "1", "priceChangePercent": "-4", "quoteVolume": "25000000"},
        {"symbol": "C2USDT", "lastPrice": "1", "priceChangePercent": "-20", "quoteVolume": "25000000"},
        {"symbol": "C3USDT", "lastPrice": "1", "priceChangePercent": "-30", "quoteVolume": "25000000"},
    ]
    rows = api.top_movers(1)
    names = [r["symbol"] for r in rows]
    assert "LOWUSDT" in names
    assert "C2USDT" not in names
