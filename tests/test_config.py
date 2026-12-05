"""Config loading tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from binance_spot_grid.config import load_config


def test_load_defaults(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PAPER", raising=False)
    monkeypatch.delenv("BINANCE_API_KEY", raising=False)
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        "symbol: ETH/USDT\npaper: true\ngrid:\n  lower_price: 2000\n"
        "  upper_price: 4000\n  levels: 5\n  order_size: 0.01\n"
        "risk:\n  max_position: 0.1\n",
        encoding="utf-8",
    )
    cfg = load_config(config_path=cfg_path)
    assert cfg.symbol == "ETH/USDT"
    assert cfg.paper is True
    assert cfg.grid.levels == 5


def test_env_overrides_yaml(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        "symbol: BTC/USDT\npaper: true\ngrid:\n  lower_price: 90000\n"
        "  upper_price: 110000\n  levels: 10\n  order_size: 0.0001\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("SYMBOL", "SOL/USDT")
    monkeypatch.setenv("GRID_LEVELS", "8")
    monkeypatch.setenv("PAPER", "true")
    cfg = load_config(config_path=cfg_path)
    assert cfg.symbol == "SOL/USDT"
    assert cfg.grid.levels == 8


def test_live_requires_keys(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PAPER", "false")
    monkeypatch.delenv("BINANCE_API_KEY", raising=False)
    monkeypatch.delenv("BINANCE_API_SECRET", raising=False)
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        "paper: false\ngrid:\n  lower_price: 1\n  upper_price: 2\n"
        "  levels: 2\n  order_size: 0.001\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="BINANCE_API"):
        load_config(config_path=cfg_path)


def test_volume_gen_strategy_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        "paper: true\ngrid:\n  lower_price: 1\n  upper_price: 2\n"
        "  levels: 2\n  order_size: 0.001\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PAPER", "true")
    monkeypatch.setenv("VOLUME_GEN", "true")
    monkeypatch.setenv("VOLUME_GEN_MAX_SPREAD_PCT", "0.001")
    monkeypatch.setenv("MARKET_SOURCE", "spot")
    cfg = load_config(config_path=cfg_path)
    assert cfg.strategy == "volume_gen"
    assert cfg.volume_gen.enabled is True
    assert cfg.volume_gen.max_spread_pct == 0.001
