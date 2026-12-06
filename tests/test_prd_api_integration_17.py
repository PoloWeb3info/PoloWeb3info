"""PRD §17 — API Integration (official Binance Spot REST + WebSocket)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.api_integration import (
    ACCOUNT_REST,
    EXECUTION_REST,
    MARKET_DATA_REST,
    OFFICIAL_DOCS,
    REALTIME_STREAMS,
    TRANSPORT_POLICY,
    ApiIntegrationEngine,
    RateLimiter,
    SpotApiClient,
    full_catalog,
)
from spot_ta_bot.modules.api_integration.client import SpotApiClient as ClientCls


def test_catalog_covers_required_capabilities() -> None:
    cat = full_catalog()
    assert cat["spot_only"] is True
    assert cat["official_docs"] == OFFICIAL_DOCS
    market_ids = {r["id"] for r in MARKET_DATA_REST}
    assert market_ids == {
        "exchange_information",
        "historical_klines",
        "ticker_24h",
        "order_book",
        "recent_trades",
        "best_bid_ask",
    }
    account_ids = {r["id"] for r in ACCOUNT_REST}
    assert account_ids == {
        "account_information",
        "balances",
        "commission_information",
        "open_orders",
        "order_status",
    }
    exec_ids = {r["id"] for r in EXECUTION_REST}
    assert exec_ids == {
        "new_order",
        "cancel_order",
        "query_order",
        "query_trades",
        "supported_protective_orders",
    }
    rt_ids = {r["id"] for r in REALTIME_STREAMS}
    assert rt_ids == {
        "market_websocket_streams",
        "user_data_stream",
        "account_balance_events",
        "order_execution_events",
    }
    assert "realtime_market_data" in TRANSPORT_POLICY["websocket_for"]
    assert "historical_requests" in TRANSPORT_POLICY["rest_for"]


def test_rate_limiter_blocks_realtime_rest_poll() -> None:
    lim = RateLimiter()
    blocked = lim.allow(
        endpoint_id="ticker_24h",
        usage="realtime_market_data",
        weight=2,
    )
    assert blocked["allowed"] is False
    assert "websocket" in blocked["reason"]


def test_rate_limiter_enforces_min_interval() -> None:
    lim = RateLimiter()
    first = lim.allow(
        endpoint_id="order_book",
        usage="initialization_and_reconciliation",
        weight=5,
    )
    assert first["allowed"] is True
    second = lim.allow(
        endpoint_id="order_book",
        usage="initialization_and_reconciliation",
        weight=5,
    )
    assert second["allowed"] is False
    assert second["reason"] == "min_interval_not_elapsed"


def test_client_coverage_all_required() -> None:
    client = SpotApiClient()
    cov = client.coverage()
    assert cov["all_required_covered"] is True
    assert all(cov["market_data"].values())
    assert all(cov["account"].values())
    assert all(cov["execution"].values())


def test_live_execution_gated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LIVE_TRADING_ENABLED", raising=False)
    monkeypatch.delenv("LEGAL_REQUIREMENTS_VERIFIED", raising=False)
    monkeypatch.delenv("PRD2_ALLOW_LIVE_UNLOCK", raising=False)
    client = SpotApiClient()
    out = client.new_order(
        {
            "symbol": "BTCUSDT",
            "side": "BUY",
            "type": "LIMIT",
            "quantity": "0.001",
            "price": "1",
            "timeInForce": "GTC",
        }
    )
    assert out["ok"] is False
    assert out["reason"] == "live_execution_blocked"
    protective = client.supported_protective_orders()
    assert protective["ok"] is True
    assert protective["placement_allowed"] is False


def test_engine_evaluate_uses_ws_not_rest_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    eng = ApiIntegrationEngine()
    called = {"ws": 0}

    def _ensure(symbol: str, on_message=None):  # noqa: ANN001
        called["ws"] += 1
        return {"ok": True, "status": {"connected": False, "running": True}}

    monkeypatch.setattr(eng.streams, "ensure_market_streams", _ensure)
    snap = eng.evaluate("BTC/USDT")
    assert snap["ok"] is True
    assert snap["section"] == "17_api_integration"
    assert called["ws"] == 1
    assert snap["coverage"]["rest"]["all_required_covered"] is True
    assert snap["coverage"]["realtime"]["all_required_covered"] is True


def test_user_data_stream_gated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LIVE_TRADING_ENABLED", raising=False)
    monkeypatch.delenv("LEGAL_REQUIREMENTS_VERIFIED", raising=False)
    eng = ApiIntegrationEngine()
    out = eng.streams.start_user_data_stream()
    assert out["ok"] is False
    assert out["reason"] == "user_data_stream_live_gated"


def test_admin_api_integration_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    (tmp_path / "status.json").write_text(
        '{"symbol":"BTC/USDT","trading_mode":"simulation"}',
        encoding="utf-8",
    )
    client = TestClient(app)
    headers = {"X-Admin-Password": "change-me"}
    r = client.get("/api/admin/api-integration/", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "17_api_integration"
    assert body["coverage"]["rest"]["all_required_covered"] is True
    assert "exchange_information" in {x["id"] for x in body["market_data"]}

    cat = client.get("/api/admin/api-integration/catalog", headers=headers).json()
    assert cat["official_docs"].startswith("https://github.com/binance/")

    cov = client.get("/api/admin/api-integration/coverage", headers=headers).json()
    assert cov["rest"]["all_required_covered"] is True

    exec_probe = client.get("/api/admin/api-integration/probe/execution", headers=headers).json()
    assert exec_probe["new_order_gate"]["reason"] == "live_execution_blocked"

    # Force=true bypasses interval for a public probe; may hit network — mock client method
    eng_mock = ApiIntegrationEngine()
    eng_mock.client.best_bid_ask = MagicMock(
        return_value={
            "ok": True,
            "endpoint_id": "best_bid_ask",
            "book_ticker": {"best_bid": 1.0, "best_ask": 1.1},
        }
    )

    from spot_ta_bot.admin.modules import api_integration as admin_mod

    monkeypatch.setattr(admin_mod, "_engine", lambda: eng_mock)
    probe = client.get(
        "/api/admin/api-integration/probe/market?endpoint=best_bid_ask&force=true",
        headers=headers,
    ).json()
    assert probe["result"]["ok"] is True


def test_public_client_has_trades_and_book_ticker() -> None:
    from spot_ta_bot.market_data.binance_public import BinancePublicClient

    assert hasattr(BinancePublicClient, "fetch_recent_trades")
    assert hasattr(BinancePublicClient, "fetch_book_ticker")
    assert ClientCls is SpotApiClient
