"""Which signals may trade: reconnects, restarts, backfill, and settings changes. Each test states the safe behaviour."""

import json
import time

import pytest

from tests.fake_futures import FakeFutures
from trend_bot.engine import Engine
from trend_bot.volume_spike import BAR_SEC, VolumeSpike

COIN = "AAAUSDT"


def minute():
    now = time.time()
    if 60 - now % 60 < 8:
        time.sleep(60 - now % 60 + 0.5)
    return int(time.time()) // 60 * 60


def bar(t, close, quote):
    return {"time": t, "open": close, "high": close, "low": close, "close": close, "volume": 1.0, "quote_volume": float(quote)}


def history(now_minute, count=4320, price=100.0, tail=()):
    """Closed bars ending one minute before now_minute; `tail` replaces the last bars with (close, quote)."""
    rows = [bar(now_minute - (count - i) * BAR_SEC, price, 1000.0) for i in range(count)]
    for i, (close, quote) in enumerate(tail):
        row = rows[len(rows) - len(tail) + i]
        rows[len(rows) - len(tail) + i] = bar(row["time"], close, quote)
    return rows


READY = [(100.0, 1750.0)] * 12 + [(101.0, 3500.0)] * 2  # one more 3x candle above +2% passes the rule


def frame(t, close, quote, closed=False):
    return json.dumps({"data": {"s": COIN, "E": int(time.time() * 1000), "k": {
        "s": COIN, "t": t * 1000, "o": "100", "h": str(close), "l": "100", "c": str(close), "v": "1", "q": str(quote), "x": closed}}})


def make(tmp_path, rows, coin=COIN):
    ex = FakeFutures({coin: 102.5}, step="0.001", tick="0.01")
    engine = Engine(tmp_path)
    engine.book.client = ex.client()
    engine.book.wallet = engine.book.available = 100
    engine.coins = [{"symbol": coin, "price": 102.5, "quote_volume": 50_000_000}]
    engine.api.book_ticker = lambda s: (102.49, 102.51)
    engine.switch_path.write_text('{"enabled": true}')
    engine.spike.feed.watch = lambda symbols: None
    engine.spike.feed.seed_some = lambda now: 0
    engine.spike.feed.refresh_stale = lambda s, n: None
    engine.spike.history.seed_missing = lambda *a: 0
    engine.spike.feed.connected = True
    engine.spike.feed.last_beat_at = time.time()
    engine.spike.history.bars[coin] = rows
    engine.spike.feed.bars[coin] = rows[-90:]
    engine.spike.feed.seeded.add(coin)
    return engine, ex


def stream(engine, *args, **kwargs):
    """One socket message, then wait for the check thread and drain the order queue like the order thread."""
    engine.spike.feed._note_stream(frame(*args, **kwargs))
    engine.spike.feed.last_beat_at = time.time()
    time.sleep(0.3)
    while not engine.order_queue.empty():
        symbol, event, row = engine.order_queue.get()
        engine._maybe_order(symbol, event, row, time.time())


def test_normal_new_signal_trades_once(tmp_path):
    t = minute()
    engine, ex = make(tmp_path, history(t, tail=READY))
    stream(engine, t, 101.0, 100)
    engine._run_signal()
    stream(engine, t, 102.5, 3500)
    stream(engine, t, 102.6, 3600)
    assert len(ex.entries) == 1 and ex.without_stop() == []
    engine.spike.stop()


def test_signal_that_passed_during_a_disconnect_is_not_traded(tmp_path):
    """The loop saw the disconnect, but the first message after the reconnect beats the next loop pass."""
    t = minute()
    engine, ex = make(tmp_path, history(t, tail=READY))
    stream(engine, t, 101.0, 100)
    engine._run_signal()
    engine.spike.feed.connected = False
    engine._note_stream_health()
    assert engine.stream_was_down
    engine.spike.feed.connected = True
    stream(engine, t, 102.5, 3500)
    assert ex.entries == []
    engine.spike.stop()


def test_short_disconnect_between_two_loop_passes_is_noticed(tmp_path):
    t = minute()
    engine, ex = make(tmp_path, history(t, tail=READY))
    stream(engine, t, 101.0, 100)
    engine._note_stream_health()
    engine._run_signal()
    engine.spike.feed.connected = False
    engine.spike.feed.reconnects += 1
    engine.spike.feed.connected = True
    engine._note_stream_health()
    stream(engine, t, 102.5, 3500)
    assert ex.entries == []
    engine.spike.stop()


def test_rearm_waits_for_a_fresh_message(tmp_path):
    """Rearming marks nothing when the coin has not sent a message since the reconnect."""
    t = minute()
    engine, ex = make(tmp_path, history(t, tail=READY))
    stream(engine, t, 101.0, 100)
    engine._run_signal()
    engine.spike.feed.connected = False
    engine._note_stream_health()
    engine.spike.feed.connected = True
    engine._note_stream_health()
    engine._run_signal()
    assert COIN in engine.trade_armed_coins
    stream(engine, t, 102.5, 3500)
    assert ex.entries == []
    engine.spike.stop()


def test_signal_from_before_the_start_is_not_traded(tmp_path):
    """Candles come from disk, so the coin arms on the first pass, before the socket sends anything."""
    t = minute()
    engine, ex = make(tmp_path, history(t, tail=READY))
    engine._run_signal()
    assert COIN in engine.trade_armed_coins
    stream(engine, t, 102.5, 3500)
    assert ex.entries == []
    engine.spike.stop()


class Clock:
    def __init__(self, monkeypatch, start):
        self.real, self.offset = time.time, 0.0
        self.set(start)
        monkeypatch.setattr(time, "time", lambda: self.real() + self.offset)

    def set(self, stamp):
        self.offset = stamp - self.real()


@pytest.mark.parametrize("restart", [False, True])
def test_same_side_is_not_traded_twice_in_24h(tmp_path, monkeypatch, restart):
    """A BUY passes inside a candle that closes back under +2%. Ten minutes later the BUY rule passes again."""
    t = 1_800_000_000
    burst, calm = (101.0, 3500.0), (101.0, 1750.0)
    tail = [(100.0, 1750.0)] * 14 + [burst] * 2 + [burst] + [calm] * 7 + [burst] * 2
    rows = history(t, count=4400, tail=tail)
    first = t - 600
    clock = Clock(monkeypatch, first + 20)
    engine, ex = make(tmp_path, [r for r in rows if r["time"] < first])
    stream(engine, first, 101.0, 100)
    engine._run_signal()
    stream(engine, first, 102.5, 3500)
    assert len(ex.entries) == 1
    ex.pos.clear()  # the stop is hit
    ex.algo.clear()
    engine.book.sync()
    assert ex.pos == {}
    if restart:
        engine.spike.stop()
        clock.set(t - 120)
        engine, ex2 = make(tmp_path, rows)
        ex2.entries = ex.entries
        ex = ex2
    else:
        engine.spike.history.bars[COIN] = rows
        engine.spike.feed.bars[COIN] = rows[-90:]
    clock.set(t + 5)
    ex.prices[COIN] = 102.5
    stream(engine, t, 101.0, 100)
    engine._run_signal()
    replay = engine.spike.history.replay(COIN, time.time(), engine.spike.settings)
    stream(engine, t, 102.5, 3500)
    assert len(ex.entries) == 1
    engine.spike.stop()


def test_history_gap_after_a_restart_is_filled(tmp_path):
    """Files hold bars from the last pull. After 6h of running and a restart, only the last 90 bars are joined."""
    t = minute()
    full = history(t, count=4320 + 360, tail=READY)
    old = full[:4320]
    calls = []

    class Api:
        used_weight_1m = 0

        def klines(self, *a, **k):
            calls.append(a)
            return []

    def spike_with(rows, name):
        (tmp_path / name).mkdir()
        spike = VolumeSpike(tmp_path / name, Api())
        spike.history.bars[COIN] = rows
        spike.feed.bars[COIN] = full[-90:]
        spike.feed.seeded.add(COIN)
        spike.feed.watch = lambda symbols: None
        row = [{"symbol": COIN, "price": 102.5, "quote_volume": 5e7}]
        spike.step(row, set(), 8, None)
        spike.step(row, set(), 8, None)
        spike.feed.note_forming(COIN, bar(t, 102.5, 3500), time.time())
        event = spike.consider_running(COIN)
        spike.stop()
        return event, spike.history.covered(COIN, time.time())

    good, _ = spike_with(full[-4320:], "good")
    bad, covered = spike_with(old, "bad")
    assert good and good["side"] == "LONG"
    assert calls or bad


def test_backfilled_signal_blocks_the_same_side_later(tmp_path):
    """SELL was live 5h ago. BUY first passed on closed candles during a disconnect. The next BUY pass trades."""
    t = minute()
    tail = [(100.0, 1750.0)] * 11 + [(101.0, 3500.0)] * 2 + [(102.5, 3500.0)]
    engine, ex = make(tmp_path, history(t, tail=tail))
    engine.spike.live_events[COIN] = [{"side": "SHORT", "start_time": t - 5 * 3600, "price": 100.0}]
    replay = engine.spike.history.replay(COIN, time.time(), engine.spike.settings)
    assert replay["current"]["side"] == "LONG"
    stream(engine, t, 102.5, 100)
    engine._run_signal()
    stream(engine, t, 102.6, 3600)
    assert ex.entries == []
    engine.spike.stop()


def order_now(engine, side="LONG", start=1):
    now = time.time()
    engine.spike.feed.note_forming(COIN, bar(int(now) // 60 * 60, 102.5, 1), now)
    engine.spike.started_at = now - 30
    engine._maybe_order(COIN, {"side": side, "start_time": start, "price": 102.5, "trigger_time": now}, engine.coins[0], now)


def test_live_switched_off_before_the_order_is_sent_stops_it(tmp_path):
    engine, ex = make(tmp_path, history(minute()))
    ex.faults[("account", 1)] = lambda: engine.switch_path.write_text('{"enabled": false}') and None
    order_now(engine)
    engine.spike.stop()
    assert ex.entries == []


def test_unreadable_sides_file_does_not_turn_buy_on(tmp_path):
    engine, ex = make(tmp_path, history(minute()))
    engine.sides_path.write_text('{"buy": false, "se')
    order_now(engine)
    engine.spike.stop()
    assert ex.entries == []


def test_queued_sell_is_not_traded_while_sell_is_being_switched_on(tmp_path):
    engine, ex = make(tmp_path, history(minute()))
    engine.sides_path.write_text('{"buy": true, "sell": false}')
    engine.spike.live_events[COIN] = [{"side": "SHORT", "start_time": 1, "price": 102.5, "trigger_time": time.time()}]
    remember = engine._remember_sell_signals

    def order_thread_runs_first():
        order_now(engine, "SHORT")
        remember()

    engine._remember_sell_signals = order_thread_runs_first
    engine.save_trade_settings({"live": True, "buy": True, "sell": True, "stop_usd": 0.2, "take_usd": 0.6})
    engine.spike.stop()
    assert ex.entries == []
