"""Ticker stream and shared account reads, so the weight stays under the soft cap."""

import threading
import time

from trend_bot.binance import BinancePublic
from trend_bot.live import BinanceSigned


def _api():
    api = BinancePublic.__new__(BinancePublic)
    api._cache_lock = threading.Lock()
    api._ticker_cache = None
    api._ticker_stream_rows = None
    api._ticker_stream_at = 0.0
    api._ticker_base_at = 0.0
    api.calls = 0

    def fake_get(path, params=None):
        api.calls += 1
        return [
            {"symbol": "AAAUSDT", "lastPrice": "1", "priceChangePercent": "3", "quoteVolume": "20000000"},
            {"symbol": "BBBUSDT", "lastPrice": "2", "priceChangePercent": "-4", "quoteVolume": "30000000"},
        ]

    api._get = fake_get
    return api


def test_fresh_ticker_stream_skips_the_rest_pull():
    api = _api()
    api._tickers()
    api._note_ticker_stream('[{"s":"AAAUSDT","c":"1.2","P":"4.5","q":"30000000"}]')
    rows = {row["symbol"]: row for row in api._tickers()}
    assert api.calls == 1
    assert rows["AAAUSDT"]["priceChangePercent"] == "4.5"
    assert rows["AAAUSDT"]["quoteVolume"] == "30000000"
    assert "BBBUSDT" in rows


def test_stale_ticker_stream_uses_one_slow_rest_fallback():
    api = _api()
    api._tickers()
    api._note_ticker_stream('[{"s":"AAAUSDT","c":"1.2","P":"4.5","q":"30000000"}]')
    api._ticker_base_at = time.time() - 31
    first = api._tickers()
    second = api._tickers()
    assert api.calls == 2
    assert {row["symbol"] for row in first} == {row["symbol"] for row in second}
    assert "BBBUSDT" in {row["symbol"] for row in first}


def test_partial_ticker_message_keeps_a_quiet_coin():
    api = _api()
    api._tickers()
    api._note_ticker_stream('[{"s":"AAAUSDT","c":"1.2","P":"4.5","q":"30000000"}]')
    symbols = {row["symbol"] for row in api._tickers()}
    assert symbols == {"AAAUSDT", "BBBUSDT"}


def test_quiet_coin_with_a_signal_stays_on_the_list():
    api = _api()
    api.crypto_perps = lambda: {"AAAUSDT", "BBBUSDT"}
    api._tickers()
    api._note_ticker_stream('[{"s":"AAAUSDT","c":"1.2","P":"4.5","q":"30000000"}]')
    rows = api.top_movers(2, min_quote_volume=10_000_000)
    assert "BBBUSDT" in {row["symbol"] for row in rows}


def test_delisted_coin_leaves_on_the_slow_rest_refresh():
    api = _api()
    api._tickers()
    api._note_ticker_stream('[{"s":"BBBUSDT","c":"2","P":"-4","q":"30000000"}]')

    def only_aaa(path, params=None):
        api.calls += 1
        return [{"symbol": "AAAUSDT", "lastPrice": "1", "priceChangePercent": "3", "quoteVolume": "20000000"}]

    api._get = only_aaa
    api._ticker_base_at = time.time() - 31
    symbols = {row["symbol"] for row in api._tickers()}
    assert symbols == {"AAAUSDT"}


def test_reconnect_partial_message_does_not_drop_quiet_coins():
    api = _api()
    api._tickers()
    api._note_ticker_stream('[{"s":"AAAUSDT","c":"1.1","P":"3","q":"20000000"},{"s":"BBBUSDT","c":"2","P":"-4","q":"30000000"}]')
    # A reconnect starts a new socket. The next message is only the coins that moved.
    api._note_ticker_stream('[{"s":"AAAUSDT","c":"1.3","P":"5","q":"31000000"}]')
    rows = {row["symbol"]: row for row in api._tickers()}
    assert set(rows) == {"AAAUSDT", "BBBUSDT"}
    assert rows["AAAUSDT"]["lastPrice"] == "1.3"
    assert rows["BBBUSDT"]["lastPrice"] == "2"


def test_position_and_algo_reads_are_shared_for_one_second():
    client = BinanceSigned.__new__(BinanceSigned)
    client._read_lock = threading.Lock()
    client._positions_cache = None
    client._algo_cache = {}
    calls = {"positions": 0, "algo": 0}

    def fake_request(method, path, params=None, protect=False):
        if path.endswith("/positionRisk"):
            calls["positions"] += 1
            return [{"symbol": "AAAUSDT", "positionAmt": "2", "entryPrice": "1", "markPrice": "1"}]
        if path.endswith("/openAlgoOrders"):
            calls["algo"] += 1
            return [{"symbol": "AAAUSDT", "orderType": "STOP_MARKET"}]
        raise AssertionError(path)

    client._request = fake_request
    assert client.positions()[0]["positionAmt"] == "2"
    assert client.positions()[0]["symbol"] == "AAAUSDT"
    assert client.algo_orders("AAAUSDT")[0]["orderType"] == "STOP_MARKET"
    assert client.algo_orders("AAAUSDT")[0]["orderType"] == "STOP_MARKET"
    assert calls == {"positions": 1, "algo": 1}
    client._forget_reads("AAAUSDT")
    client.positions()
    client.algo_orders("AAAUSDT")
    assert calls == {"positions": 2, "algo": 2}
