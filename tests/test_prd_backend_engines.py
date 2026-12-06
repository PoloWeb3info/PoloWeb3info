"""PRD Architecture B — Backend Engine independent modules."""

from __future__ import annotations

from pathlib import Path

import pytest

from spot_ta_bot.app import SpotTABot
from spot_ta_bot.config import load_config
from spot_ta_bot.engines import BACKEND_ENGINES
from spot_ta_bot.engines.fee_engine import FeeCalculationEngine
from spot_ta_bot.engines.indicator_engine import TechnicalIndicatorEngine
from spot_ta_bot.engines.market_data_service import BinanceMarketDataService
from spot_ta_bot.engines.regression_engine import RegressionAnalysisEngine
from spot_ta_bot.engines.websocket_manager import WebSocketManager


EXPECTED = [
    "Binance Market Data Service",
    "WebSocket Manager",
    "Technical Indicator Engine",
    "Regression Analysis Engine",
    "Market Structure Engine",
    "Multi-Timeframe Analysis Engine",
    "Signal Generation Engine",
    "Strategy Engine",
    "Risk Management Engine",
    "Stop-Loss and Take-Profit Engine",
    "Fee Calculation Engine",
    "Order Management Engine",
    "Trade Monitoring Engine",
    "Portfolio and PnL Engine",
    "Paper Trading and Backtesting Modes Engine",
    "API Integration Engine",
    "Database Structure Engine",
    "Backend and API Design Engine",
    "Security and Failure Management Engine",
    "Admin Permissions Engine",
    "Development Phases Engine",
    "Final Acceptance Criteria Engine",
    "Important Development Instructions Engine",
]


def test_backend_engine_catalog_has_23() -> None:
    assert len(BACKEND_ENGINES) == 23
    assert [e["title"] for e in BACKEND_ENGINES] == EXPECTED


def test_fee_engine_round_trip() -> None:
    fees = FeeCalculationEngine().calc(100.0)
    assert fees["fee_usdt"] == pytest.approx(0.1)
    assert fees["round_trip_fee_usdt"] == pytest.approx(0.2)


def test_indicator_and_regression_engines() -> None:
    candles = []
    px = 100.0
    for i in range(120):
        px *= 1.0 + (((i % 11) - 5) * 0.0008)
        candles.append(
            {"ts": float(i), "open": px, "high": px * 1.001, "low": px * 0.999, "close": px, "volume": 10.0, "quote_volume": 10 * px}
        )
    ind = TechnicalIndicatorEngine().compute(candles)
    reg = RegressionAnalysisEngine().compute(candles)
    assert ind["ok"] is True
    assert reg["ok"] is True


def test_market_data_and_ws_status() -> None:
    md = BinanceMarketDataService().snapshot("BTC/USDT", limit=50)
    assert md["ok"] is True
    assert md["candle_count"] >= 20
    ws = WebSocketManager()
    st = ws.status()
    assert st["engine"] == "websocket_manager"
    assert st["connected"] is False


def test_bot_exposes_all_backend_engines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("TRADING_MODE", "simulation")
    monkeypatch.setenv("STARTING_CAPITAL_USDT", "100")
    monkeypatch.setenv("ADMIN_ENABLED", "0")
    monkeypatch.setenv("RUN_BACKTEST_ON_START", "0")
    bot = SpotTABot(load_config())
    status = bot.tick()
    assert status["prd_section"] in {"architecture_backend", "system_workflow", "admin_panel_3_1"}
    assert len(status["backend_engine_catalog"]) == 23
    runtime = status["backend_engines"]
    assert "multi_timeframe_engine" in runtime
    assert "api_integration_engine" in runtime
    assert "database_structure_engine" in runtime
    assert "backend_api_engine" in runtime
    assert "security_failure_engine" in runtime
    assert "admin_permissions_engine" in runtime
    assert "development_phases_engine" in runtime
    assert "acceptance_criteria_engine" in runtime
    assert "development_instructions_engine" in runtime
    for eng in BACKEND_ENGINES:
        assert eng["id"] in runtime
    assert status["websocket"]["engine"] == "websocket_manager"
    assert "fee_usdt" in status["fees"]
    assert status["trade_monitor"]["engine"] == "trade_monitor_engine"
    assert status["portfolio_pnl"]["engine"] == "portfolio_pnl_engine"
    bot.backend.websocket.stop()
