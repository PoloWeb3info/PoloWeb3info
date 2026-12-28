"""Pause reads, pending adoption, page weight, order age, signal-file lock, and the low fixes."""

import json
import threading
import time

import pytest

from tests.fake_futures import FakeFutures, lost
from tests.test_live_trade_review import COIN, buy, make_book, make_engine, settle
from tests.test_signal_review import history, make, minute, order_now
from trend_bot import ban_guard
from trend_bot.live import LiveBook
from trend_bot.signal_trade import SignalOrders, TradeLog


@pytest.fixture(autouse=True)
def _no_pause():
    ban_guard.reset()
    yield
    ban_guard.reset()


def test_pause_reads_positions_at_most_every_30_seconds(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    ban_guard.note_limit(429, {"Retry-After": "120"}, "slow down")
    before = exchange.calls.get("positions", 0)
    book.sync()
    book.sync()
    book.sync()
    assert exchange.calls.get("positions", 0) - before == 1


def test_pending_entry_is_adopted_during_a_pause(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    exchange.pos[COIN] = (29.0, 1.0)
    exchange.orders[1] = {
        "orderId": 1, "clientOrderId": "tb" + "b" * 16, "symbol": COIN, "side": "BUY",
        "avgPrice": "1.0", "executedQty": "29", "cumQuote": "29", "status": "FILLED",
    }
    book.state["pending_entries"] = {COIN: {"id": "tb" + "b" * 16, "side": "LONG", "qty": "29"}}
    assert exchange.without_stop() == [COIN]
    ban_guard.note_limit(429, {"Retry-After": "120"}, "slow down")
    book.sync()
    assert exchange.without_stop() == []


def test_page_state_reuses_the_last_account_read(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    engine = make_engine(tmp_path, exchange)
    engine.book.sync()
    before = exchange.calls.get("account", 0)
    engine.state()
    engine.state()
    assert exchange.calls.get("account", 0) == before
    engine.spike.stop()


def test_slow_account_sync_does_not_send_an_old_signal(tmp_path):
    engine, exchange = make(tmp_path, history(minute()))
    engine.book.client.account = lambda: time.sleep(6) or {"totalWalletBalance": "100", "availableBalance": "100"}
    order_now(engine)
    engine.spike.stop()
    assert exchange.entries == []


def test_signal_order_claims_share_one_lock(tmp_path):
    orders = SignalOrders(tmp_path / "signal_orders.json", TradeLog(tmp_path / "trades.jsonl"))
    errors = []

    def claim(n):
        try:
            orders.claim(f"sig-{n}")
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=claim, args=(n,)) for n in range(40)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    saved = json.loads((tmp_path / "signal_orders.json").read_text())
    assert len(saved["seen"]) == 40


def test_target_already_passed_closes_the_trade(tmp_path):
    exchange = FakeFutures({COIN: 1.0})
    book = make_book(tmp_path, exchange)
    assert buy(book)
    exchange.algo[COIN] = [row for row in exchange.algo[COIN] if row["orderType"] != "TAKE_PROFIT_MARKET"]
    exchange.prices[COIN] = 1.05
    book.sync()
    assert COIN not in exchange.pos


def test_small_price_is_sent_as_a_plain_decimal(tmp_path):
    book = LiveBook(tmp_path / "live.json")
    exchange = FakeFutures({COIN: 0.00005}, tick="0.00001")
    book.client = exchange.client()
    text = book._plain_price(COIN, 0.000051)
    assert "e" not in text.lower()
    assert text == "0.00005"


def test_settings_refuse_a_stop_that_can_reach_liquidation(tmp_path):
    from trend_bot.engine import Engine

    engine = Engine(tmp_path)
    try:
        engine.save_trade_settings({"live": False, "buy": True, "sell": False, "stop_usd": 2.5, "take_usd": 3.0})
        raise AssertionError("liquidation stop was saved")
    except ValueError:
        pass
    saved = engine.save_trade_settings({"live": False, "buy": True, "sell": False, "stop_usd": 0.2, "take_usd": 0.6})
    assert saved["stop_usd"] == 0.2
    engine.spike.stop()
