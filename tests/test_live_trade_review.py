"""Order safety found missing in the 28 Dec 2026 review of a2f45e2. Each test states the safe behaviour."""

import threading
import time

import httpx
import pytest

from tests.fake_futures import FakeFutures, lost, no_reply, refuse
from trend_bot import ban_guard
from trend_bot.engine import Engine
from trend_bot.live import LiveBook

COIN = "AAAUSDT"


@pytest.fixture(autouse=True)
def _no_pause():
    ban_guard.reset()
    yield
    ban_guard.reset()


def make_book(tmp_path, exchange):
    book = LiveBook(tmp_path / "live.json")
    book.client = exchange.client()
    book.wallet = book.available = 100
    return book


def buy(book, coin=COIN, price=1.0):
    return book.open_signal(coin, "LONG", price, 0, 0, 50_000_000)


def settle(book, passes=5):
    for _ in range(passes):
        try:
            book.sync()
        except Exception:
            pass


def make_engine(tmp_path, exchange):
    engine = Engine(tmp_path)
    engine.book.client = exchange.client()
    engine.book.wallet = engine.book.available = 100
    engine.coins = [{"symbol": c, "price": p, "quote_volume": 50_000_000} for c, p in exchange.prices.items()]
    engine.api.book_ticker = lambda s: (exchange.prices[s] * 0.9999, exchange.prices[s] * 1.0001)
    engine.switch_path.write_text('{"enabled": true}')
    engine.spike.feed.connected = True
    engine.spike.started_at = time.time() - 30
    engine.trade_armed_coins.update(exchange.prices)
    return engine


def send(engine, coin, side="LONG", start=None):
    now = time.time()
    price = next(r["price"] for r in engine.coins if r["symbol"] == coin)
    engine.spike.feed.last_beat_at = now
    engine.spike.feed.note_forming(coin, {"time": int(now) // 60 * 60, "close": price, "quote_volume": 1}, now)
    event = {"side": side, "start_time": int(start or now), "price": price, "trigger_time": now}
    engine._maybe_order(coin, event, engine.coins[0], now)


@pytest.mark.parametrize("reply", ["timeout", "status_unknown_503"])
def test_entry_with_a_lost_reply_never_stays_without_a_stop(tmp_path, reply):
    exchange = FakeFutures({COIN: 1.0})

    def unknown():
        exchange._fill(exchange.log[-1][1])
        return refuse(-1007, "Timeout waiting for response from backend server. Send status unknown; execution status unknown.", 503)

    exchange.faults[("entry", 1)] = lost if reply == "timeout" else unknown
    book = make_book(tmp_path, exchange)
    buy(book)
    settle(book)
    assert exchange.without_stop() == []
    assert len(exchange.entries) == 1


def test_failed_stop_and_failed_cancel_never_leave_a_position_without_a_stop(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    exchange.faults[("stop", 1)] = no_reply
    exchange.faults[("cancel_orders", 1)] = no_reply
    exchange.faults[("cancel_algos", 1)] = no_reply
    book = make_book(tmp_path, exchange)
    buy(book)
    settle(book)
    assert exchange.without_stop() == []


def test_partly_filled_close_never_leaves_the_rest_without_a_stop(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    exchange.faults[("stop", 1)] = lambda: refuse(-1001, "Internal error")

    def half():
        q = exchange.log[-1][1]
        return httpx.Response(200, json=exchange._fill(q, 0.5))

    exchange.faults[("close", 1)] = half
    book = make_book(tmp_path, exchange)
    buy(book)
    settle(book)
    assert exchange.without_stop() == []


def test_unknown_entries_count_toward_the_eight_trade_limit(tmp_path):
    coins = {f"C{i}USDT": 1.0 for i in range(10)}
    exchange = FakeFutures(coins)
    exchange.faults[("entry", 1)] = lost
    exchange.faults[("entry", 2)] = lost
    engine = make_engine(tmp_path, exchange)
    for coin in coins:
        try:
            send(engine, coin)
        except Exception:
            pass
    engine.spike.stop()
    assert exchange.max_open <= 8


@pytest.mark.parametrize("slip", [0.0001, 0.0005, 0.001])
def test_a_slightly_worse_buy_fill_keeps_the_trade(tmp_path, slip):
    exchange = FakeFutures({COIN: 1.0})
    exchange.slip = slip
    book = make_book(tmp_path, exchange)
    assert buy(book) is not None
    assert COIN in exchange.pos and exchange.without_stop() == []
    assert exchange.calls.get("close", 0) == 0


def test_shutdown_during_an_order_does_not_leave_a_position_without_a_stop(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    engine = make_engine(tmp_path, exchange)
    filled = threading.Event()

    def slow_reply():
        q = exchange.log[-1][1]
        row = exchange._fill(q)
        filled.set()
        time.sleep(0.3)
        return httpx.Response(200, json=row)

    exchange.faults[("entry", 1)] = slow_reply

    def order():
        try:
            send(engine, COIN)
        except Exception:
            pass

    worker = threading.Thread(target=order)
    worker.start()
    assert filled.wait(5)
    engine.stop()
    worker.join(10)
    assert exchange.without_stop() == []


def test_restart_keeps_a_trade_that_already_has_its_stop(tmp_path):
    """The process died after the stop was placed and before the trade was saved."""
    exchange = FakeFutures({COIN: 1.0})
    exchange.pos[COIN] = (29.0, 1.0)
    exchange.orders[1] = {
        "orderId": 1, "clientOrderId": "tb" + "a" * 16, "symbol": COIN, "side": "BUY",
        "avgPrice": "1.0", "executedQty": "29", "cumQuote": "29", "status": "FILLED",
    }
    exchange.algo[COIN] = [{"orderType": "STOP_MARKET", "side": "SELL", "triggerPrice": "0.9931"}]
    book = make_book(tmp_path, exchange)
    book.recover_unmanaged()
    assert COIN in exchange.pos and exchange.without_stop() == []
    assert [p["symbol"] for p in book.snapshot()["open"]] == [COIN]


def test_many_signals_together_open_eight_trades_once_each(tmp_path):
    coins = {f"C{i}USDT": 1.0 for i in range(12)}
    exchange = FakeFutures(coins)
    engine = make_engine(tmp_path, exchange)
    for coin in coins:
        send(engine, coin, start=1)
        send(engine, coin, start=1)
    engine.spike.stop()
    assert len(exchange.entries) == 8 and len({row[0] for row in exchange.entries}) == 8
    assert exchange.without_stop() == []
