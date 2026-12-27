"""429 and 418 must pause new Binance requests, except protection of an open position."""

import time

import httpx

from trend_bot.ban_guard import BinancePaused, note_limit, pause_message, pause_until, paused, reset
from trend_bot.binance import BinancePublic
from trend_bot.live import BinanceSigned, LiveBook


def setup_function():
    reset()


def teardown_function():
    reset()


class FakeResponse:
    def __init__(self, status, payload=None, headers=None, text=""):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}
        self.text = text or str(self._payload)
        self.request = httpx.Request("GET", "https://fapi.binance.com/fapi/v1/time")

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("bad", request=self.request, response=self)


def test_banned_until_pauses_later_public_reads():
    client = BinancePublic()
    calls = {"n": 0}

    def fake_get(url, params=None):
        calls["n"] += 1
        until = int((time.time() + 120) * 1000)
        return FakeResponse(418, text=f"Way too many requests; IP banned until {until}.", headers={})

    client._client.get = fake_get
    try:
        client._get("/fapi/v1/time", tries=1)
    except httpx.HTTPStatusError:
        pass
    assert paused()
    assert "Asia/Dhaka" in pause_message()
    try:
        client._get("/fapi/v1/ticker/24hr", tries=1)
        raised = False
    except BinancePaused:
        raised = True
    assert raised
    assert calls["n"] == 1


def test_retry_after_is_honoured_and_429_is_not_retried():
    client = BinancePublic()
    calls = {"n": 0}

    def fake_get(url, params=None):
        calls["n"] += 1
        return FakeResponse(429, text="Too many requests", headers={"Retry-After": "90"})

    client._client.get = fake_get
    try:
        client._get("/fapi/v1/klines", tries=4)
    except httpx.HTTPStatusError:
        pass
    assert calls["n"] == 1
    assert paused()
    assert pause_message().endswith("(429)")


def test_stop_request_still_sends_while_paused():
    reset()
    note_limit(418, {}, f"banned until {int((time.time() + 60) * 1000)}")
    client = BinanceSigned("key", "secret")
    sent = []

    def fake_post(url, params=None, headers=None):
        sent.append(params)
        return FakeResponse(200, payload={"ok": True})

    client._client.post = fake_post
    client.close_protect("ETHUSDT", "SELL", "100", "STOP_MARKET")
    assert sent and sent[0]["type"] == "STOP_MARKET"
    try:
        client.account()
        blocked = False
    except BinancePaused:
        blocked = True
    assert blocked


def _paused_client():
    reset()
    note_limit(418, {}, f"banned until {int((time.time() + 60) * 1000)}")
    client = BinanceSigned("key", "secret")
    sent = []

    def fake_post(url, params=None, headers=None):
        sent.append(("POST", url, params))
        return FakeResponse(200, payload={"ok": True})

    def fake_delete(url, params=None, headers=None):
        sent.append(("DELETE", url, params))
        return FakeResponse(200, payload={"ok": True})

    client._client.post = fake_post
    client._client.delete = fake_delete
    return client, sent


def test_target_and_close_still_send_while_paused():
    client, sent = _paused_client()
    client.close_protect("ETHUSDT", "SELL", "120", "TAKE_PROFIT_MARKET")
    client.market_order("ETHUSDT", "SELL", "1", reduce_only=True)
    client.cancel_all("ETHUSDT")
    kinds = [row[2].get("type") for row in sent if row[0] == "POST"]
    assert "TAKE_PROFIT_MARKET" in kinds
    assert "MARKET" in kinds
    assert any(row[0] == "DELETE" for row in sent)
    try:
        client.market_order("ETHUSDT", "BUY", "1", reduce_only=False)
        blocked = False
    except BinancePaused:
        blocked = True
    assert blocked


def test_pause_ends_at_its_end_time():
    reset()
    start = 1_000_000.0
    note_limit(429, {"Retry-After": "30"}, "Too many requests", now=start)
    until = pause_until()
    assert until == start + 30
    assert paused(now=until - 0.001)
    assert not paused(now=until)
    assert pause_message(now=until) == ""
    client = BinancePublic()
    calls = {"n": 0}

    def fake_get(url, params=None):
        calls["n"] += 1
        return FakeResponse(200, payload={"serverTime": 1})

    client._client.get = fake_get
    assert client._get("/fapi/v1/time", tries=1)["serverTime"] == 1
    assert calls["n"] == 1


def test_paused_sync_still_repairs_a_missing_stop(tmp_path):
    class RepairClient:
        def __init__(self):
            self.protect = []
            self.orders = []

        def positions(self):
            return [{"symbol": "BTCUSDT", "positionAmt": 0.2, "entryPrice": 100.0, "markPrice": 100.0}]

        def algo_orders(self, symbol):
            return list(self.orders)

        def close_protect(self, symbol, side, price, kind):
            self.protect.append({"kind": kind, "price": price})
            self.orders.append({"orderType": kind})
            return {"ok": True}

        def account(self):
            raise AssertionError("wallet read must wait while paused")

    reset()
    note_limit(418, {}, f"banned until {int((time.time() + 60) * 1000)}")
    client = RepairClient()
    book = LiveBook(tmp_path / "live.json", leverage=10, margin_usdt=3, max_open=8)
    book.client = client
    book.state["open"] = [{
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry": 100.0,
        "stop": 99.0,
        "take": 104.0,
        "qty": 0.2,
        "stop_missing": True,
        "take_missing": True,
    }]
    book.sync()
    assert [row["kind"] for row in client.protect] == ["STOP_MARKET", "TAKE_PROFIT_MARKET"]
    assert "stop_missing" not in book.state["open"][0]
    assert "take_missing" not in book.state["open"][0]
