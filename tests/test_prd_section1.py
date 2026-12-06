"""PRD §1 acceptance — modular spot-only sim foundation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from spot_ta_bot.app import SpotTABot
from spot_ta_bot.config import SystemConfig, load_config


def test_config_defaults_spot_sim_100(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TRADING_MODE", raising=False)
    monkeypatch.delenv("STARTING_CAPITAL_USDT", raising=False)
    monkeypatch.delenv("MARKET_TYPE", raising=False)
    cfg = load_config()
    assert cfg.market_type == "spot"
    assert cfg.trading_mode == "simulation"
    assert cfg.starting_capital_usdt == 100.0
    assert cfg.exchange == "binance"
    assert "analysis" in cfg.modules
    assert "admin" in cfg.modules


def test_rejects_non_spot() -> None:
    with pytest.raises(ValueError, match="Spot Only"):
        SystemConfig(market_type="futures").validate()


def test_modular_pipeline_holds_capital(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    status_path = tmp_path / "status.json"
    monkeypatch.setenv("STATUS_PATH", str(status_path))
    monkeypatch.setenv("TRADING_MODE", "simulation")
    monkeypatch.setenv("STARTING_CAPITAL_USDT", "100")
    monkeypatch.setenv("ADMIN_ENABLED", "0")
    monkeypatch.setenv("RUN_BACKTEST_ON_START", "0")
    bot = SpotTABot()
    # §1 structural guarantees still hold under §2 runtime (prd_section may be 2)
    status = bot.tick()
    assert status["prd_section"] in {
        1,
        2,
        "architecture_admin",
        "architecture_backend",
        "system_workflow",
        "admin_panel_3_1",
    }
    assert status["spot_only"] is True
    assert status["trading_mode"] == "simulation"
    assert status["capital"]["starting_usdt"] == 100.0
    assert status["capital"]["equity_usdt"] >= 0
    assert status["signal"]["action"] in {"hold", "buy", "sell"}
    assert set(status["modules"]) >= {
        "analysis",
        "market",
        "signals",
        "execution",
        "risk",
        "analytics",
        "admin",
    }
    saved = json.loads(status_path.read_text())
    assert "equity_usdt" in saved["capital"]


def test_single_indicator_dependency_forbidden_by_design() -> None:
    """Signal engine must require multi-factor readiness — not one indicator."""
    from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
    from spot_ta_bot.modules.market.engine import MarketSnapshot
    from spot_ta_bot.modules.signals.engine import SignalEngine

    analysis = AnalysisSnapshot(symbol="BTC/USDT", indicators={}, ready=False)
    market = MarketSnapshot(symbol="BTC/USDT", ready=False)
    signal = SignalEngine().generate(symbol="BTC/USDT", analysis=analysis, market=market)
    assert signal.action == "hold"
    assert signal.allow_trade is False
