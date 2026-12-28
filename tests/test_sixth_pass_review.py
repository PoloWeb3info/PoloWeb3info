"""Sixth review pass, against 5560c69. BUY and SELL. Each test states the safe behaviour."""

import time

import pytest

from tests.fake_futures import FakeFutures, refuse
from tests.test_live_trade_review import COIN, make_book, settle
from tests.test_order_guard_review import flat
from tests.test_sell_side_review import enter, half_close, hand, orders
from tests.test_signal_review import bar, history, make, minute
from trend_bot import ban_guard
from trend_bot.live import LiveBook

SIDES = ["LONG", "SHORT"]


@pytest.fixture(autouse=True)
def _no_pause():
    ban_guard.reset()
    yield
    ban_guard.reset()


def reads_fail(exchange):
    exchange.faults[("all_orders", "*")] = lambda: refuse(-1001, "Internal error")


def shrink(exchange, part=0.5):
    """Part of the trade closes on Binance and its stop is used up."""
    amt = exchange.pos[COIN][0]
    exchange._fill({"symbol": COIN, "side": "SELL" if amt > 0 else "BUY", "quantity": str(abs(amt)), "reduceOnly": "true"}, part)
    exchange.algo[COIN] = []


@pytest.mark.parametrize("side", SIDES)
def test_part_filled_stop_and_one_failed_order_read_gets_a_stop(tmp_path, side):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert enter(book, side)
    shrink(exchange)
    reads_fail(exchange)
    settle(book, 1)
    exchange.faults.clear()
    settle(book)
    assert exchange.without_stop() == [] and [p["side"] for p in book.state["open"]] == [side]


@pytest.mark.parametrize("side", SIDES)
def test_failed_entry_part_close_and_one_failed_order_read_gets_a_stop(tmp_path, side):
    exchange = FakeFutures({COIN: 1.0})
    exchange.faults[("stop", "*")] = lambda: refuse(-1001, "Internal error")
    half_close(exchange)
    book = make_book(tmp_path, exchange)
    enter(book, side)
    exchange.faults.clear()
    reads_fail(exchange)
    settle(book, 1)
    exchange.faults.clear()
    settle(book)
    assert exchange.without_stop() == []


@pytest.mark.parametrize("side", SIDES)
def test_restart_after_a_part_close_with_one_failed_order_read(tmp_path, side):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert enter(book, side)
    shrink(exchange)
    again = LiveBook(tmp_path / "live.json")
    again.client = exchange.client()
    reads_fail(exchange)
    again.recover_unmanaged()
    exchange.faults.clear()
    settle(again)
    assert exchange.without_stop() == []


@pytest.mark.parametrize("side", SIDES)
def test_smaller_hand_trade_with_one_failed_order_read_is_left_alone(tmp_path, side):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert enter(book, side)
    flat(exchange, COIN)
    qty = 10 if side == "LONG" else -10
    hand(exchange, qty)
    reads_fail(exchange)
    settle(book, 1)
    exchange.faults.clear()
    settle(book)
    assert exchange.pos[COIN][0] == qty and orders(exchange) == []


@pytest.mark.parametrize("side", SIDES)
def test_manual_part_close_during_which_the_user_opened_by_hand(tmp_path, side):
    """The bot's trade is gone and a hand trade is there when the page's Close is pressed."""
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert enter(book, side)
    half_close(exchange)
    assert book.close_symbol(COIN) is None
    assert exchange.without_stop() == []
    stop = [o for o in orders(exchange) if o[0] == "STOP_MARKET"]
    assert len(stop) == 1


def test_a_minute_close_does_not_replay_the_full_history(tmp_path):
    """The history is full, so its first candle moves every minute. 100 coins close in the same second."""
    import trend_bot.volume_spike as vs

    t = minute()
    engine, ex = make(tmp_path, history(t - 60, count=4320))
    engine.spike.history.replay(COIN, time.time(), engine.spike.settings)
    full = []
    real = vs.replay_history
    vs.replay_history = lambda *a, **k: full.append(1) or real(*a, **k)
    try:
        engine.spike.on_stream(COIN, bar(t - 60, 100.0, 1000.0), True)
    finally:
        vs.replay_history = real
        engine.spike.stop()
    assert full == []


@pytest.mark.parametrize("offset", [30.0, -30.0])
def test_order_age_uses_binance_time_when_the_server_clock_is_off(offset):
    from trend_bot.volume_spike import VolumeSpike

    spike = VolumeSpike.__new__(VolumeSpike)
    spike.feed = type("Feed", (), {"api": type("Api", (), {"clock_offset": lambda self: offset})(), "lock": __import__("threading").Lock(), "forming_event": {COIN: 1_000.0}})()
    # Binance event at 1000. Server clock is `offset` seconds away, so the local event time is 1000+offset.
    assert spike._event_time(COIN, received=1_000.0 + offset - 1, check_at=1_000.0 + offset) == 1_000.0 + offset
    # A check 8 seconds later is older than the 5-second window, even though the check itself just ran.
    assert (1_000.0 + offset + 8) - spike._event_time(COIN, 0, 1_000.0 + offset + 8) > 5


def test_unknown_clock_offset_uses_the_time_the_message_arrived():
    from trend_bot.volume_spike import VolumeSpike

    spike = VolumeSpike.__new__(VolumeSpike)
    spike.feed = type("Feed", (), {"api": type("Api", (), {"clock_offset": lambda self: None})(), "lock": __import__("threading").Lock(), "forming_event": {COIN: 1_000.0}})()
    assert spike._event_time(COIN, received=2_000.0, check_at=2_008.0) == 2_000.0
    assert 2_008.0 - spike._event_time(COIN, received=2_000.0, check_at=2_008.0) > 5
