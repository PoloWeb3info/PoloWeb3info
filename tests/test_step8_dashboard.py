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


def test_missing_password_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    monkeypatch.delenv("CONTROL_PANEL_PASSWORD", raising=False)
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    assert load_dashboard_password() is None
    assert password_matches("changeme") is False
    assert password_matches("") is False
    app = create_app()
    with TestClient(app) as c:
        res = c.post("/api/login", json={"password": "changeme"})
        assert res.status_code == 401
        assert c.get("/api/state").status_code == 401


def test_login_and_state(client: TestClient) -> None:
    bad = client.post("/api/login", json={"password": "nope"})
    assert bad.status_code == 401
    ok = client.post("/api/login", json={"password": "test-admin-secret"})
    assert ok.status_code == 200
    assert "token" not in ok.json()
    cookie = ok.headers.get("set-cookie", "")
    assert "fab_session=" in cookie
    assert "httponly" in cookie.lower()
    assert "samesite=lax" in cookie.lower()
    assert "secure" not in cookie.lower()
    sess = client.get("/api/session")
    assert sess.status_code == 200
    assert sess.json().get("authenticated") is True
    assert "token" not in sess.json()
    st = client.get("/api/state")
    assert st.status_code == 200
    body = st.json()
    assert body["type"] == "state"
    assert "controls" in body
    assert "chart" in body


def test_login_cookie_secure_on_https(client: TestClient) -> None:
    ok = client.post(
        "/api/login",
        json={"password": "test-admin-secret"},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert ok.status_code == 200
    cookie = ok.headers.get("set-cookie", "")
    assert "secure" in cookie.lower()
    assert "token" not in ok.json()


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


def test_websocket_rejects_query_token(client: TestClient) -> None:
    ok = client.post("/api/login", json={"password": "test-admin-secret"})
    token = ok.cookies.get("fab_session")
    assert token
    connected = False
    try:
        with TestClient(create_app()).websocket_connect(f"/ws?token={token}"):
            connected = True
    except Exception:
        connected = False
    assert connected is False
    connected = False
    try:
        with TestClient(create_app()).websocket_connect("/ws"):
            connected = True
    except Exception:
        connected = False
    assert connected is False


def test_hub_place_trade_has_sl_tp() -> None:
    import asyncio

    hub = BotHub()
    hub.seed_candles()
    # Seed Reg levels so Smart SL has usable structure (no extreme clamp)
    entry = float(hub.last_price or hub.candles[-1]["close"])
    hub.controls.symbol = "BTCUSDT"
    hub.analyses["BTCUSDT"] = {
        "regression": {
            "last_base": entry * 0.992,
            "last_upper": entry * 1.02,
            "last_lower": entry * 0.98,
        },
        "mark": entry,
    }
    trade = asyncio.run(hub.place_paper_trade(side="BUY", score=88, structure="bos_cont"))
    assert trade.get("ok") is not False
    assert trade["sl"] < trade["entry_price"]
    # Smart SL/TP (default): TP attached; risk capped; fixed-% flag off when smart on
    assert trade.get("tp") is not None
    assert trade["tp"] > trade["entry_price"]
    assert trade.get("use_smart_sl_tp") is True or trade.get("use_fixed_tp") is True
    if trade.get("use_smart_sl_tp"):
        assert trade.get("exit_mode") == "smart_sl_tp"
        assert float(trade.get("risk_usd") or 99) <= 0.5 + 1e-6


def test_symbol_change_clears_stale_candles() -> None:
    """Pair switch must not keep prior-pair OHLC under the new symbol."""
    import asyncio

    hub = BotHub()
    hub.seed_candles(n=40, start_price=100.0)
    hub.controls.symbol = "BTCUSDT"
    assert len(hub.candles) >= 10
    asyncio.run(hub.update_controls({"symbol": "ETHUSDT"}))
    assert hub.controls.symbol == "ETHUSDT"
    assert hub.candles == []


def test_controls_symbol_response_includes_chart(client: TestClient) -> None:
    client.post("/api/login", json={"password": "test-admin-secret"})
    res = client.post("/api/controls", json={"symbol": "ETHUSDT", "chart_source": "demo"})
    assert res.status_code == 200
    body = res.json()
    assert body["controls"]["symbol"] == "ETHUSDT"
    assert "chart" in body
    assert body["chart"]["symbol"] == "ETHUSDT"


def test_watchlist_refresh_does_not_auto_change_chart_symbol(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    from futures_ai_bot.universe import top100 as top100_mod

    hub = BotHub()
    hub.controls.symbol = "RAREPAIRUSDT"
    hub.controls.watchlist = ["BTCUSDT", "ETHUSDT"]
    hub._last_watchlist_refresh = 0.0

    def _fake_top100(**kwargs):  # noqa: ANN003
        return [
            {"symbol": s}
            for s in ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT"]
        ]

    monkeypatch.setattr(top100_mod, "fetch_top100_usdtm_symbols", _fake_top100)
    asyncio.run(hub.refresh_top_watchlist(force=True))
    assert hub.controls.symbol == "RAREPAIRUSDT"
    assert "BTCUSDT" in hub.controls.watchlist
