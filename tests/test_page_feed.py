"""The page reads memory, sends only changes, and never syncs the book."""

import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from trend_bot.page_feed import PageFeed, roll, unbroken_tail
from trend_bot.signal_board import SignalBoard


def bar(stamp, price=10.0, quote=5.0):
    return {"time": int(stamp), "open": price, "high": price + 1, "low": price - 1, "close": price + 0.5, "volume": 1.0, "quote_volume": quote}


class FakeApi:
    used_weight_1m = 0
    _ticker_cache = None

    def __init__(self):
        self.calls = []

    def klines(self, symbol, interval, limit=250, max_age=None, tries=4, end_time=None):
        self.calls.append((symbol, interval, limit))
        span = {"1m": 60, "4h": 14400}[interval]
        last = int(time.time()) // span * span
        return [bar(last - span * index) for index in range(limit)][::-1]


class FakeBook:
    def __init__(self):
        self.order_lock = threading.Lock()
        self.last_error = ""
        self.state = {"open": [{"symbol": "AUSDT"}]}
        self.marks = 0

    def ready(self):
        return True

    def sync(self):
        raise AssertionError("a page request must not sync the book")

    def sync_marks(self):
        self.marks += 1
        return True

    def snapshot(self):
        return {"open": [{"symbol": "AUSDT", "unrealized": 0.1}], "unrealized": 0.1, "closed": [], "stats": {}, "equity": 9.0, "margin_usdt": 3.0, "leverage": 10.0, "max_open": 8}


@pytest.fixture
def feed(tmp_path):
    minute = int(time.time()) // 60 * 60
    history = {"AUSDT": [bar(minute - 60 * index, 10 + index % 7) for index in range(4320, 0, -1)]}
    forming = {"AUSDT": bar(minute, 20.0)}
    spike = SimpleNamespace(
        history=SimpleNamespace(walk={"AUSDT": {"events": []}}, snapshot=lambda symbol: list(history.get(symbol) or [])),
        feed=SimpleNamespace(forming=forming, forming_at={"AUSDT": time.time()}, forming_bar=lambda symbol: (forming.get(symbol), time.time())),
        live_events={},
        reading=lambda symbol: {"ready": True, "signal": "", "reason": "", "note": "quiet"},
    )
    engine = SimpleNamespace(
        spike=spike, api=FakeApi(), book=FakeBook(), lock=threading.Lock(), last_error="", last_scan_at=1, selected="BTCUSDT",
        coins=[{"symbol": "AUSDT", "price": 1.0, "change_pct": 2.0, "quote_volume": 3e7}, {"symbol": "BUSDT", "price": 2.0, "change_pct": 1.0, "quote_volume": 5e7}],
        keys=SimpleNamespace(public=lambda: {"configured": True, "api_key_masked": "x"}),
        switch_path=tmp_path / "a", sides_path=tmp_path / "b", exits_path=tmp_path / "c", trade_enabled=lambda: False, _price_tick=lambda symbol: "0.01", _priced_reading=lambda symbol, reading: reading,
    )
    page = PageFeed(engine, SignalBoard(engine, tmp_path / "board.json"))
    page.history = history
    return page


def rebuild(feed, answer):
    feed.built_at = 0
    return feed.live(answer["rev"], answer["epoch"])


def test_first_answer_is_full_and_the_next_holds_only_changes(feed):
    first = feed.live()
    assert first["full"] and {row["symbol"] for row in first["coins"]} == {"AUSDT", "BUSDT"}
    assert first["open"][0]["unrealized"] == 0.1
    quiet = rebuild(feed, first)
    assert quiet["coins"] == [] and not {"open", "signals", "closed", "meta"} & set(quiet)
    feed.engine.coins[1]["price"] = 2.5
    moved = rebuild(feed, quiet)
    assert [(row["symbol"], row["price"]) for row in moved["coins"]] == [("BUSDT", 2.5)]
    feed.engine.coins.pop()
    assert rebuild(feed, moved)["gone"] == ["BUSDT"]


def test_a_restarted_server_sends_everything_again(feed):
    first = feed.live()
    again = feed.live(first["rev"], "another-run")
    assert again["full"] and len(again["coins"]) == 2


def test_two_pages_each_get_the_changes_they_missed(feed):
    first = feed.live()
    feed.engine.coins[1]["price"] = 2.5
    fast = rebuild(feed, first)
    rebuild(feed, fast)
    late = rebuild(feed, first)
    assert [row["price"] for row in late["coins"]] == [2.5]


def test_the_stream_price_is_used_when_it_is_fresh(feed):
    prices = {row["symbol"]: row["price"] for row in feed.live()["coins"]}
    assert prices == {"AUSDT": 20.5, "BUSDT": 2.0}


def test_chart_comes_from_memory_and_includes_the_running_candle(feed):
    data = feed.chart("AUSDT", "15m")
    assert feed.engine.api.calls == []
    assert len(data["bars"]) == 192 and data["more"] is False
    assert data["bars"][-1][4] == 20.5
    assert all(b[0] - a[0] == 900 for a, b in zip(data["bars"], data["bars"][1:]))


def test_first_1m_chart_is_small_until_a_signal_needs_more(feed):
    small = feed.chart("AUSDT", "1m")
    assert len(small["bars"]) == 300 and small["more"] is True
    older = feed.older_bars("AUSDT", "1m", small["bars"][0][0])["bars"]
    assert len(older) + 300 == 1440 and older[-1][0] == small["bars"][0][0] - 60
    start = small["bars"][-1][0] - 600 * 60
    feed.board.signals["AUSDT"] = [{"side": "LONG", "start_time": start, "price": 1.0}]
    assert feed.chart("AUSDT", "1m")["bars"][0][0] < start
    assert feed.engine.api.calls == []


def test_tail_sends_the_last_candles_or_asks_for_a_reload(feed):
    bars = feed.chart("AUSDT", "1m")["bars"]
    assert [row[0] for row in feed.tail("AUSDT", "1m", bars[-3][0])["bars"]] == [row[0] for row in bars[-3:]]
    assert feed.tail("AUSDT", "1m", bars[-1][0] - 400 * 60).get("reload") is True


def test_a_coin_without_a_stream_uses_one_short_request(feed):
    assert len(feed.chart("ZUSDT", "1m")["bars"]) == 300
    feed.tail("ZUSDT", "1m", int(time.time()) - 60)
    assert [call[2] for call in feed.engine.api.calls] == [1440, 3]


def test_older_4h_candles_are_fetched_once_and_joined(feed):
    assert len(feed.chart("AUSDT", "4h")["bars"]) < 42
    assert feed.warm_one() == "AUSDT"
    data = feed.chart("AUSDT", "4h")
    assert len(data["bars"]) == 42 and data["more"] is False
    assert all(b[0] - a[0] == 14400 for a, b in zip(data["bars"], data["bars"][1:]))
    while any(time.time() - feed.older_tried.get(row["symbol"], 0) >= 600 for row in feed.engine.coins):
        feed.warm_one()
    assert [call[0] for call in feed.engine.api.calls] == ["AUSDT"]


def test_marks_are_read_only_for_a_viewer_and_never_during_an_order(feed):
    now = time.time()
    assert feed.refresh_marks(now) is False
    feed.live()
    with feed.engine.book.order_lock:
        assert feed.refresh_marks(now) is False
    assert feed.refresh_marks(now) is True
    assert feed.refresh_marks(now + 1) is False
    assert feed.refresh_marks(now + 60) is False
    assert feed.engine.book.marks == 1


def test_roll_skips_a_partial_first_bucket_and_a_gap():
    rows = roll([bar(240), bar(300, 10, 1), bar(360, 12, 2), bar(600, 9, 4)], 300)
    assert rows == [[300, 10, 13, 9, 12.5, 3], [600, 9, 10, 8, 9.5, 4]]
    assert [row["time"] for row in unbroken_tail([bar(0), bar(60), bar(300), bar(360)])] == [300, 360]


def test_page_updates_the_last_candle_and_polls_every_2_seconds():
    script = Path("trend_bot/static/app.js").read_text()
    assert "const POLL_MS = 2000;" in script and "candleSeries.update(" in script
    update = script.split("function updateChart")[1].split("async function loadChart")[0]
    assert "setData" not in update and "fitContent" not in update


def test_page_works_on_a_server_without_the_new_endpoints():
    page = Path("trend_bot/static/index.html").read_text()
    script = Path("trend_bot/static/app.js").read_text()
    assert "fastServer = answer.status !== 404" in script
    assert 'fromState(await api("/api/state"))' in script and "/api/chart?symbol=" in script
    assert "app.js?v=129" in page and "app.css?v=55" in page


def test_trade_settings_keep_an_unsaved_edit_and_the_field_names():
    page = Path("trend_bot/static/index.html").read_text()
    script = Path("trend_bot/static/app.js").read_text()
    for name in ("setLive", "setBuy", "setSell"):
        assert f'id="{name}" type="checkbox" role="switch"' in page
    assert "if (tradeDirty ||" in script
    for field in ("live:", "buy:", "sell:", "stop_usd:", "take_usd:"):
        assert field in script.split('fetch("/api/trade-settings"')[1].split("});")[0]


def test_coin_off_the_list_gets_a_short_live_read(feed):
    feed.engine.coins = []
    minute = int(time.time()) // 60 * 60
    feed.tail("AUSDT", "1m", minute)
    assert feed.engine.api.calls == []  # Still streamed, so memory is current.
    feed.engine.spike.feed.forming_at["AUSDT"] = time.time() - 60
    assert feed.tail("AUSDT", "1m", minute)["bars"][-1][0] >= minute
    symbol, interval, limit = feed.engine.api.calls[-1]
    assert (symbol, interval) == ("AUSDT", "1m") and limit <= 3


def test_boot_opens_the_first_coin_when_the_remembered_one_is_gone(monkeypatch):
    from trend_bot import app

    def chart(symbol, interval):
        if symbol == "GONEUSDT":
            raise RuntimeError("Invalid symbol")
        return {"symbol": symbol, "interval": interval, "bars": [[1, 1, 1, 1, 1, 1]]}

    monkeypatch.setattr(app, "page", SimpleNamespace(live=dict, first_symbol=lambda: "AUSDT", chart=chart))
    monkeypatch.setattr(app, "engine", SimpleNamespace(selected=""))
    assert b'"AUSDT"' in app.boot("4h", "GONEUSDT").body
    assert b'"BUSDT"' in app.boot("4h", "busdt").body


def test_live_answer_carries_the_trade_settings(feed):
    meta = feed.live()["meta"]
    assert (meta["trade_switch"], meta["buy_trades"], meta["sell_trades"], meta["stop_usd"], meta["take_usd"]) == (False, True, False, 0.2, 0.6)


def test_a_missing_logo_answers_at_once_and_is_fetched_once(tmp_path):
    from trend_bot.logo_feed import LogoFeed

    asked = threading.Event()
    calls = []
    store = SimpleNamespace(directory=tmp_path, get=lambda asset: (calls.append(asset), asked.set()))
    logos = LogoFeed(store)
    for _ in range(3):
        data, mime, keep = logos.get("NEWUSDT")
        assert mime == "image/svg+xml" and b"NEW" in data and keep == 300
    assert asked.wait(2) and calls == ["NEW"]
    (tmp_path / "NEW.png").write_bytes(b"\x89PNG" + b"0" * 60)
    assert logos.get("NEWUSDT")[1] == "image/png"
