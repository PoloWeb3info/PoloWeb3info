"""Dashboard API key settings + extended controls."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from futures_ai_bot.dashboard.app import SESSIONS, create_app
from futures_ai_bot.dashboard import secrets_store


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("ADMIN_PASSWORD", "test-admin-secret")
    monkeypatch.setenv("FUTURES_SECRETS_DIR", str(tmp_path / "secrets"))
    monkeypatch.delenv("BINANCE_API_KEY", raising=False)
    monkeypatch.delenv("BINANCE_API_SECRET", raising=False)
    SESSIONS._sessions = {}
    app = create_app()
    with TestClient(app) as c:
        c.post("/api/login", json={"password": "test-admin-secret"})
        yield c


def test_api_keys_save_status_never_echoes_secret(client: TestClient, tmp_path: Path) -> None:
    before = client.get("/api/settings/api-keys").json()
    assert before["configured"] is False

    saved = client.post(
        "/api/settings/api-keys",
        json={"api_key": "abcd1234EFGH5678", "api_secret": "super-secret-value"},
    ).json()
    assert saved["configured"] is True
    assert "abcd" in saved["api_key_hint"]
    assert "5678" in saved["api_key_hint"]
    assert "super-secret-value" not in str(saved)

    raw = (tmp_path / "secrets" / "binance.env").read_text()
    assert "BINANCE_API_SECRET=super-secret-value" in raw
    assert (tmp_path / "secrets" / "binance.env").stat().st_mode & 0o777 == 0o600

    cleared = client.delete("/api/settings/api-keys").json()
    assert cleared["configured"] is False


def test_extended_controls_and_kill_switch(client: TestClient) -> None:
    res = client.post(
        "/api/controls",
        json={
            "interval": "5m",
            "stop_loss_pct": 1.2,
            "take_profit_pct": 2.0,
            "chart_source": "demo",
            "trigger_type": "LAST_PRICE",
            "kill_switch": True,
            "trading_enabled": True,
        },
    )
    assert res.status_code == 200
    c = res.json()["controls"]
    assert c["interval"] == "5m"
    assert c["stop_loss_pct"] == 1.2
    assert c["kill_switch"] is True
    assert c["trading_enabled"] is False  # kill blocks start


def test_secrets_store_roundtrip(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FUTURES_SECRETS_DIR", str(tmp_path / "sec"))
    monkeypatch.delenv("BINANCE_API_KEY", raising=False)
    monkeypatch.delenv("BINANCE_API_SECRET", raising=False)
    st = secrets_store.save_api_credentials("KEY12345678", "SECRET999")
    assert st.configured
    k, s = secrets_store.load_api_credentials()
    assert k == "KEY12345678"
    assert s == "SECRET999"
    secrets_store.clear_api_credentials()
    k2, s2 = secrets_store.load_api_credentials()
    assert k2 == "" and s2 == ""


def test_hub_snapshot_includes_market_and_api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FUTURES_SECRETS_DIR", str(tmp_path / "sec"))
    from futures_ai_bot.dashboard.hub import BotHub

    hub = BotHub()
    hub.seed_candles()
    snap = hub.snapshot()
    assert "api_keys" in snap
    assert "market" in snap
    assert "safety" in snap
    assert snap["safety"]["withdrawals_must_stay_off"] is True
