"""Third review pass, against 0a4b2c8. Each test states the safe behaviour."""

import json
import threading
import time

import httpx
import pytest

from tests.fake_futures import FakeFutures, lost, no_reply, refuse
from tests.test_live_trade_review import COIN, buy, make_book, make_engine, settle
from tests.test_order_guard_review import hand_open, late_fill
from tests.test_signal_review import READY, Clock, bar, history, make, minute, order_now, stream
from trend_bot import ban_guard
from trend_bot.volume_spike import VolumeSpike


@pytest.fixture(autouse=True)
def _no_pause():
    ban_guard.reset()
    yield
    ban_guard.reset()


# Signals

def test_first_evaluation_after_late_history_is_not_traded(tmp_path):
    """After a start the first message arrives before the history. The rule already passes when it loads."""
    t = minute()
    rows = history(t, tail=READY)
    engine, ex = make(tmp_path, rows[-90:])
    stream(engine, t, 102.5, 3500)
    engine._run_signal()
    engine.spike.history.bars[COIN] = rows
    engine._run_signal()
    stream(engine, t, 102.6, 3600)
    engine.spike.stop()
    assert ex.entries == []


@pytest.mark.parametrize("missed", [2, 3, 5])
def test_signal_from_a_disconnect_over_a_minute_is_not_traded(tmp_path, missed):
    """The rule first passed on candles that closed while disconnected. REST fills them after the first message."""
    t = minute()
    rows = history(t, count=4330, tail=READY + [(102.5, 3500.0)] * (missed - 1))
    engine, ex = make(tmp_path, rows[:-missed])
    feed = engine.spike.feed
    engine.spike.history.replay(COIN, t - missed * 60 + 5, engine.spike.settings)
    feed.connect_seq += 1
    feed.on_connect()
    stream(engine, t, 102.5, 3500)
    engine._run_signal()
    feed.bars[COIN] = rows[-90:]
    engine._run_signal()
    stream(engine, t, 102.6, 3600)
    engine.spike.stop()
    assert ex.entries == []


def test_two_threads_saving_the_last_signal_do_not_lose_a_signal(tmp_path):
    """The scan thread rewrites the file for every coin while the check thread saves a new signal."""
    spike = VolumeSpike(tmp_path, None)
    for i in range(100):
        spike.saved_signals[f"C{i}USDT"] = {"side": "LONG", "start_time": 1000, "price": 1.0, "trigger_time": 1000}
    errors, done = [], threading.Event()

    def scan():
        while not done.is_set():
            for i in range(100):
                try:
                    spike.note_closed_signal(f"C{i}USDT", {"side": "LONG", "start_time": 1000, "price": 1.0})
                except Exception as exc:
                    errors.append(("scan", type(exc).__name__))

    thread = threading.Thread(target=scan)
    thread.start()
    for i in range(300):
        try:
            spike._save_last_signal(f"N{i}USDT", {"side": "LONG", "start_time": 2000 + i, "price": 1.0})
        except Exception as exc:
            errors.append(("check", type(exc).__name__))
        time.sleep(0.001)
    done.set()
    thread.join()
    spike.stop()
    assert errors == []


@pytest.mark.parametrize("text", ['{broken', '[]', '{"AAAUSDT": {"side": "SHORT", "start_time": "x"}}', '{"AAAUSDT": {"side": "SHORT", "start_time": null}}'])
def test_damaged_last_signal_file_does_not_stop_signals(tmp_path, text):
    (tmp_path / "volume_spike_last_signals.json").write_text(text)
    t = minute()
    engine, ex = make(tmp_path, history(t, tail=READY))
    stream(engine, t, 101.0, 100)
    engine._run_signal()
    stream(engine, t, 102.5, 3500)
    engine.spike.stop()
    assert len(ex.entries) == 1


def test_last_signal_from_another_day_does_not_block(tmp_path):
    t = minute()
    (tmp_path / "volume_spike_last_signals.json").write_text(json.dumps({COIN: {"side": "LONG", "start_time": t - 25 * 3600, "price": 1, "trigger_time": t - 25 * 3600}}))
    engine, ex = make(tmp_path, history(t, tail=READY))
    stream(engine, t, 101.0, 100)
    engine._run_signal()
    began = time.time()
    stream(engine, t, 102.5, 3500)
    engine.spike.stop()
    assert len(ex.entries) == 1 and time.time() - began < 1


def test_first_start_over_old_files_keeps_the_24h_rule(tmp_path):
    """a2f45e2 saved an intrabar BUY on the signal board 5h ago. The new last-signal file does not exist yet."""
    t = minute()
    (tmp_path / "signal_board.json").write_text(json.dumps({"signals": {COIN: [
        {"side": "LONG", "start_time": t - 5 * 3600, "trigger_time": t - 5 * 3600 + 20, "price": 100.0, "volume_multiple": 2.1, "day_change": 0.03, "move": 0.02}]}}))
    engine, ex = make(tmp_path, history(t, tail=READY))
    stream(engine, t, 101.0, 100)
    engine._run_signal()
    stream(engine, t, 102.5, 3500)
    engine.spike.stop()
    assert ex.entries == []


# Orders

def test_missing_exchange_filters_never_size_an_entry(tmp_path, monkeypatch):
    exchange = FakeFutures({"LOWUSDT": 0.0495}, tick="0.00001")
    engine = make_engine(tmp_path, exchange)
    engine.book.client._filters = {}
    engine.book.client._filters_at = 0.0
    monkeypatch.setattr("trend_bot.live.httpx.get", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectTimeout("x")))
    now = time.time()
    engine.spike.feed.last_beat_at = now
    engine.spike.feed.note_forming("LOWUSDT", {"time": int(now) // 60 * 60, "close": 0.0495, "quote_volume": 1}, now)
    engine._maybe_order("LOWUSDT", {"side": "LONG", "start_time": int(now), "price": 0.0495, "trigger_time": now}, engine.coins[0], now)
    engine.spike.stop()
    for symbol, (amt, entry) in exchange.pos.items():
        stop = next(float(o["triggerPrice"]) for o in exchange.algo[symbol] if o["orderType"] == "STOP_MARKET")
        assert (entry - stop) * amt < 0.25


def test_passed_target_closes_without_a_storm_of_requests(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    exchange.algo[COIN] = [row for row in exchange.algo[COIN] if row["orderType"] != "TAKE_PROFIT_MARKET"]
    exchange.prices[COIN] = 1.05
    before = sum(exchange.calls.values())
    book.sync()
    assert COIN not in exchange.pos
    assert sum(exchange.calls.values()) - before < 25


def test_failed_position_read_never_adds_to_a_hand_trade(tmp_path):
    """The sync read works, then the entry's own position read times out."""
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    hand_open(exchange, COIN, 5000)
    exchange.faults[("positions", 2)] = no_reply
    buy(book)
    assert exchange.entries == [] and exchange.pos[COIN][0] == 5000


def test_failed_position_read_keeps_the_eight_limit(tmp_path):
    coins = {f"C{i}USDT": 1.0 for i in range(9)}
    exchange = FakeFutures(coins)
    book = make_book(tmp_path, exchange)
    for coin in list(coins)[:8]:
        hand_open(exchange, coin, 10)
    exchange.faults[("positions", 2)] = no_reply
    buy(book, "C8USDT")
    assert exchange.max_open <= 8


def test_zero_fill_gives_its_slot_back(tmp_path):
    """A market order that expires with nothing filled."""
    exchange = FakeFutures({COIN: 1.0, "BBBUSDT": 1.0})

    def nothing():
        q = exchange.log[-1][1]
        row = {"orderId": 77, "clientOrderId": q["newClientOrderId"], "symbol": COIN, "side": "BUY", "avgPrice": "0", "executedQty": "0", "cumQuote": "0", "status": "EXPIRED"}
        exchange.orders[77] = row
        return httpx.Response(200, json=row)

    exchange.faults[("entry", 1)] = nothing
    book = make_book(tmp_path, exchange)
    book.max_open = 1
    assert buy(book) is None
    settle(book, 5)
    assert buy(book, "BBBUSDT") is not None, book.last_error


def test_lost_entry_already_closed_gives_its_slot_back(tmp_path):
    """The entry filled, its reply was lost, and the position was closed before the bot saw it."""
    exchange = FakeFutures({COIN: 1.0, "BBBUSDT": 1.0})
    exchange.faults[("entry", 1)] = lost
    exchange.faults[("query", "*")] = no_reply
    book = make_book(tmp_path, exchange)
    book.max_open = 1
    real = exchange._positions
    exchange._positions = lambda q: [] if exchange.calls.get("entry") else real(q)
    assert buy(book) is None
    exchange._positions = real
    exchange.pos.clear()
    exchange.algo.clear()
    exchange.faults.clear()
    settle(book, 5)
    assert buy(book, "BBBUSDT") is not None, book.last_error


def test_late_fill_after_a_sync_stays_inside_the_eight(tmp_path):
    """The scan syncs once between the lost entry and the next signal. The fill lands after that."""
    coins = {f"C{i}USDT": 1.0 for i in range(9)}
    exchange = FakeFutures(coins)
    fill = late_fill(exchange)
    book = make_book(tmp_path, exchange)
    for coin in coins:
        buy(book, coin)
        book.sync()
    fill()
    settle(book)
    assert exchange.max_open <= 8


# First start over saved files

def old_book(tmp_path, symbol, side="LONG", qty=29.0):
    (tmp_path / "live.json").write_text(json.dumps({"open": [{
        "id": f"{symbol}-1", "symbol": symbol, "side": side, "entry": 1.0, "stop": 0.9931, "take": 1.0206, "qty": qty,
        "margin": 3.0, "leverage": 10, "risk_usdt": 0.2, "opened_at": 1, "mark": 1.0, "live": True}], "closed": [], "day_key": "2026-12-27"}))


@pytest.mark.parametrize("stop", [None, 0.9])
def test_first_start_flat_book_leaves_a_hand_trade(tmp_path, stop):
    exchange = FakeFutures({COIN: 1.0})
    hand_open(exchange, COIN, 5000, stop=stop)
    before = json.dumps(exchange.algo)
    (tmp_path / "live.json").write_text(json.dumps({"open": [], "closed": [], "day_key": "2026-12-27", "day_start_equity": 50}))
    book = make_book(tmp_path, exchange)
    book.recover_unmanaged()
    settle(book)
    assert exchange.pos[COIN][0] == 5000 and json.dumps(exchange.algo) == before


def test_first_start_keeps_a_trade_opened_by_the_old_version(tmp_path):
    """a2f45e2 sent no bot order ID. The trade is in the saved book."""
    exchange = FakeFutures({COIN: 1.0})
    hand_open(exchange, COIN, 29, stop=0.9931)
    old_book(tmp_path, COIN)
    book = make_book(tmp_path, exchange)
    book.recover_unmanaged()
    settle(book)
    assert COIN in exchange.pos and exchange.without_stop() == []
    assert len(book.snapshot()["open"]) == 1


@pytest.mark.parametrize("qty", [5000, -5000])
def test_hand_trade_on_a_coin_still_in_the_saved_book(tmp_path, qty):
    """The bot's trade closed while the bot was off. The user then opened the same coin by hand."""
    exchange = FakeFutures({COIN: 1.0})
    old_book(tmp_path, COIN)
    exchange._fill({"symbol": COIN, "side": "BUY" if qty > 0 else "SELL", "quantity": str(abs(qty)), "newClientOrderId": "ios_x"})
    book = make_book(tmp_path, exchange)
    book.recover_unmanaged()
    settle(book)
    assert exchange.pos.get(COIN, (0, 0))[0] == qty and not exchange.algo.get(COIN)
