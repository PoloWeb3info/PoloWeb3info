"""Minute-open retries stay inside the 5 second window and send one order."""

import httpx

from trend_bot.engine import ENTRY_WINDOW_SEC
from trend_bot.four_hour import Plan
from trend_bot.live import LiveBook
from tests.test_two_hour_trading import FakeClient, make_engine

NOW = 1_783_468_800
MINUTE = NOW - NOW % 60 + 60


def plan(symbol, side, low, high, stop, confirmed):
    return Plan(
        symbol=symbol,
        side=side,
        confirmed=confirmed,
        candle=confirmed - 14400,
        mother=confirmed - 28800,
        low=low,
        high=high,
        stop=stop,
        take=low - 4 * (stop - low) if side == "SHORT" else high + 4 * (high - stop),
        rationale="test",
    )


class ClockApi:
    def __init__(self, clock, opens, appear_at, breach_at=None):
        self.clock = clock
        self.opens = opens
        self.appear_at = appear_at
        self.breach_at = breach_at or {}
        self.price = next(iter(opens.values()))
        self.calls = []
        self.fail_status = 0
        self.used_weight_1m = 0

    def klines(self, symbol, interval, limit=250, max_age=None, tries=4):
        self.calls.append((symbol, interval))
        self.used_weight_1m += 1
        if self.fail_status:
            request = httpx.Request("GET", "https://example.test/klines")
            response = httpx.Response(self.fail_status, request=request)
            raise httpx.HTTPStatusError("limited", request=request, response=response)
        now = self.clock["now"]
        stamp = int(now) - int(now) % 60
        rows = []
        for i in range(limit):
            t = stamp - (limit - 1 - i) * 60
            opened = self.opens.get(symbol, self.price)
            high = opened
            low = opened
            if t in self.breach_at.get(symbol, {}):
                high = self.breach_at[symbol][t]
            rows.append({"time": t, "open": opened, "high": high, "low": low, "close": opened, "quote_volume": 20_000})
        appear = self.appear_at.get(symbol, 0)
        if now < stamp + appear:
            rows = [row for row in rows if row["time"] != stamp]
        return rows

    def last_price(self, symbol):
        return self.opens.get(symbol, self.price)

    def mark_price(self, symbol):
        return self.last_price(symbol)

    def top_movers(self, n, min_quote_volume=0):
        return [{"symbol": "BTCUSDT", "price": self.price, "change_pct": 1, "quote_volume": 30_000_000, "bucket": "GAINER"}]

    def ticker_row(self, symbol):
        return {"symbol": symbol, "price": self.last_price(symbol), "change_pct": 0, "quote_volume": 30_000_000, "bucket": "OPEN"}


def arm_clock(monkeypatch, clock):
    monkeypatch.setattr("trend_bot.engine.time.time", lambda: clock["now"])
    monkeypatch.setattr("trend_bot.live.time.time", lambda: clock["now"])
    monkeypatch.setattr("trend_bot.engine.time.sleep", lambda sec: clock.__setitem__("now", clock["now"] + sec))


def ready(tmp_path, monkeypatch, api, setups):
    clock = api.clock
    engine, _, client = make_engine(tmp_path, monkeypatch, api, trade=True, now=clock["now"])
    arm_clock(monkeypatch, clock)
    engine.api = api
    client.api = api
    engine.book.client = client
    for setup in setups:
        engine.book.save_setup(setup)
    return engine, client


def short_setup(symbol, low, high, stop, confirmed=NOW):
    return plan(symbol, "SHORT", low, high, stop, confirmed).as_setup(30_000_000, "4h")


def test_bar_delays_fill_inside_the_window(tmp_path, monkeypatch):
    for delay in (0, 1, 3, 4.9):
        clock = {"now": MINUTE + 0.05}
        api = ClockApi(clock, {"BTCUSDT": 100.1}, {"BTCUSDT": delay})
        setup = plan("BTCUSDT", "LONG", 100.0, 100.2, 99.05, NOW).as_setup(30_000_000, "4h")
        engine, client = ready(tmp_path / str(delay), monkeypatch, api, [setup])
        engine._try_four_hour_entries()
        assert len(client.orders) == 1, delay
        assert [row["kind"] for row in client.protect] == ["STOP_MARKET", "TAKE_PROFIT_MARKET"]
        assert clock["now"] < MINUTE + ENTRY_WINDOW_SEC


def test_bar_after_five_seconds_or_never_does_not_order(tmp_path, monkeypatch):
    for delay in (5.1, 30):
        clock = {"now": MINUTE + 0.05}
        api = ClockApi(clock, {"BTCUSDT": 100.1}, {"BTCUSDT": delay})
        setup = plan("BTCUSDT", "LONG", 100.0, 100.2, 99.05, NOW).as_setup(30_000_000, "4h")
        engine, client = ready(tmp_path / str(delay), monkeypatch, api, [setup])
        engine._try_four_hour_entries()
        assert client.orders == []
        assert engine.book.pending_setups()["BTCUSDT"]["entry_minute"] == MINUTE


def test_open_outside_zone_does_not_order(tmp_path, monkeypatch):
    clock = {"now": MINUTE + 0.05}
    api = ClockApi(clock, {"BTCUSDT": 100.4}, {"BTCUSDT": 1})
    setup = plan("BTCUSDT", "LONG", 100.0, 100.2, 99.05, NOW).as_setup(30_000_000, "4h")
    engine, client = ready(tmp_path, monkeypatch, api, [setup])
    engine._try_four_hour_entries()
    assert client.orders == []
    assert "BTCUSDT" in engine.book.pending_setups()


def test_unread_minute_does_not_hide_a_breach(tmp_path, monkeypatch):
    clock = {"now": MINUTE + 0.05}
    api = ClockApi(clock, {"MEUSDT": 0.02973}, {"MEUSDT": 30}, breach_at={"MEUSDT": {MINUTE: 0.02978}})
    setup = short_setup("MEUSDT", 0.02973, 0.02977, 0.030052815)
    engine, client = ready(tmp_path, monkeypatch, api, [setup])
    engine._try_four_hour_entries()
    assert client.orders == []
    clock["now"] = MINUTE + 61
    engine._review_four_hour()
    assert "MEUSDT" not in engine.book.pending_setups()
    assert "breached" in engine.book.last_error


def test_second_coin_is_checked_while_the_first_bar_is_late(tmp_path, monkeypatch):
    clock = {"now": MINUTE + 0.05}
    api = ClockApi(
        clock,
        {"AAAUSDT": 100.1, "BBBUSDT": 100.1, "CCCUSDT": 100.1},
        {"AAAUSDT": 3, "BBBUSDT": 0, "CCCUSDT": 1},
    )
    setups = [
        plan(symbol, "LONG", 100.0, 100.2, 99.05, NOW).as_setup(30_000_000, "4h")
        for symbol in ("AAAUSDT", "BBBUSDT", "CCCUSDT")
    ]
    setups[0]["quote_volume"] = 50_000_000
    setups[1]["quote_volume"] = 40_000_000
    setups[2]["quote_volume"] = 30_000_000
    engine, client = ready(tmp_path, monkeypatch, api, setups)
    engine.book.max_open = 8
    engine._try_four_hour_entries()
    assert [row["symbol"] for row in client.orders] == ["BBBUSDT", "CCCUSDT", "AAAUSDT"]


def test_rate_limit_stops_retries(tmp_path, monkeypatch):
    clock = {"now": MINUTE + 0.05}
    api = ClockApi(clock, {"BTCUSDT": 100.1}, {"BTCUSDT": 0})
    api.fail_status = 429
    setup = plan("BTCUSDT", "LONG", 100.0, 100.2, 99.05, NOW).as_setup(30_000_000, "4h")
    engine, client = ready(tmp_path, monkeypatch, api, [setup])
    engine._try_four_hour_entries()
    assert client.orders == []
    assert api.calls.count(("BTCUSDT", "1m")) <= 3
    assert "BTCUSDT" in engine.book.pending_setups()
    assert "entry_minute" not in engine.book.pending_setups()["BTCUSDT"]


def test_slow_order_reply_does_not_send_a_second_order(tmp_path, monkeypatch):
    clock = {"now": MINUTE + 1}
    api = ClockApi(clock, {"BTCUSDT": 100.1}, {"BTCUSDT": 0})
    setup = plan("BTCUSDT", "LONG", 100.0, 100.2, 99.05, NOW).as_setup(30_000_000, "4h")
    engine, client = ready(tmp_path, monkeypatch, api, [setup])
    original = client.limit_ioc

    def slow(symbol, side, quantity, price):
        clock["now"] += 8
        return original(symbol, side, quantity, price)

    client.limit_ioc = slow
    engine._try_four_hour_entries()
    assert len(client.orders) == 1
    engine._try_four_hour_entries()
    assert len(client.orders) == 1


def test_clock_is_rechecked_before_the_order(tmp_path, monkeypatch):
    clock = {"now": MINUTE + 4.8}
    api = ClockApi(clock, {"BTCUSDT": 100.1}, {"BTCUSDT": 0})
    setup = plan("BTCUSDT", "LONG", 100.0, 100.2, 99.05, NOW).as_setup(30_000_000, "4h")
    engine, client = ready(tmp_path, monkeypatch, api, [setup])
    original = engine.book.client.set_leverage

    def late(symbol, leverage):
        clock["now"] = MINUTE + 5.2
        return original(symbol, leverage)

    engine.book.client.set_leverage = late
    engine._try_four_hour_entries()
    assert client.orders == []


def test_dot_0401_fills_and_river_0601_does_not(tmp_path, monkeypatch):
    clock = {"now": MINUTE + 0.2}
    api = ClockApi(clock, {"DOTUSDT": 0.5360, "RIVERUSDT": 1.2096}, {"DOTUSDT": 3, "RIVERUSDT": 3})
    dot = short_setup("DOTUSDT", 0.5357, 0.5361, 0.54119295)
    river = short_setup("RIVERUSDT", 1.2106, 1.2122, 1.2237159)
    engine, client = ready(tmp_path, monkeypatch, api, [dot, river])
    engine.book.client.filters = lambda symbol: {"step": "0.001", "tick": "0.0001", "min_qty": 0.001, "min_notional": 5}
    engine._try_four_hour_entries()
    assert [row["symbol"] for row in client.orders] == ["DOTUSDT"]
    assert "RIVERUSDT" in engine.book.pending_setups()
    opened = engine.book.snapshot()["open"][0]
    assert opened["symbol"] == "DOTUSDT"
    assert [row["kind"] for row in client.protect] == ["STOP_MARKET", "TAKE_PROFIT_MARKET"]


def test_first_trade_fills_when_the_kline_bar_is_still_missing(tmp_path, monkeypatch):
    clock = {"now": MINUTE + 0.2}
    api = ClockApi(clock, {"BTCUSDT": 100.1}, {"BTCUSDT": 30})
    api.trade_at = 1.0
    api.trade_px = 100.1

    def first_minute_trade(symbol, minute):
        if clock["now"] < minute + api.trade_at:
            return 0.0
        return api.trade_px

    api.first_minute_trade = first_minute_trade
    setup = plan("BTCUSDT", "LONG", 100.0, 100.2, 99.05, NOW).as_setup(30_000_000, "4h")
    engine, client = ready(tmp_path, monkeypatch, api, [setup])
    engine._try_four_hour_entries()
    assert len(client.orders) == 1
    assert clock["now"] < MINUTE + ENTRY_WINDOW_SEC
    assert clock["now"] >= MINUTE + 1


def test_trade_from_the_previous_minute_is_not_used(tmp_path, monkeypatch):
    clock = {"now": MINUTE + 0.2}
    api = ClockApi(clock, {"BTCUSDT": 100.1}, {"BTCUSDT": 30})
    api.first_minute_trade = lambda symbol, minute: 0.0
    setup = plan("BTCUSDT", "LONG", 100.0, 100.2, 99.05, NOW).as_setup(30_000_000, "4h")
    engine, client = ready(tmp_path, monkeypatch, api, [setup])
    engine._try_four_hour_entries()
    assert client.orders == []
    assert engine.book.pending_setups()["BTCUSDT"]["entry_minute"] == MINUTE


def test_last_price_is_not_used_when_trade_and_bar_are_missing(tmp_path, monkeypatch):
    clock = {"now": MINUTE + 0.2}
    api = ClockApi(clock, {"BTCUSDT": 100.1}, {"BTCUSDT": 30})
    api.first_minute_trade = lambda symbol, minute: 0.0
    api.last_price = lambda symbol: 100.1
    setup = plan("BTCUSDT", "LONG", 100.0, 100.2, 99.05, NOW).as_setup(30_000_000, "4h")
    engine, client = ready(tmp_path, monkeypatch, api, [setup])
    engine._try_four_hour_entries()
    assert client.orders == []


def test_stream_trade_is_kept_only_after_a_print_from_before_the_minute():
    from trend_bot.binance import BinancePublic

    api = BinancePublic.__new__(BinancePublic)
    api._cache_lock = __import__("threading").Lock()
    api._trade_first = {}
    api._trade_last = {}
    api._get = lambda path, params, tries=1: []
    late = {
        "data": {"s": "BTCUSDT", "T": MINUTE * 1000 + 40, "p": "100.4"},
    }
    api._note_stream_trade(__import__("json").dumps(late))
    assert api.first_minute_trade("BTCUSDT", MINUTE) == 0.0
    api._trade_last = {}
    api._note_stream_trade(__import__("json").dumps({
        "data": {"s": "BTCUSDT", "T": MINUTE * 1000 - 8, "p": "99.9"},
    }))
    api._note_stream_trade(__import__("json").dumps({
        "data": {"s": "BTCUSDT", "T": MINUTE * 1000 + 12, "p": "100.1"},
    }))
    api._note_stream_trade(__import__("json").dumps({
        "data": {"s": "BTCUSDT", "T": MINUTE * 1000 + 30, "p": "100.3"},
    }))
    assert api.first_minute_trade("BTCUSDT", MINUTE) == 100.1


def test_recent_trades_need_a_print_from_before_the_minute():
    from trend_bot.binance import BinancePublic

    api = BinancePublic.__new__(BinancePublic)
    api._cache_lock = __import__("threading").Lock()
    api._trade_first = {}
    api._get = lambda path, params, tries=1: [
        {"id": 2, "price": "100.4", "time": MINUTE * 1000 + 20},
    ]
    assert api.first_minute_trade("BTCUSDT", MINUTE) == 0.0
    api._get = lambda path, params, tries=1: [
        {"id": 1, "price": "99.9", "time": MINUTE * 1000 - 5},
        {"id": 3, "price": "100.2", "time": MINUTE * 1000 + 30},
        {"id": 2, "price": "100.1", "time": MINUTE * 1000 + 10},
    ]
    assert api.first_minute_trade("BTCUSDT", MINUTE) == 100.1


def test_meusdt_late_opens_inside_the_zone(tmp_path, monkeypatch):
    # 18:02, 18:03 and 18:04 opened inside the zone and the bar arrived 3 seconds late.
    # 18:02 opened on the zone low, so the unchanged short slip leaves the zone.
    # 18:03 and 18:04 stay inside the zone after the slip and fill.
    cases = ((0.02973, False), (0.02975, True), (0.02974, True))
    for opened, fills in cases:
        clock = {"now": MINUTE + 0.2}
        api = ClockApi(clock, {"MEUSDT": opened}, {"MEUSDT": 3})
        setup = short_setup("MEUSDT", 0.02973, 0.02977, 0.030052815)
        engine, client = ready(tmp_path / str(opened), monkeypatch, api, [setup])
        engine.book.client.filters = lambda symbol: {"step": "0.1", "tick": "0.00001", "min_qty": 0.1, "min_notional": 5}
        engine._try_four_hour_entries()
        assert api.calls.count(("MEUSDT", "1m")) >= 2, opened
        assert clock["now"] >= MINUTE + 3, opened
        if fills:
            assert len(client.orders) == 1, opened
            assert client.orders[0]["symbol"] == "MEUSDT"
            assert [row["kind"] for row in client.protect] == ["STOP_MARKET", "TAKE_PROFIT_MARKET"]
            assert clock["now"] < MINUTE + ENTRY_WINDOW_SEC
        else:
            assert client.orders == []
            assert engine.book.pending_setups()["MEUSDT"]["entry_minute"] == MINUTE
