"""SELL trades on 3985c7f, with BUY beside them where the two must mirror. Each test states the safe behaviour."""

import json
import threading
import time

import httpx
import pytest

from tests.fake_futures import FakeFutures, lost, refuse
from tests.test_live_trade_review import COIN, make_book, make_engine, send, settle
from tests.test_order_guard_review import flat
from trend_bot import ban_guard
from trend_bot.live import LiveBook

SIDES = ["SHORT", "LONG"]


@pytest.fixture(autouse=True)
def _no_pause():
    ban_guard.reset()
    yield
    ban_guard.reset()


def enter(book, side="SHORT", coin=COIN, price=1.0):
    return book.open_signal(coin, side, price, 0, 0, 50_000_000)


def hand(exchange, qty, coin=COIN):
    """The user trades in the Binance app. A negative qty is a SELL."""
    exchange._fill({"symbol": coin, "side": "BUY" if qty > 0 else "SELL", "quantity": str(abs(qty)), "newClientOrderId": "ios_1"})
    exchange.entries.pop()


def orders(exchange, coin=COIN):
    return sorted((o["orderType"], o["side"], float(o["triggerPrice"])) for o in exchange.algo.get(coin, []))


def half_close(exchange):
    def close():
        if exchange.calls["close"] == 1:
            return httpx.Response(200, json=exchange._fill(exchange.log[-1][1], 0.5))
        return refuse(-1001, "Internal error")

    exchange.faults[("close", "*")] = close


def both_on(engine):
    engine.sides_path.write_text(json.dumps({"buy": True, "sell": True}))


# Stop and target

@pytest.mark.parametrize("slip", [0.0, 0.001, -0.001])
@pytest.mark.parametrize("price,step,tick", [(1.0, "1", "0.0001"), (64000.0, "0.0001", "0.1"), (0.0495, "1", "0.00001"), (2.345, "0.1", "0.001"), (0.00001234, "1000", "0.00000001"), (187.3, "0.01", "0.01")])
def test_sell_stop_is_above_and_target_below_at_the_right_dollars(tmp_path, price, step, tick, slip):
    exchange = FakeFutures({COIN: price}, step=step, tick=tick)
    exchange.slip = slip
    book = make_book(tmp_path, exchange)
    assert enter(book, price=price), book.last_error
    amt, fill = exchange.pos[COIN]
    assert amt < 0 and abs(amt) * price <= 30
    rows = {o["orderType"]: o for o in exchange.algo[COIN]}
    assert len(exchange.algo[COIN]) == 2 and {o["side"] for o in rows.values()} == {"BUY"}
    stop, take = float(rows["STOP_MARKET"]["triggerPrice"]), float(rows["TAKE_PROFIT_MARKET"]["triggerPrice"])
    one = float(tick) * abs(amt) + 1e-6
    assert take < fill < stop
    assert 0.20 - one <= (stop - fill) * abs(amt) <= 0.20 + 1e-6
    assert 0.60 - 1e-6 <= (fill - take) * abs(amt) <= 0.60 + one
    for row in rows.values():
        ticks = float(row["triggerPrice"]) / float(tick)
        assert abs(ticks - round(ticks)) < 1e-4


def test_sell_exit_orders_ask_binance_for_the_right_trigger(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert enter(book)
    sent = {q["type"]: q for name, q in exchange.log if name in {"stop", "target"}}
    assert all(q["side"] == "BUY" and q["closePosition"] == "true" for q in sent.values())
    assert sent["STOP_MARKET"]["workingType"] == "MARK_PRICE" and sent["TAKE_PROFIT_MARKET"]["workingType"] == "CONTRACT_PRICE"


def test_sell_profit_and_loss_have_the_right_sign(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert enter(book)
    exchange.prices[COIN] = 0.99
    assert book.close_symbol(COIN)["pnl"] > 0


# Entry failures

@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("part", [0.1, 0.5, 0.9])
def test_partial_fill_gets_exits_for_the_filled_size(tmp_path, side, part):
    exchange = FakeFutures({COIN: 1.0}, step="0.1")
    exchange.fill_part = part
    book = make_book(tmp_path, exchange)
    enter(book, side)
    settle(book)
    assert exchange.without_stop() == []
    if COIN in exchange.pos:
        amt, fill = exchange.pos[COIN]
        stop = next(p for kind, _s, p in orders(exchange) if kind == "STOP_MARKET")
        assert abs(abs(stop - fill) * abs(amt) - 0.20) < 0.01


@pytest.mark.parametrize("side", SIDES)
def test_lost_reply_gets_a_stop_and_one_order(tmp_path, side):
    exchange = FakeFutures({COIN: 1.0})
    exchange.faults[("entry", 1)] = lost
    book = make_book(tmp_path, exchange)
    enter(book, side)
    settle(book)
    assert len(exchange.entries) == 1 and exchange.without_stop() == []


@pytest.mark.parametrize("side", SIDES)
def test_lost_reply_and_failed_lookups_get_a_stop(tmp_path, side):
    exchange = FakeFutures({COIN: 1.0})
    exchange.faults[("entry", 1)] = lost
    exchange.faults[("query", "*")] = lambda: refuse(-1001, "Internal error")
    book = make_book(tmp_path, exchange)
    enter(book, side)
    exchange.faults.clear()
    settle(book)
    assert exchange.without_stop() == [] and [p["side"] for p in book.state["open"]] == [side]


@pytest.mark.parametrize("side", SIDES)
def test_rejected_stop_closes_the_trade(tmp_path, side):
    exchange = FakeFutures({COIN: 1.0})
    exchange.faults[("stop", "*")] = lambda: refuse(-1001, "Internal error")
    book = make_book(tmp_path, exchange)
    enter(book, side)
    assert exchange.pos == {} and book.state["open"] == []


def test_price_already_above_the_sell_stop_closes_the_trade(tmp_path):
    exchange = FakeFutures({COIN: 1.0})

    def jump():
        exchange.prices[COIN] = 1.02

    exchange.faults[("stop", 1)] = jump
    book = make_book(tmp_path, exchange)
    enter(book)
    assert exchange.pos == {} and orders(exchange) == []


def test_price_already_below_the_sell_target_closes_the_trade(tmp_path):
    exchange = FakeFutures({COIN: 1.0})

    def drop():
        exchange.prices[COIN] = 0.95

    exchange.faults[("target", 1)] = drop
    book = make_book(tmp_path, exchange)
    enter(book)
    settle(book)
    assert exchange.pos == {} and len(exchange.log) < 80


# Part-close and restart

@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("case", ["entry", "manual"])
def test_rest_of_a_part_close_gets_its_stop_back(tmp_path, side, case):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    if case == "entry":
        exchange.faults[("stop", "*")] = lambda: refuse(-1001, "Internal error")
        half_close(exchange)
        enter(book, side)
    else:
        assert enter(book, side)
        half_close(exchange)
        book.close_symbol(COIN)
    exchange.faults.clear()
    settle(book)
    assert exchange.pos and exchange.without_stop() == []


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("lose", ["nothing", "exits", "saved list"])
def test_restart_keeps_the_trade_and_its_exits(tmp_path, side, lose):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert enter(book, side)
    before = orders(exchange)
    if lose == "exits":
        exchange.algo.clear()
    if lose == "saved list":
        (tmp_path / "live.json").unlink()
    again = LiveBook(tmp_path / "live.json")
    again.client = exchange.client()
    again.recover_unmanaged()
    settle(again, 2)
    assert [p["side"] for p in again.state["open"]] == [side]
    assert orders(exchange) == before and len(exchange.entries) == 1


# Hand trades

@pytest.mark.parametrize("qty", [5000, -5000, 10, -10])
def test_hand_trade_after_a_bot_sell_is_left_alone(tmp_path, qty):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert enter(book)
    flat(exchange, COIN)
    hand(exchange, qty)
    settle(book)
    assert exchange.pos[COIN][0] == qty and orders(exchange) == []


@pytest.mark.parametrize("qty", [500, -500])
@pytest.mark.parametrize("side", SIDES)
def test_signal_on_a_coin_with_a_hand_trade_sends_nothing(tmp_path, qty, side):
    exchange = FakeFutures({COIN: 1.0})
    engine = make_engine(tmp_path, exchange)
    both_on(engine)
    hand(exchange, qty)
    send(engine, COIN, side)
    settle(engine.book)
    engine.spike.stop()
    assert exchange.entries == [] and exchange.pos[COIN][0] == qty and orders(exchange) == []


@pytest.mark.parametrize("side,qty", [("SHORT", -500), ("SHORT", 10), ("LONG", 500), ("LONG", -10)])
def test_hand_order_on_top_of_a_bot_trade_keeps_the_stop(tmp_path, side, qty):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert enter(book, side)
    before, closes = orders(exchange), exchange.calls.get("close", 0)
    hand(exchange, qty)
    settle(book)
    assert orders(exchange) == before and exchange.calls.get("close", 0) == closes


# The cap

def test_cap_of_eight_with_buy_and_sell_together(tmp_path):
    coins = {f"C{i}USDT": 1.0 for i in range(24)}
    exchange = FakeFutures(coins)
    exchange.latency = 0.002
    book = make_book(tmp_path, exchange)
    done = threading.Event()

    def work(names, side):
        for name in names:
            for _ in range(200):
                if enter(book, side, name) or "already being sent" not in str(book.last_error):
                    break
                time.sleep(0.002)

    def scan():
        while not done.is_set():
            settle(book, 1)

    names = list(coins)
    scanner = threading.Thread(target=scan)
    assert enter(book, "SHORT", names.pop(0)) and enter(book, "LONG", names.pop(0))
    threads = [threading.Thread(target=work, args=(names[i::4], SIDES[i % 2])) for i in range(4)]
    scanner.start()
    [t.start() for t in threads]
    [t.join() for t in threads]
    done.set()
    scanner.join()
    settle(book, 2)
    assert exchange.max_open == 8 and exchange.without_stop() == []
    assert {amt > 0 for amt, _ in exchange.pos.values()} == {True, False}


# An opposite signal on an open trade

def opened(tmp_path, side, coins=(COIN,)):
    exchange = FakeFutures({c: 1.0 for c in coins})
    engine = make_engine(tmp_path, exchange)
    both_on(engine)
    for coin in coins:
        send(engine, coin, side)
    assert len(exchange.pos) == len(coins)
    return engine, exchange


def other(side):
    return "LONG" if side == "SHORT" else "SHORT"


@pytest.mark.parametrize("side", SIDES)
def test_opposite_signal_never_doubles_or_leaves_an_order(tmp_path, side):
    engine, exchange = opened(tmp_path, side)
    size = abs(exchange.pos[COIN][0])
    send(engine, COIN, other(side))
    settle(engine.book)
    engine.spike.stop()
    want = "BUY" if other(side) == "SHORT" else "SELL"
    assert abs(exchange.pos[COIN][0]) <= size
    assert [o[1] for o in orders(exchange)] == [want, want] and exchange.without_stop() == []


@pytest.mark.parametrize("side", SIDES)
def test_opposite_signal_closes_and_opens_the_other_side(tmp_path, side):
    """Records what the build does: the old trade is closed at market and a new one opens."""
    engine, exchange = opened(tmp_path, side)
    send(engine, COIN, other(side))
    engine.spike.stop()
    assert [p["side"] for p in engine.book.state["open"]] == [other(side)]
    assert [p["why"] for p in engine.book.state["closed"]] == ["OPPOSITE"]


@pytest.mark.parametrize("side", SIDES)
def test_opposite_signal_with_eight_open_stays_at_eight(tmp_path, side):
    engine, exchange = opened(tmp_path, side, [f"C{i}USDT" for i in range(8)])
    send(engine, "C3USDT", other(side))
    settle(engine.book)
    engine.spike.stop()
    assert len(exchange.pos) == 8 and exchange.max_open == 8 and exchange.without_stop() == []


@pytest.mark.parametrize("side", SIDES)
def test_opposite_signal_with_a_part_close_does_not_open(tmp_path, side):
    engine, exchange = opened(tmp_path, side)
    half_close(exchange)
    try:
        send(engine, COIN, other(side))
    except Exception:
        pass
    exchange.faults.clear()
    settle(engine.book)
    engine.spike.stop()
    assert len(exchange.entries) == 1 and exchange.without_stop() == []


@pytest.mark.parametrize("side", SIDES)
def test_opposite_signal_with_a_refused_close_puts_the_stop_back(tmp_path, side):
    engine, exchange = opened(tmp_path, side)
    before = orders(exchange)
    exchange.faults[("close", "*")] = lambda: refuse(-1001, "Internal error")
    try:
        send(engine, COIN, other(side))
    except Exception:
        pass
    exchange.faults.clear()
    settle(engine.book, 1)
    engine.spike.stop()
    assert len(exchange.entries) == 1 and orders(exchange) == before


@pytest.mark.parametrize("side", SIDES)
def test_opposite_signal_with_a_lost_close_reply(tmp_path, side):
    engine, exchange = opened(tmp_path, side)
    exchange.faults[("close", 1)] = lost
    try:
        send(engine, COIN, other(side))
    except Exception:
        pass
    settle(engine.book)
    engine.spike.stop()
    assert exchange.without_stop() == [] and len(exchange.pos) == len(engine.book.state["open"])


@pytest.mark.parametrize("side", SIDES)
def test_opposite_signal_just_after_the_stop_was_hit(tmp_path, side):
    engine, exchange = opened(tmp_path, side)
    flat(exchange, COIN)
    send(engine, COIN, other(side))
    settle(engine.book)
    engine.spike.stop()
    assert len(exchange.pos) == 1 and exchange.without_stop() == []


@pytest.mark.parametrize("side", SIDES)
def test_opposite_signal_with_that_side_off_leaves_the_trade(tmp_path, side):
    engine, exchange = opened(tmp_path, side)
    before = orders(exchange)
    engine.sides_path.write_text(json.dumps({"buy": side == "LONG", "sell": side == "SHORT"}))
    send(engine, COIN, other(side))
    engine.spike.stop()
    assert orders(exchange) == before and exchange.calls.get("close", 0) == 0


@pytest.mark.parametrize("side", SIDES)
def test_opposite_signal_while_the_first_order_may_still_fill(tmp_path, side):
    """The first order is not found yet. The opposite signal comes, then the first order fills late."""
    exchange = FakeFutures({COIN: 1.0})
    engine = make_engine(tmp_path, exchange)
    both_on(engine)
    late = {}

    def gone():
        late.update(exchange.log[-1][1])
        raise httpx.ReadTimeout("timed out")

    exchange.faults[("entry", 1)] = gone
    send(engine, COIN, side)
    send(engine, COIN, other(side))
    exchange._fill(late)
    settle(engine.book)
    engine.spike.stop()
    assert exchange.without_stop() == [] and abs(exchange.pos.get(COIN, (0, 0))[0]) <= 30


# 10x

@pytest.mark.parametrize("how", ["refused", "stays lower"])
@pytest.mark.parametrize("prepared", [False, True])
def test_coin_without_10x_is_not_sold(tmp_path, how, prepared):
    exchange = FakeFutures({COIN: 1.0, "BBBUSDT": 1.0})
    real = exchange._positions
    exchange._positions = lambda q: [{**row, "leverage": "5"} if row["symbol"] == COIN else row for row in real(q)]
    if how == "refused":
        fine = exchange._ok
        exchange._ok = lambda q: refuse(-4028, "Leverage 10 is not valid") if q["symbol"] == COIN and "leverage" in q else fine(q)
    book = make_book(tmp_path, exchange)
    book.max_open = 1
    if prepared:
        book.prepared = {COIN}
    assert enter(book) is None and exchange.entries == []
    assert enter(book, coin="BBBUSDT"), book.last_error


# Turning SELL on, and old signals

def test_sell_that_passed_while_sell_was_off_is_not_traded_after_turning_it_on(tmp_path):
    from tests.test_signal_review import READY, bar, history, make, minute, stream
    t = minute()
    down = [(100.0, 1750.0)] * 12 + [(99.0, 3500.0)] * 2
    engine, ex = make(tmp_path, history(t, tail=down))
    ex.prices[COIN] = 97.5
    engine.coins[0]["price"] = 97.5
    engine.api.book_ticker = lambda s: (97.49, 97.51)
    stream(engine, t, 99.0, 100)
    engine._run_signal()
    stream(engine, t, 97.5, 3500)
    assert ex.entries == [] and engine.spike.live_events[COIN][-1]["side"] == "SHORT"
    engine.save_trade_settings({"live": True, "buy": True, "sell": True, "stop_usd": 0.2, "take_usd": 0.6})
    stream(engine, t, 97.4, 3600)
    engine.spike.stop()
    assert ex.entries == []


def test_new_sell_signal_from_the_stream_is_sold_once(tmp_path):
    from tests.test_signal_review import history, make, minute, stream
    t = minute()
    down = [(100.0, 1750.0)] * 12 + [(99.0, 3500.0)] * 2
    engine, ex = make(tmp_path, history(t, tail=down))
    both_on(engine)
    ex.prices[COIN] = 97.5
    engine.coins[0]["price"] = 97.5
    engine.api.book_ticker = lambda s: (97.49, 97.51)
    stream(engine, t, 99.0, 100)
    engine._run_signal()
    stream(engine, t, 97.5, 3500)
    stream(engine, t, 97.4, 3600)
    engine.spike.stop()
    assert [(c, side) for c, side, _ in ex.entries] == [(COIN, "SELL")] and ex.without_stop() == []
