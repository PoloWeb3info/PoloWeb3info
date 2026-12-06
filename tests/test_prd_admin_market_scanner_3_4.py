"""PRD Admin Panel §3.4 — Market Scanner."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules import market_scanner as scanner


@pytest.fixture()
def scan_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("MARKET_SCANNER_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_default_watchlist(scan_env: Path) -> None:
    cfg = scanner.load_config()
    assert cfg.watchlist == ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]


def test_add_remove_symbol(scan_env: Path) -> None:
    scanner.add_symbol("ADA/USDT")
    assert "ADAUSDT" in scanner.load_config().watchlist
    scanner.remove_symbol("ADAUSDT")
    assert "ADAUSDT" not in scanner.load_config().watchlist


def test_rejects_non_usdt(scan_env: Path) -> None:
    with pytest.raises(ValueError):
        scanner.add_symbol("BTCBUSD")


def test_missing_exchange_info_not_tradable(scan_env: Path) -> None:
    row = {
        "tradable": False,
        "market_status": "NOT_FOUND",
        "quote_volume_24h": 1e9,
        "trading_volume_24h": 1e6,
        "change_24h_pct": 1.0,
        "spread_pct": 0.01,
        "volatility_pct": 1.0,
        "atr": 1.0,
        "order_book_depth_quote": 1e5,
        "liquidity_quote": 1e5,
    }
    ok, reasons = scanner._passes_filters(row, scanner.ScannerFilters())
    assert ok is False
    assert "not_tradable" in reasons


def test_api_watchlist_and_ui(scan_env: Path) -> None:
    client = TestClient(app)
    body = client.get("/api/admin/market-scanner/", headers={"X-Admin-Password": "change-me"}).json()
    assert body["section"] == "3.4_market_scanner"
    assert body["watchlist"] == scanner.DEFAULT_WATCHLIST
    assert "current_price" in body["display_columns"]
    assert "signal_score" in body["display_columns"]
    html = client.get("/").text
    assert "Market Scanner" in html
    assert "BTCUSDT" in html or "Binance Spot USDT Watchlist" in html


def test_live_scan_uses_exchange_info(scan_env: Path) -> None:
    payload = scanner.scan_markets()
    assert payload.get("rows")
    assert payload.get("note")
    for row in payload["rows"]:
        assert "tradable" in row
        assert "market_status" in row
        assert "exchange_filters" in row or row.get("error")
        # Never assume: missing info must be non-tradable
        if row.get("market_status") == "NOT_FOUND":
            assert row.get("tradable") is False
    # Default majors should be found & tradable on Binance spot
    btc = next((r for r in payload["rows"] if r.get("symbol_raw") == "BTCUSDT"), None)
    assert btc is not None
    assert btc["tradable"] is True
    assert btc["market_status"] == "TRADING"
    assert "current_price" in btc
    assert "rsi" in btc
    assert "ema_trend" in btc
    assert "regression_trend" in btc
    assert "signal_score" in btc
    assert "strategy_status" in btc
