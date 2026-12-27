"""429 and 418 must pause new Binance requests, except protection of an open position."""

import time

import httpx

from trend_bot.ban_guard import BinancePaused, note_limit, pause_message, paused, reset
from trend_bot.binance import BinancePublic
from trend_bot.live import BinanceSigned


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
