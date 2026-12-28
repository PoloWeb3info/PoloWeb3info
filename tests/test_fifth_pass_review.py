"""Fifth review pass, against 3985c7f. Each test states the safe behaviour."""

import time

import httpx
import pytest

from tests.fake_futures import FakeFutures, refuse
from tests.test_fourth_pass_review import half_then_refuse
from tests.test_live_trade_review import COIN, buy, make_book, settle
from tests.test_order_guard_review import flat, hand_open
from tests.test_signal_review import READY, bar, history, make, minute, stream
from trend_bot import ban_guard


@pytest.fixture(autouse=True)
def _no_pause():
    ban_guard.reset()
    yield
    ban_guard.reset()


def no_history(exchange):
    exchange.faults[("all_orders", "*")] = lambda: refuse(-1001, "Internal error")


def test_rest_of_a_part_close_survives_a_failed_order_read(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    half_then_refuse(exchange)
    book.close_symbol(COIN)
    exchange.faults.clear()
    no_history(exchange)
    settle(book)
    assert exchange.without_stop() == []


def test_rest_of_an_adopted_trade_survives_a_failed_order_read(tmp_path):
    """The saved list was lost, so the bot took its own trade back from the order history."""
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    book.state["open"] = []
    settle(book, 1)
    assert [p["symbol"] for p in book.state["open"]] == [COIN]
    half_then_refuse(exchange)
    book.close_symbol(COIN)
    exchange.faults.clear()
    no_history(exchange)
    settle(book)
    assert exchange.without_stop() == []


@pytest.mark.parametrize("reduce_only", [True, False])
def test_rest_after_a_part_filled_stop_gets_a_new_stop(tmp_path, reduce_only):
    """The stop triggers and fills half. Its order row says closePosition, with or without reduceOnly."""
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    qty = exchange.pos[COIN][0]
    row = exchange._fill({"symbol": COIN, "side": "SELL", "quantity": str(qty), "reduceOnly": "true"}, 0.5)
    row.update(reduceOnly=reduce_only, closePosition=True)
    exchange.algo[COIN] = []
    settle(book)
    assert exchange.without_stop() == []


def test_two_part_closes_in_a_row_keep_the_stop(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    for _ in range(2):
        exchange._fill({"symbol": COIN, "side": "SELL", "quantity": str(exchange.pos[COIN][0]), "reduceOnly": "true"}, 0.5)
        exchange.algo[COIN] = []
        settle(book, 1)
    assert exchange.without_stop() == [] and book.state["open"]


def test_smaller_hand_trade_is_left_alone_when_the_order_read_fails(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    flat(exchange, COIN)
    hand_open(exchange, COIN, 10)
    no_history(exchange)
    settle(book, 1)
    exchange.faults.clear()
    settle(book)
    assert exchange.pos[COIN][0] == 10 and exchange.algo.get(COIN, []) == []


def test_smaller_hand_trade_is_left_alone(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    flat(exchange, COIN)
    hand_open(exchange, COIN, 10)
    settle(book)
    assert exchange.pos[COIN][0] == 10 and exchange.algo.get(COIN, []) == []


def test_hand_trade_keeps_its_slot_and_the_cap_holds(tmp_path):
    coins = {f"C{i}USDT": 1.0 for i in range(12)}
    exchange = FakeFutures(coins)
    book = make_book(tmp_path, exchange)
    names = list(coins)
    for name in names[:8]:
        assert buy(book, name)
    flat(exchange, names[0])
    hand_open(exchange, names[0], 10)
    settle(book)
    for name in names[8:]:
        buy(book, name)
    assert len(exchange.pos) == 8 and set(exchange.without_stop()) == {names[0]}


def test_coin_below_10x_is_skipped_and_does_not_trade(tmp_path):
    """A coin whose leverage limit is below 10x is skipped. It does not trade at another leverage or size."""
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)

    def capped(symbol, leverage):
        raise RuntimeError(f"Leverage {leverage} is not valid for this symbol")

    book.client.set_leverage = capped
    book.client.symbol_risk = lambda symbol: {"marginType": "isolated", "leverage": "5", "positionAmt": "0"}
    assert buy(book) is None
    assert exchange.entries == []
    assert book.state["open"] == []
    exchange.max_leverage[COIN] = 5
    book.client = exchange.client()
    trade = buy(book)
    assert trade and trade["leverage"] == 5 and trade["margin"] == 6
    assert exchange.entries and exchange.without_stop() == []


def test_buy_that_passed_inside_a_gap_is_not_traded_again(tmp_path):
    """The first BUY passed while the socket was down. The gap is filled later, then the coin passes again."""
    t = minute()
    rows = history(t, count=4330, tail=READY + [(102.5, 3500.0), (101.0, 1000.0), (101.0, 1000.0), (101.0, 1000.0)])
    engine, ex = make(tmp_path, rows[:-4])
    engine.spike.history.replay(COIN, time.time(), engine.spike.settings)
    assert engine.spike.history.walk[COIN]["current"] is None
    engine.spike.on_stream(COIN, rows[-1], True)  # The first close after the reconnect.
    engine.spike.feed.bars[COIN] = rows[-90:]
    engine.spike.history.merge(COIN, rows[-90:])
    stream(engine, t, 101.0, 110)
    engine._run_signal()
    assert COIN in engine._message_armed
    stream(engine, t, 102.6, 9000)
    engine.spike.stop()
    assert ex.entries == []
