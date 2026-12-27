"""Close timing, request weight, failed reads, and a real 0.00% change."""

import threading
import time

import httpx

from trend_bot.binance import BinancePublic, REQUEST_WEIGHT_SOFT_CAP, kline_weight, request_weight
from trend_bot.two_hour import KLINE_LIMIT, TWO_HOURS, TwoHourWatch

NOW = 1_783_468_800


def candle(stamp, close=100.0):
    return {"time": stamp, "open": close, "high": close, "low": close, "close": close, "quote_volume": 2_000_000}


def closed_series(boundary, step, forming=True):
    bars = [candle(boundary - i * step) for i in range(15, 0, -1)]
    if forming:
        bars.append(candle(boundary))
    return bars


class Api:
    def __init__(self, delay=0.0, fail=None, unfinished=()):
        self.delay = delay
        self.fail = fail or {}
        self.unfinished = set(unfinished)
        self.calls = []
        self.used_weight_1m = 0

    def klines(self, symbol, interval, limit=250, max_age=None, tries=4):
        self.calls.append(symbol)
        self.used_weight_1m += kline_weight(limit)
        if self.delay:
            time.sleep(self.delay)
        if symbol in self.fail:
            raise self.fail[symbol]
        if symbol in self.unfinished:
            return closed_series(NOW, TWO_HOURS, forming=False)
        return closed_series(NOW, TWO_HOURS, forming=True)

    def weight_left(self, soft_cap=REQUEST_WEIGHT_SOFT_CAP):
        return max(0, soft_cap - self.used_weight_1m)


def test_kline_and_ticker_weights_match_the_futures_table():
    assert kline_weight(8) == 1
    assert kline_weight(16) == 1
    assert kline_weight(99) == 1
    assert kline_weight(100) == 2
    assert kline_weight(250) == 2
    assert kline_weight(1500) == 10
    assert request_weight("/fapi/v1/ticker/24hr") == 40
    assert request_weight("/fapi/v1/ticker/24hr", {"symbol": "BTCUSDT"}) == 1


def test_shared_close_stays_well_below_the_weight_limit():
    # One minute that contains a 4h close and a 2h close, plus the normal scan.
    coins = 65
    ticker = 20 * 40
    four_refresh = 3 * coins * kline_weight(8)
    four_close = coins * kline_weight(8)
    two_close = coins * kline_weight(KLINE_LIMIT)
    page = 20 * kline_weight(250)
    day_seed = 4 * kline_weight(1500)
    peak = ticker + four_refresh + four_close + two_close + page + day_seed
    assert peak < 1600
    assert peak < 2400 * 0.75


def test_all_coins_are_judged_before_the_first_entry_minute():
    api = Api(delay=0.02)
    watch = TwoHourWatch(api, 0)
    rows = [(f"C{i}USDT", 100.5) for i in range(65)]
    started = time.time()
    watch.step(rows, NOW + 4, NOW + 4)
    elapsed = time.time() - started
    assert len(api.calls) == 65
    assert all(watch.reads[symbol]["state"] != "updating" for symbol, _ in rows)
    assert elapsed < 60
    assert watch.catching_up([symbol for symbol, _ in rows], NOW + 4) is False


def test_unfinished_candle_is_not_judged():
    api = Api(unfinished={"BTCUSDT"})
    watch = TwoHourWatch(api, 0)
    watch.step([("BTCUSDT", 100.5)], NOW + 4, NOW + 4)
    assert "BTCUSDT" not in watch.bars
    assert watch.reads == {}


def test_slow_or_failed_read_does_not_judge_that_coin_or_block_the_others():
    request = httpx.Request("GET", "https://example.test")
    api = Api(fail={"BADUSDT": httpx.ReadTimeout("slow", request=request)})
    watch = TwoHourWatch(api, 0)
    rows = [("BTCUSDT", 100.5), ("BADUSDT", 100.5), ("ETHUSDT", 100.5)]
    watch.step(rows, NOW + 4, NOW + 4)
    assert "BTCUSDT" in watch.bars and "ETHUSDT" in watch.bars
    assert "BADUSDT" not in watch.bars
    assert watch.reads["BTCUSDT"]["state"] != "updating"
    assert "BADUSDT" not in watch.reads or watch.reads["BADUSDT"]["state"] == "updating"


def test_rate_limit_still_pauses_two_hour_reads():
    request = httpx.Request("GET", "https://example.test")
    api = Api(fail={"BTCUSDT": httpx.HTTPStatusError("no", request=request, response=httpx.Response(429, request=request))})
    watch = TwoHourWatch(api, 0)
    watch.step([("BTCUSDT", 100.5), ("ETHUSDT", 100.5)], NOW + 4, NOW + 4)
    assert watch.paused_until == NOW + 4 + 600
    before = len(api.calls)
    watch.step([("BTCUSDT", 100.5), ("ETHUSDT", 100.5)], NOW + 10, NOW + 10)
    assert len(api.calls) == before


def test_weight_cap_delays_a_read_instead_of_crossing_the_budget():
    api = Api()
    api.used_weight_1m = REQUEST_WEIGHT_SOFT_CAP
    watch = TwoHourWatch(api, 0)
    watch.step([("BTCUSDT", 100.5)], NOW + 4, NOW + 4)
    assert api.calls == []
    assert "BTCUSDT" not in watch.bars


def test_four_hour_cache_does_not_serve_the_pre_close_candle():
    api = BinancePublic.__new__(BinancePublic)
    api._cache_lock = threading.Lock()
    api._kline_cache = {}
    api._weight_lock = threading.Lock()
    api._weight_events = []
    api.used_weight_1m = 0
    boundary = NOW
    pre = closed_series(boundary - 14400, 14400, forming=True)
    post = closed_series(boundary, 14400, forming=True)
    calls = {"n": 0}

    def fetch(path, params=None, tries=4):
        calls["n"] += 1
        bars = pre if calls["n"] == 1 else post
        return [[bar["time"] * 1000, bar["open"], bar["high"], bar["low"], bar["close"], 1, 0, bar["quote_volume"]] for bar in bars]

    api._get = fetch
    clock = {"now": boundary - 5}
    import trend_bot.binance as binance
    real_time = binance.time.time
    binance.time.time = lambda: clock["now"]
    try:
        first = api.klines("BTCUSDT", "4h", 8, max_age=20)
        assert first[-1]["time"] == boundary - 14400
        clock["now"] = boundary + 1
        second = api.klines("BTCUSDT", "4h", 8, max_age=20)
        assert calls["n"] == 2
        assert second[-1]["time"] == boundary
        assert second[-2]["time"] == boundary - 14400
    finally:
        binance.time.time = real_time


def test_four_hour_close_refetches_a_series_that_ends_before_the_new_candle(tmp_path, monkeypatch):
    from trend_bot.engine import Engine

    boundary = NOW - NOW % 14400
    pre = closed_series(boundary - 14400, 14400, forming=True)
    post = closed_series(boundary, 14400, forming=True)
    calls = {"n": 0}

    class CloseApi:
        def klines(self, symbol, interval, limit=250, max_age=None, tries=4):
            calls["n"] += 1
            return pre if calls["n"] == 1 else post

        def weight_left(self, soft_cap=REQUEST_WEIGHT_SOFT_CAP):
            return soft_cap

    monkeypatch.setattr("trend_bot.engine.time.time", lambda: boundary + 1)
    engine = Engine(tmp_path)
    engine.api = CloseApi()
    bars = engine._closed_four_bars("BTCUSDT", boundary + 1)
    assert calls["n"] == 2
    assert bars[-1]["time"] == boundary
    assert bars[-2]["time"] == boundary - 14400


def test_shared_close_leaves_weight_for_unread_two_hour_coins(tmp_path, monkeypatch):
    from trend_bot.engine import Engine

    boundary = NOW - NOW % 14400
    monkeypatch.setattr("trend_bot.engine.time.time", lambda: boundary + 4)
    engine = Engine(tmp_path)
    engine._scan_symbols = ["BTCUSDT", "ETHUSDT"]

    class CapApi:
        def weight_left(self, soft_cap=REQUEST_WEIGHT_SOFT_CAP):
            return 2

    engine.api = CapApi()
    # Two 2H coins are still unread, so a 4H read would leave them short.
    assert engine._four_weight_ready(boundary + 4) is False
    engine.two_hour.bars["BTCUSDT"] = (boundary, [])
    engine.two_hour.bars["ETHUSDT"] = (boundary, [])
    assert engine._four_weight_ready(boundary + 4) is True


def test_real_zero_change_stays_on_the_scan_and_missing_change_is_not_zero():
    api = BinancePublic.__new__(BinancePublic)
    api._cache_lock = threading.Lock()
    api._ticker_cache = None
    api.crypto_perps = lambda: {"FLAT", "GONE", "UPUSDT", "DOWNUSDT", "MISSUSDT"}
    api._get = lambda path, params=None, tries=4: [
        {"symbol": "UPUSDT", "lastPrice": "1", "priceChangePercent": "1.5", "quoteVolume": "25000000"},
        {"symbol": "DOWNUSDT", "lastPrice": "1", "priceChangePercent": "-2", "quoteVolume": "25000000"},
        {"symbol": "FLATUSDT", "lastPrice": "1", "priceChangePercent": "0.00", "quoteVolume": "25000000"},
        {"symbol": "MISSUSDT", "lastPrice": "1", "quoteVolume": "25000000"},
        {"symbol": "GONEUSDT", "lastPrice": "1", "priceChangePercent": "0.00", "quoteVolume": "1000"},
    ]
    api.crypto_perps = lambda: {"UPUSDT", "DOWNUSDT", "FLATUSDT", "MISSUSDT", "GONEUSDT"}
    rows = api.top_movers(50)
    by_symbol = {row["symbol"]: row for row in rows}
    assert by_symbol["FLATUSDT"]["bucket"] == "FLAT"
    assert by_symbol["FLATUSDT"]["change_pct"] == 0
    assert by_symbol["MISSUSDT"]["bucket"] == "UNKNOWN"
    assert by_symbol["MISSUSDT"]["change_pct"] is None
    assert "GONEUSDT" not in by_symbol
