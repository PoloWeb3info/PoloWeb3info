"""Step 8: dashboard auth, controls, websocket snapshot."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from futures_ai_bot.dashboard.app import SESSIONS, create_app
from futures_ai_bot.dashboard.auth import load_dashboard_password, password_matches
from futures_ai_bot.dashboard.hub import BotHub


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "test-admin-secret")
    SESSIONS._sessions = {}
    app = create_app()
    with TestClient(app) as c:
        yield c


def test_password_from_admin_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADMIN_PASSWORD", "same-as-old-bot")
    monkeypatch.delenv("CONTROL_PANEL_PASSWORD", raising=False)
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    assert load_dashboard_password() == "same-as-old-bot"
    assert password_matches("same-as-old-bot") is True
    assert password_matches("wrong") is False


def test_login_and_state(client: TestClient) -> None:
    bad = client.post("/api/login", json={"password": "nope"})
    assert bad.status_code == 401
    ok = client.post("/api/login", json={"password": "test-admin-secret"})
    assert ok.status_code == 200
    st = client.get("/api/state")
    assert st.status_code == 200
    body = st.json()
    assert body["type"] == "state"
    assert "controls" in body
    assert "chart" in body


def test_controls_start_amount_margin_leverage(client: TestClient) -> None:
    client.post("/api/login", json={"password": "test-admin-secret"})
    res = client.post(
        "/api/controls",
        json={
            "trading_enabled": True,
            "margin_per_trade_usdt": 5,
            "leverage": 8,
            "margin_type": "ISOLATED",
            "symbol": "ETHUSDT",
        },
    )
    assert res.status_code == 200
    c = res.json()["controls"]
    assert c["trading_enabled"] is True
    assert c["margin_per_trade_usdt"] == 5
    assert c["leverage"] == 8
    assert c["margin_type"] == "ISOLATED"
    assert c["symbol"] == "ETHUSDT"


def test_websocket_sends_state(client: TestClient) -> None:
    client.post("/api/login", json={"password": "test-admin-secret"})
    with client.websocket_connect("/ws") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "state"
        assert "last_price" in msg


def test_hub_place_trade_has_sl_tp() -> None:
    import asyncio

    hub = BotHub()
    hub.seed_candles()
    trade = asyncio.run(hub.place_paper_trade(side="BUY", score=88, structure="bos_cont"))
    assert trade["sl"] < trade["entry_price"]
    # Default: no fixed TP — hold until opposite signal
    assert trade.get("tp") is None
    assert trade.get("exit_mode") == "opposite_signal"
    assert trade.get("use_fixed_tp") is False
