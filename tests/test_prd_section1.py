"""PRD §1 acceptance — modular futures foundation (spot live removed)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from spot_ta_bot.app import SpotTABot
from spot_ta_bot.config import SystemConfig, load_config


def test_config_defaults_futures_sim_100(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.delenv("TRADING_MODE", raising=False)
    monkeypatch.delenv("STARTING_CAPITAL_USDT", raising=False)
    monkeypatch.delenv("MARKET_TYPE", raising=False)
    cfg = load_config()
    assert cfg.market_type == "futures"
    assert cfg.trading_mode == "simulation"
    assert cfg.starting_capital_usdt == 100.0
    assert cfg.exchange == "binance"
    assert "analysis" in cfg.modules
    assert "admin" in cfg.modules


def test_rejects_spot_market_type() -> None:
    with pytest.raises(ValueError, match="Futures-only"):
        SystemConfig(market_type="spot").validate()


def test_modular_pipeline_holds_capital(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    status_path = tmp_path / "status.json"
    monkeypatch.setenv("STATUS_PATH", str(status_path))
    monkeypatch.setenv("TRADING_MODE", "simulation")
    monkeypatch.setenv("STARTING_CAPITAL_USDT", "100")
    monkeypatch.setenv("MARKET_TYPE", "futures")
    monkeypatch.setenv("ADMIN_ENABLED", "0")
    monkeypatch.setenv("RUN_BACKTEST_ON_START", "0")
    bot = SpotTABot()
    status = bot.tick()
    assert status["prd_section"] in {
        1,
        2,
        "architecture_admin",
        "architecture_backend",
        "system_workflow",
        "admin_panel_3_1",
    }
    assert status.get("market_type") == "futures"
    assert status.get("spot_only") is False
    capital = status.get("capital") or {}
    equity = capital.get("equity_usdt")
    if equity is None:
        equity = (status.get("portfolio") or {}).get("equity_usdt")
    assert equity == pytest.approx(100.0)
    assert status_path.exists()


def test_modules_are_swappable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("MARKET_TYPE", "futures")
    monkeypatch.setenv("ADMIN_ENABLED", "0")
    monkeypatch.setenv("RUN_BACKTEST_ON_START", "0")
    bot = SpotTABot()
    assert bot.backend is not None
    assert bot.execution is not None
    assert hasattr(bot, "cfg")
    assert bot.cfg.market_type == "futures"
