"""After a start, the first evaluation records a signal and does not trade it."""

import time

from tests.fake_futures import FakeFutures
from tests.test_signal_review import COIN, history, make, minute, stream
from trend_bot.engine import Engine


def test_first_evaluation_after_start_records_and_does_not_trade(tmp_path):
    t = minute()
    # 15 minutes at 2x, last candles under 3x, price up more than 2%.
    tail = [(100.0, 2000.0)] * 14 + [(102.5, 2000.0)]
    engine, exchange = make(tmp_path, history(t, tail=tail))
    engine.spike.started_at = time.time()
    engine._run_signal()
    stream(engine, t, 102.5, 2000)
    stream(engine, t, 102.6, 2000)
    assert exchange.entries == []
    engine.spike.stop()


def test_restart_records_the_new_rule_before_any_order(tmp_path):
    t = minute()
    tail = [(100.0, 2000.0)] * 14 + [(102.5, 2000.0)]
    rows = history(t, tail=tail)
    first, exchange = make(tmp_path, rows)
    first._run_signal()
    first.spike.stop()
    again = Engine(tmp_path)
    again.book.client = exchange.client()
    again.book.wallet = again.book.available = 100
    again.coins = [{"symbol": COIN, "price": 102.5, "quote_volume": 50_000_000}]
    again.api.book_ticker = lambda s: (102.49, 102.51)
    again.switch_path.write_text('{"enabled": true}')
    again.spike.feed.watch = lambda symbols: None
    again.spike.feed.connected = True
    again.spike.feed.last_beat_at = time.time()
    again.spike.history.bars[COIN] = rows
    again.spike.feed.bars[COIN] = rows[-90:]
    again.spike.feed.seeded.add(COIN)
    again._run_signal()
    stream(again, t, 102.6, 2000)
    assert exchange.entries == []
    again.spike.stop()
