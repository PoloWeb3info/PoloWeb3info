"""Fourth review pass, against e9d3465. Each test states the safe behaviour."""

import json
import time

import httpx
import pytest

from tests.fake_futures import FakeFutures, lost, no_reply, refuse
from tests.test_live_trade_review import COIN, buy, make_book, settle
from tests.test_order_guard_review import flat, hand_open
from tests.test_signal_review import READY, bar, frame, history, make, minute, stream
from trend_bot import ban_guard


@pytest.fixture(autouse=True)
def _no_pause():
    ban_guard.reset()
    yield
    ban_guard.reset()


def half_then_refuse(exchange):
    """The first close fills half, later closes are refused."""
    def close():
        if exchange.calls["close"] == 1:
            return httpx.Response(200, json=exchange._fill(exchange.log[-1][1], 0.5))
        return refuse(-1001, "Internal error")

    exchange.faults[("close", "*")] = close


# The rest of the bot's own trade

def test_rest_of_a_failed_entry_gets_its_stop_back(tmp_path):
    """The stop is refused and the emergency close fills half. Binance then recovers."""
    exchange = FakeFutures({COIN: 1.0})
    exchange.faults[("stop", "*")] = lambda: refuse(-1001, "Internal error")
    half_then_refuse(exchange)
    book = make_book(tmp_path, exchange)
    buy(book)
    assert exchange.without_stop() == [COIN]
    exchange.faults.clear()
    settle(book)
    assert exchange.without_stop() == []


def test_rest_of_a_half_filled_manual_close_gets_its_stop_back(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    half_then_refuse(exchange)
    book.close_symbol(COIN)
    exchange.faults.clear()
    settle(book)
    assert exchange.without_stop() == []


def test_rest_of_a_half_filled_target_close_gets_its_stop_back(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    exchange.algo[COIN] = [row for row in exchange.algo[COIN] if row["orderType"] != "TAKE_PROFIT_MARKET"]
    exchange.prices[COIN] = 1.05
    half_then_refuse(exchange)
    settle(book, 1)
    exchange.faults.clear()
    exchange.prices[COIN] = 1.0
    settle(book)
    assert exchange.without_stop() == []


def test_partial_lookup_with_a_failed_position_read_gets_a_stop(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    exchange.fill_part = 0.5
    exchange.faults[("entry", 1)] = lost
    book = make_book(tmp_path, exchange)
    real = exchange._positions
    exchange.bad = 3

    def reads(q):
        if exchange.calls.get("entry") and exchange.bad:
            exchange.bad -= 1
            return refuse(-1001, "Internal error")
        return real(q)

    exchange._positions = reads
    buy(book)
    settle(book)
    assert COIN in exchange.pos and exchange.without_stop() == []


# Hand trades

def test_hand_trade_during_a_pause_is_left_alone(tmp_path):
    """The bot's stop is hit during a Binance pause, then the user opens the same coin by hand."""
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    ban_guard.note_limit(429, {"Retry-After": "120"}, "slow down")
    flat(exchange, COIN)
    hand_open(exchange, COIN, 5000)
    settle(book)
    assert exchange.pos[COIN][0] == 5000 and exchange.algo.get(COIN, []) == []


def test_page_marks_do_not_turn_a_hand_trade_into_a_bot_trade(tmp_path):
    """The page's mark read runs between the user's trade and the next sync."""
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    flat(exchange, COIN)
    hand_open(exchange, COIN, 5000)
    book.sync_marks()
    settle(book)
    assert exchange.pos[COIN][0] == 5000 and exchange.algo.get(COIN, []) == []


# Arming

def test_first_message_before_the_first_replay_is_not_traded(tmp_path):
    """History is complete on disk. The socket speaks before the scan has replayed this coin."""
    t = minute()
    engine, ex = make(tmp_path, history(t, tail=READY))
    stream(engine, t, 102.5, 3500)
    engine._run_signal()
    stream(engine, t, 102.6, 3600)
    engine.spike.stop()
    assert ex.entries == []


def test_minute_change_does_not_swallow_a_signal(tmp_path):
    """The next candle's first message is in the feed while the closed candle still waits in the check queue."""
    t = minute()
    engine, ex = make(tmp_path, history(t, tail=READY))
    stream(engine, t, 101.0, 100)
    engine._run_signal()
    assert COIN in engine._message_armed
    feed = engine.spike.feed
    before = list(feed.bars[COIN])
    feed.note_closed(COIN, bar(t, 101.0, 100))  # The socket thread is one candle ahead.
    feed.note_forming(COIN, bar(t + 60, 101.0, 1))
    engine._arm_ready(engine.coins)
    feed.bars[COIN] = before
    feed.note_forming(COIN, bar(t, 101.0, 100))
    stream(engine, t, 102.5, 3500)
    engine.spike.stop()
    assert len(ex.entries) == 1


def test_gap_in_history_arms_again_and_trades_the_next_new_signal(tmp_path):
    t = minute()
    rows = history(t, count=4330, tail=READY)
    engine, ex = make(tmp_path, rows[:-3])
    stream(engine, t, 101.0, 100)
    engine._run_signal()
    assert COIN not in engine._message_armed
    engine.spike.feed.bars[COIN] = rows[-90:]
    engine._run_signal()
    stream(engine, t, 101.0, 110)
    engine._run_signal()
    stream(engine, t, 102.5, 3500)
    engine.spike.stop()
    assert len(ex.entries) == 1


# Slots

@pytest.mark.parametrize("status", ["EXPIRED", "CANCELED", "REJECTED", "EXPIRED_IN_MATCH"])
def test_every_final_unfilled_order_gives_its_slot_back(tmp_path, status):
    exchange = FakeFutures({COIN: 1.0, "BBBUSDT": 1.0})
    exchange.orders[9] = {"orderId": 9, "clientOrderId": "tbx", "symbol": COIN, "side": "BUY", "avgPrice": "0", "executedQty": "0", "status": status}
    book = make_book(tmp_path, exchange)
    book.max_open = 1
    book.state["pending_entries"] = {COIN: {"id": "tbx", "side": "LONG", "qty": "29", "at": time.time() - 600}}
    settle(book)
    assert buy(book, "BBBUSDT") is not None, book.last_error
