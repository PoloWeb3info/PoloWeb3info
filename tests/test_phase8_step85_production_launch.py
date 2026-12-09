"""Step 8.5 — Production Launch sequence + $300 conservative profile."""

from pathlib import Path

from ai_futures_pro import __version__
from ai_futures_pro.launch.production import (
    CONSERVATIVE_300,
    LAUNCH_STAGES,
    ProductionLaunch,
    correlation_family,
)
from ai_futures_pro.risk.control_center import RiskControlCenter


def test_version_at_least_084():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 8, 4]


def test_launch_stages_order():
    assert list(LAUNCH_STAGES) == [
        "development",
        "backtesting",
        "paper_trading",
        "live_pilot",
        "production",
    ]


def test_conservative_300_table():
    cfg = CONSERVATIVE_300
    assert cfg["total_capital_usdt"] == 300.0
    assert cfg["risk_per_trade_pct"] == 0.5
    assert cfg["maximum_risk_per_trade_usdt"] == 1.5
    assert cfg["maximum_daily_loss_pct"] == 2.0
    assert cfg["maximum_daily_loss_usdt"] == 6.0
    assert cfg["maximum_open_positions"] == 2
    assert cfg["maximum_leverage"] == 3.0
    assert cfg["maximum_coins_watched"] == 10
    assert cfg["martingale"] is False
    assert cfg["unlimited_averaging"] is False
    assert cfg["live_trading_initially"] is False
    assert cfg["profitability_promised"] is False


def test_live_pilot_blocked_without_user_yes(tmp_path: Path):
    launch = ProductionLaunch(data_dir=tmp_path, paper_mode=True, trading_enabled=False)
    assert launch.stage == "paper_trading"
    blocked = launch.advance_stage("live_pilot")
    assert blocked["ok"] is False
    assert blocked["error"] == "live_stage_requires_user_yes"
    assert launch.stage == "paper_trading"


def test_correlated_combined_risk(tmp_path: Path):
    launch = ProductionLaunch(data_dir=tmp_path)
    assert correlation_family("BTCUSDT") == "btc_beta"
    assert correlation_family("ETHUSDT") == "eth_beta"
    # One BTC position already using 0.5% risk; second BTC candidate at 0.5% → 1.0 vs budget 0.75 → block
    gate = launch.combined_correlated_risk(
        open_positions=[{"symbol": "BTCUSDT", "qty": 0.01}],
        candidate_symbol="BTCUSDT",
        candidate_risk_usdt=1.5,
        capital=300.0,
    )
    assert gate["ok"] is False
    assert gate["error"] == "correlated_combined_risk_exceeded"

    ok = launch.combined_correlated_risk(
        open_positions=[{"symbol": "ETHUSDT"}],
        candidate_symbol="BTCUSDT",
        candidate_risk_usdt=1.5,
        capital=300.0,
    )
    assert ok["ok"] is True


def test_daily_loss_blocks_new_trades(tmp_path: Path):
    launch = ProductionLaunch(data_dir=tmp_path, paper_mode=True)
    g = launch.trade_gate(daily_loss_ok=False, capital=300.0, enabled_strategies=3)
    assert g["allowed"] is False
    assert "daily_loss_limit_hit" in g["reasons"]


def test_seed_conservative_risk_once(tmp_path: Path):
    rc = RiskControlCenter(data_dir=tmp_path)
    launch = ProductionLaunch(data_dir=tmp_path)
    first = launch.apply_to_risk_center(rc, capital=300.0)
    assert first["ok"] is True and first.get("skipped") is not True
    assert rc.limits["maximum_leverage"] == 3.0
    assert rc.limits["maximum_open_positions"] == 2
    second = launch.apply_to_risk_center(rc, capital=300.0)
    assert second.get("skipped") is True
