"""Step 7 acceptance: signed live adapter, algo SL verify, arming default OFF."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from futures_ai_bot.admin.live_arming import live_arming_status
from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.execution.live import LiveBroker
from futures_ai_bot.execution.reconcile import reconcile_symbol
from futures_ai_bot.market_data.binance_futures_signed import BinanceFuturesSignedClient
from futures_ai_bot.market_data.signed_http import sign_query
from futures_ai_bot.risk import AccountRiskState

FIXTURES = Path(__file__).parent / "fixtures"


def _fixture() -> dict[str, Any]:
    return json.loads((FIXTURES / "fapi_live_contract.json").read_text(encoding="utf-8"))


def _transport(fx: dict[str, Any], *, omit_sl_on_list: bool = False):
    calls: list[tuple[str, str]] = []

    def transport(method: str, path: str, params: dict[str, Any]) -> Any:
        calls.append((method, path))
        if path.endswith("/leverage"):
            return fx["leverage"]
        if path.endswith("/marginType"):
            return fx["marginType"]
        if path.endswith("/order"):
            return fx["marketOrder"]
        if path.endswith("/algoOrder"):
            otype = str(params.get("type") or "").upper()
            return fx["algoStop"] if otype == "STOP_MARKET" else fx["algoTp"]
        if path.endswith("/openAlgoOrders"):
            rows = list(fx["openAlgoOrders"])
            if omit_sl_on_list:
                rows = [r for r in rows if str(r.get("type")) != "STOP_MARKET"]
            return rows
        if path.endswith("/positionRisk"):
            return fx["positionRisk"]
        raise AssertionError(f"unexpected {method} {path}")

    transport.calls = calls  # type: ignore[attr-defined]
    return transport


def _armed_settings() -> FuturesSettings:
    s = replace(
        FuturesSettings(),
        trading_mode="live",
        futures_live_enabled=True,
        paper_limits_validated_for_live=True,
    )
    s.validate()
    return s


def test_sign_query_stable() -> None:
    q = sign_query("secret", {"symbol": "BTCUSDT", "timestamp": 1, "recvWindow": 5000})
    assert "signature=" in q
    assert "symbol=BTCUSDT" in q


def test_default_live_arming_is_off() -> None:
    status = live_arming_status(FuturesSettings())
    assert status["default_off"] is True
    assert status["live_armed"] is False
    assert status["deploy_unlocked"] is False
    loaded = load_settings()
    assert loaded.futures_live_enabled is False
    assert loaded.trading_mode == "paper"


def test_live_broker_blocked_when_not_armed() -> None:
    fx = _fixture()
    client = BinanceFuturesSignedClient(api_key="k", api_secret="s", transport=_transport(fx))
    broker = LiveBroker(
        settings=FuturesSettings(),  # paper default
        client=client,
        state=AccountRiskState(wallet_balance_usdt=100, available_balance_usdt=100, equity_usdt=100),
    )
    res = broker.open_entry(symbol="BTCUSDT", side="BUY", mark_price=50_000.0, quantity=0.0006)
    assert res["ok"] is False
    assert res["reason"] == "live_not_armed"


def test_live_open_places_market_and_algo_sl_verified() -> None:
    fx = _fixture()
    transport = _transport(fx)
    client = BinanceFuturesSignedClient(api_key="k", api_secret="s", transport=transport)
    broker = LiveBroker(
        settings=_armed_settings(),
        client=client,
        state=AccountRiskState(wallet_balance_usdt=100, available_balance_usdt=100, equity_usdt=100),
    )
    res = broker.open_entry(symbol="BTCUSDT", side="BUY", mark_price=50_000.0, quantity=0.0006, score=90)
    assert res["ok"] is True
    assert res["reason"] == "live_opened_protected"
    assert res["deploy"] is False
    paths = [p for _, p in transport.calls]  # type: ignore[attr-defined]
    assert "/fapi/v1/order" in paths
    assert "/fapi/v1/algoOrder" in paths
    assert "/fapi/v1/openAlgoOrders" in paths
    assert any(str(a.get("type")) == "STOP_MARKET" for a in res["open_algo_orders"])
    assert res["reconcile"]["ok"] is True


def test_missing_algo_sl_triggers_flatten_path() -> None:
    fx = _fixture()
    transport = _transport(fx, omit_sl_on_list=True)
    client = BinanceFuturesSignedClient(api_key="k", api_secret="s", transport=transport)
    broker = LiveBroker(
        settings=_armed_settings(),
        client=client,
        state=AccountRiskState(wallet_balance_usdt=100, available_balance_usdt=100, equity_usdt=100),
    )
    res = broker.open_entry(symbol="BTCUSDT", side="BUY", mark_price=50_000.0, quantity=0.0006)
    assert res["ok"] is False
    assert res["reason"] == "sl_not_visible_on_openAlgoOrders"
    assert "flatten" in res


def test_reconcile_detects_missing_sl() -> None:
    fx = _fixture()

    def transport(method: str, path: str, params: dict[str, Any]) -> Any:
        if path.endswith("/positionRisk"):
            return fx["positionRisk"]
        if path.endswith("/openAlgoOrders"):
            return []  # no protection
        raise AssertionError(path)

    client = BinanceFuturesSignedClient(api_key="k", api_secret="s", transport=transport)
    report = reconcile_symbol(client, "BTCUSDT", expect_open=True, require_algo_sl=True)
    assert report.ok is False
    assert "missing_algo_stop_loss" in report.issues
