"""Attacks on the order guard in a61e161. Each test states the safe behaviour."""

import json
import threading
import time

import httpx
import pytest

from tests.fake_futures import FakeFutures, lost, no_reply, refuse
from tests.test_live_trade_review import COIN, buy, make_book, make_engine, send, settle
from trend_bot import ban_guard
from trend_bot.engine import Engine
from trend_bot.live import BinanceSigned


@pytest.fixture(autouse=True)
def _no_pause():
    ban_guard.reset()
    yield
    ban_guard.reset()


def hand_open(exchange, symbol, qty, stop=None):
    """The user opens a position in the Binance app."""
    row = exchange._fill({"symbol": symbol, "side": "BUY", "quantity": str(qty), "newClientOrderId": "ios_hand1"})
    exchange.entries.pop()
    if stop:
        exchange.algo[symbol] = [{"orderType": "STOP_MARKET", "side": "SELL", "triggerPrice": str(stop)}]
    return row


def fail_reads_after_entry(exchange, count=4):
    """The entry's own position reads fail too. Reads before the entry still work."""
    def after_entry():
        if exchange.calls.get("entry") and exchange.unread > 0:
            exchange.unread -= 1
            no_reply()

    exchange.unread = count
    exchange.faults[("positions", "*")] = after_entry


def flat(exchange, symbol):
    exchange.pos.pop(symbol, None)
    exchange.algo.pop(symbol, None)


# Lost replies

def test_lookup_and_position_read_also_fail(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    exchange.faults[("entry", 1)] = lost
    for n in (1, 2, 3):
        exchange.faults[("query", n)] = no_reply
    book = make_book(tmp_path, exchange)
    fail_reads_after_entry(exchange)
    buy(book)
    settle(book, 10)
    assert COIN in exchange.pos and exchange.without_stop() == []
    assert len(exchange.entries) == 1 and [p["symbol"] for p in book.snapshot()["open"]] == [COIN]


def late_fill(exchange):
    held = {}

    def not_yet():
        held.update(exchange.log[-1][1])
        raise httpx.ReadTimeout("timed out")

    exchange.faults[("entry", 1)] = not_yet
    return lambda: exchange._fill(held)


def test_order_reported_missing_then_filled_gets_a_stop(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    fill = late_fill(exchange)
    book = make_book(tmp_path, exchange)
    buy(book)
    fill()
    settle(book)
    assert COIN in exchange.pos and exchange.without_stop() == []


def test_order_reported_missing_then_filled_stays_inside_the_eight(tmp_path):
    coins = {f"C{i}USDT": 1.0 for i in range(9)}
    exchange = FakeFutures(coins)
    fill = late_fill(exchange)
    engine = make_engine(tmp_path, exchange)
    for coin in coins:
        send(engine, coin)
    fill()
    engine.spike.stop()
    assert exchange.max_open <= 8


def test_partial_lookup_does_not_widen_the_stop(tmp_path):
    """The lookup catches the order at 3 of 29 filled. The rest fills a moment later."""
    exchange = FakeFutures({COIN: 1.0})
    exchange.faults[("entry", 1)] = lost

    def early():
        row = next(iter(exchange.orders.values()))
        return httpx.Response(200, json={**row, "executedQty": "3", "cumQuote": "3", "status": "PARTIALLY_FILLED"})

    exchange.faults[("query", 1)] = early
    book = make_book(tmp_path, exchange)
    buy(book)
    settle(book)
    amt, entry = exchange.pos[COIN]
    stop = next(float(o["triggerPrice"]) for o in exchange.algo[COIN] if o["orderType"] == "STOP_MARKET")
    assert (entry - stop) * amt < 0.25


def test_entry_that_never_reached_binance_gives_its_slot_back(tmp_path, monkeypatch):
    exchange = FakeFutures({COIN: 1.0, "BBBUSDT": 1.0})
    exchange.faults[("entry", 1)] = no_reply
    exchange.faults[("query", 1)] = no_reply
    exchange.faults[("query", 2)] = no_reply
    book = make_book(tmp_path, exchange)
    book.max_open = 1
    assert buy(book) is None
    settle(book, 10)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 90)  # The slot is held for about a minute.
    settle(book, 10)
    assert exchange.pos == {}
    assert buy(book, "BBBUSDT") is not None, book.last_error


def test_trade_closed_for_a_big_fill_gives_its_slot_back(tmp_path):
    exchange = FakeFutures({COIN: 1.0, "BBBUSDT": 1.0})
    exchange.slip = 0.09
    book = make_book(tmp_path, exchange)
    book.max_open = 1
    assert buy(book) is None and exchange.pos == {}
    assert "above $31.50" in book.last_error
    exchange.slip = 0.0
    settle(book, 10)
    assert buy(book, "BBBUSDT") is not None, book.last_error


# Fill above $31.50 and closes that keep failing

@pytest.mark.parametrize("stop_works", [True, False])
def test_big_fill_with_a_failing_close(tmp_path, stop_works):
    exchange = FakeFutures({COIN: 1.0})
    exchange.slip = 0.09
    exchange.faults[("close", "*")] = lambda: refuse(-1001, "Internal error")
    if not stop_works:
        exchange.faults[("stop", "*")] = lambda: refuse(-1001, "Internal error")
    exchange.prices[COIN] = 1.0
    book = make_book(tmp_path, exchange)
    buy(book)
    exchange.prices[COIN] = 1.09
    settle(book)
    exchange.faults.clear()
    settle(book)
    assert exchange.without_stop() == []


# Hand trades and the bot's own trades

def test_hand_trade_on_a_coin_the_bot_traded_before_is_left_alone(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    flat(exchange, COIN)  # The bot's trade hits its target.
    settle(book)
    hand_open(exchange, COIN, 5000)
    settle(book)
    assert exchange.pos[COIN][0] == 5000
    assert exchange.algo.get(COIN, []) == []


def test_hand_trade_with_its_own_stop_gets_no_bot_target(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    hand_open(exchange, COIN, 5000, stop=0.9)
    settle(book)
    assert [o["orderType"] for o in exchange.algo[COIN]] == ["STOP_MARKET"]


def test_lost_book_still_protects_the_bots_own_trade(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    assert buy(make_book(tmp_path, exchange))
    exchange.algo.clear()
    (tmp_path / "live.json").write_text("{broken")
    book = make_book(tmp_path, exchange)
    book.recover_unmanaged()
    settle(book)
    assert COIN in exchange.pos and exchange.without_stop() == []


# Restart

def test_restart_adds_the_missing_target(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    exchange.faults[("target", 1)] = no_reply
    assert buy(make_book(tmp_path, exchange))
    book = make_book(tmp_path, exchange)
    book.recover_unmanaged()
    assert sorted(o["orderType"] for o in exchange.algo[COIN]) == ["STOP_MARKET", "TAKE_PROFIT_MARKET"]


@pytest.mark.parametrize("price", [1.0, 0.98])
def test_entry_that_filled_while_the_bot_was_down(tmp_path, price):
    exchange = FakeFutures({COIN: 1.0})
    exchange.faults[("entry", 1)] = lost
    exchange.faults[("query", "*")] = no_reply
    exchange.faults[("algos", "*")] = no_reply
    book = make_book(tmp_path, exchange)
    fail_reads_after_entry(exchange)
    buy(book)
    assert exchange.without_stop() == [COIN]
    exchange.faults.clear()
    exchange.prices[COIN] = price
    again = make_book(tmp_path, exchange)
    again.recover_unmanaged()
    assert exchange.without_stop() == []


def test_failed_first_connect_is_retried_so_a_lost_entry_gets_its_stop(tmp_path, monkeypatch):
    exchange = FakeFutures({COIN: 1.0})
    (tmp_path / "live.json").write_text(json.dumps({"pending_entries": {COIN: {"id": "tbx", "side": "LONG", "qty": "29"}}}))
    exchange.pos[COIN] = (29.0, 1.0)
    exchange.faults[("account", 1)] = no_reply
    monkeypatch.setattr("trend_bot.engine.KeyStore.load", lambda self: ("k" * 16, "s" * 16))
    real = BinanceSigned.__init__

    def init(self, *args, **kwargs):
        real(self, *args, **kwargs)
        self._client = httpx.Client(transport=httpx.MockTransport(exchange._handle))
        self._filters = {COIN: {"step": "1", "tick": "0.0001", "min_qty": 1.0, "min_notional": 5.0}}
        self._filters_at = time.time()

    monkeypatch.setattr(BinanceSigned, "__init__", init)
    engine = Engine(tmp_path)
    engine.api.top_movers = lambda *a, **k: []
    engine.spike.feed.watch = lambda symbols: None
    engine.scan_sec = 0.02
    engine.start()
    end = time.time() + 6
    while time.time() < end and exchange.without_stop():
        time.sleep(0.05)
    engine.stop()
    assert exchange.without_stop() == []


def test_adoption_never_guesses_the_price_step(tmp_path, monkeypatch):
    """exchangeInfo cannot be read after a restart. The coin trades at $0.05 with a 0.00001 tick."""
    exchange = FakeFutures({"LOWUSDT": 0.05}, tick="0.00001")
    book = make_book(tmp_path, exchange)
    book.client._filters = {}
    book.client._filters_at = 0.0
    monkeypatch.setattr("trend_bot.live.httpx.get", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectTimeout("x")))
    book.state["pending_entries"] = {"LOWUSDT": {"id": "tbx", "side": "LONG", "qty": "594"}}
    exchange.pos["LOWUSDT"] = (594.0, 0.05)
    settle(book)
    for order in exchange.algo.get("LOWUSDT", []):
        if order["orderType"] == "STOP_MARKET":
            assert (0.05 - float(order["triggerPrice"])) * 594 < 0.5


# Several threads

def test_sync_running_beside_entries_and_closes(tmp_path):
    coins = {f"C{i}USDT": 1.0 for i in range(6)}
    exchange = FakeFutures(coins)
    exchange.latency = 0.002
    book = make_book(tmp_path, exchange)
    done = threading.Event()
    naked_for = {}
    worst = [0.0]
    errors = []

    def syncing():
        while not done.is_set():
            try:
                book.sync()
            except Exception as exc:
                errors.append(repr(exc))

    def watching():
        while not done.is_set():
            with exchange.lock:
                now, bare = time.time(), set(exchange.without_stop())
            for coin in list(naked_for):
                if coin not in bare:
                    worst[0] = max(worst[0], now - naked_for.pop(coin))
            for coin in bare:
                naked_for.setdefault(coin, now)
            time.sleep(0.001)

    threads = [threading.Thread(target=syncing) for _ in range(3)] + [threading.Thread(target=watching)]
    [t.start() for t in threads]
    for _round in range(5):
        for coin in coins:
            assert buy(book, coin), book.last_error
        for coin in coins:
            book.close_symbol(coin, "MANUAL")
    done.set()
    [t.join() for t in threads]
    settle(book)
    assert errors == []
    assert exchange.pos == {} and book.snapshot()["open"] == []
    assert len(exchange.entries) == 30
    assert worst[0] < 0.5


def test_shutdown_does_not_hang_and_the_next_start_protects_the_trade(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    engine = make_engine(tmp_path, exchange)

    def silent():
        time.sleep(4)
        raise httpx.ReadTimeout("timed out")

    exchange.faults[("entry", 1)] = lambda: (time.sleep(4), "lost")[1]
    for name in ("query", "stop", "algos", "close", "cancel_algos", "cancel_orders"):
        exchange.faults[(name, "*")] = silent
    worker = threading.Thread(target=lambda: send(engine, COIN), daemon=True)
    worker.start()
    while not exchange.calls.get("entry"):
        time.sleep(0.01)
    began = time.time()
    engine.stop()
    assert time.time() - began < 20
    worker.join(30)
    exchange.faults.clear()
    book = make_book(tmp_path, exchange)
    book.recover_unmanaged()
    assert exchange.without_stop() == []


def test_lost_entries_and_new_signals_together(tmp_path):
    coins = {f"C{i}USDT": 1.0 for i in range(14)}
    exchange = FakeFutures(coins)
    for n in (1, 3, 5, 7):
        exchange.faults[("entry", n)] = lost
        exchange.faults[("query", n)] = no_reply
    engine = make_engine(tmp_path, exchange)
    done = threading.Event()

    def syncing():
        while not done.is_set():
            try:
                engine.book.sync()
            except Exception:
                pass

    thread = threading.Thread(target=syncing)
    thread.start()
    for coin in coins:
        try:
            send(engine, coin)
        except Exception:
            pass
    done.set()
    thread.join()
    settle(engine.book)
    engine.spike.stop()
    assert exchange.max_open <= 8 and exchange.without_stop() == []
