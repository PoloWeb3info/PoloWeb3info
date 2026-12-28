"""A sync must not adopt a coin whose entry is still being sent."""

import threading
import time

import httpx

from tests.fake_futures import FakeFutures
from trend_bot.live import LiveBook

COIN = "AAAUSDT"


def test_sync_does_not_adopt_an_order_still_being_sent(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    filled = threading.Event()
    release = threading.Event()

    def slow_reply():
        row = exchange._fill(exchange.log[-1][1])
        filled.set()
        assert release.wait(5)
        return httpx.Response(200, json=row)

    exchange.faults[("entry", 1)] = slow_reply
    book = LiveBook(tmp_path / "live.json")
    book.client = exchange.client()
    book.wallet = book.available = 100

    opened = {}

    def order():
        opened["trade"] = book.open_signal(COIN, "LONG", 1.0, 0, 0, 50_000_000)

    worker = threading.Thread(target=order)
    worker.start()
    assert filled.wait(5)
    book.sync()
    assert exchange.calls.get("stop", 0) == 0
    release.set()
    worker.join(10)
    assert opened.get("trade") is not None
    assert exchange.without_stop() == []
    stops = [row for row in exchange.algo.get(COIN, []) if row["orderType"] == "STOP_MARKET"]
    assert len(stops) == 1
    assert [pos["symbol"] for pos in book.snapshot()["open"]] == [COIN]
