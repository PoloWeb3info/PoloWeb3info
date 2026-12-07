"""Step 2 acceptance: strict Top 100 universe + kline helpers."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from futures_ai_bot.config.settings import FuturesSettings
from futures_ai_bot.market_data.binance_futures_public import (
    BinanceFuturesPublicClient,
    parse_kline_rows,
)
from futures_ai_bot.market_data.klines import fetch_mtf_klines
from futures_ai_bot.universe.symbols import is_excluded_symbol
from futures_ai_bot.universe.top100 import check_symbol_in_top100, fetch_top100_usdtm_symbols

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith(("MARKET_", "TRADE_", "TRADING_", "FUTURES_", "SIGNAL_", "MODE")):
            monkeypatch.delenv(key, raising=False)


def _load_json(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _fixture_client() -> BinanceFuturesPublicClient:
    exchange_info = _load_json("exchange_info_sample.json")
    tickers = _load_json("ticker_24hr_sample.json")
    # two closed + one "open" candle for drop_unclosed tests
    kline_rows = [
        [1, "1", "2", "0.5", "1.5", "100", 2],
        [3, "1.5", "2.5", "1.0", "2.0", "120", 4],
        [5, "2.0", "3.0", "1.5", "2.5", "140", 6],
    ]

    def json_get(url: str) -> Any:
        path = urlparse(url).path
        if path.endswith("/exchangeInfo"):
            return exchange_info
        if path.endswith("/ticker/24hr"):
            return tickers
        if path.endswith("/klines"):
            qs = parse_qs(urlparse(url).query)
            assert qs.get("symbol", [""])[0]
            assert qs.get("interval", [""])[0] in {"15m", "30m", "1h", "5m"}
            return kline_rows
        raise AssertionError(f"unexpected url: {url}")

    return BinanceFuturesPublicClient(json_get=json_get)


def test_stables_and_delivery_excluded() -> None:
    assert is_excluded_symbol("USDCUSDT") is True
    assert is_excluded_symbol("EURUSDT") is True
    assert is_excluded_symbol("BTCUSDT_250328") is True
    assert is_excluded_symbol("BTCUSDT") is False


def test_top100_size_cap_and_ranking() -> None:
    settings = FuturesSettings(universe_size=100, min_quote_volume_24h=1_000_000.0)
    rows = fetch_top100_usdtm_symbols(settings=settings, client=_fixture_client())
    assert len(rows) <= 100
    # ADA below volume floor; stables/delivery/BREAK excluded → 5 names
    assert [r["symbol"] for r in rows] == [
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
        "XRPUSDT",
        "DOGEUSDT",
    ]
    assert rows[0]["rank"] == 1
    assert rows[-1]["rank"] == 5
    assert all(r["quote_volume_24h"] >= 1_000_000 for r in rows)
    assert "USDCUSDT" not in {r["symbol"] for r in rows}
    assert "ADAUSDT" not in {r["symbol"] for r in rows}


def test_universe_size_env_trim() -> None:
    settings = FuturesSettings(universe_size=3, min_quote_volume_24h=1_000_000.0)
    rows = fetch_top100_usdtm_symbols(settings=settings, client=_fixture_client())
    assert len(rows) == 3
    assert [r["symbol"] for r in rows] == ["BTCUSDT", "ETHUSDT", "SOLUSDT"]


def test_strict_gate_rejects_outside_top_n() -> None:
    settings = FuturesSettings(universe_size=3, min_quote_volume_24h=1_000_000.0)
    client = _fixture_client()
    universe = fetch_top100_usdtm_symbols(settings=settings, client=client)
    ok = check_symbol_in_top100("BTCUSDT", settings=settings, universe=universe)
    assert ok["ok"] is True
    assert ok["reason"] == "in_top100_universe"

    # DOGE is tradable perp in fixtures but outside Top-3 slice → hard reject
    bad = check_symbol_in_top100("DOGEUSDT", settings=settings, universe=universe)
    assert bad["ok"] is False
    assert bad["reason"] == "not_in_top100_universe"
    assert bad.get("soft") is False


def test_strict_gate_no_soft_bypass_for_unknown_perp() -> None:
    settings = FuturesSettings(universe_size=100, min_quote_volume_24h=1_000_000.0)
    universe = fetch_top100_usdtm_symbols(settings=settings, client=_fixture_client())
    # Not in exchange sample as TRADING perp in ranked set
    res = check_symbol_in_top100("PEPEUSDT", settings=settings, universe=universe)
    assert res["ok"] is False
    assert res["reason"] == "not_in_top100_universe"


def test_universe_fetch_failure_rejects() -> None:
    def boom(_url: str) -> Any:
        raise RuntimeError("network_down")

    client = BinanceFuturesPublicClient(json_get=boom)
    res = check_symbol_in_top100("BTCUSDT", settings=FuturesSettings(), client=client)
    assert res["ok"] is False
    assert res["reason"] == "universe_fetch_failed"


def test_parse_and_fetch_mtf_klines_drop_unclosed() -> None:
    parsed = parse_kline_rows(
        [
            [1, "1", "2", "0.5", "1.5", "100", 2],
            [3, "1.5", "2.5", "1.0", "2.0", "120", 4],
            ["bad"],
        ]
    )
    assert len(parsed) == 2
    assert parsed[1]["close"] == 2.0

    settings = FuturesSettings(direction_timeframe="30m", confirmation_timeframe="15m")
    pack = fetch_mtf_klines("BTC/USDT", settings=settings, client=_fixture_client(), limit=3)
    assert pack["symbol"] == "BTCUSDT"
    assert pack["direction_timeframe"] == "30m"
    assert pack["confirmation_timeframe"] == "15m"
    # fixture returns 3 rows; drop last unclosed → 2
    assert pack["direction_count"] == 2
    assert pack["confirmation_count"] == 2
