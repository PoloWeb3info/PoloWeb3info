"""PRD §14 — Paper Trading and Backtesting (three modes + testing gates)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.trading_modes import (
    TRADING_MODES,
    TradingModesConfig,
    TradingModesEngine,
    run_historical_backtest,
)
from spot_ta_bot.workflow import WORKFLOW_STAGES


def _candles(n: int = 400, *, crash: bool = False, low_vol: bool = False) -> list[dict[str, float]]:
    out: list[dict[str, float]] = []
    px = 100.0
    for i in range(n):
        if crash and i == n // 2:
            px *= 0.80  # 20% crash
        drift = 0.0005 if i % 17 else -0.0003
        px = max(1.0, px * (1.0 + drift))
        vol = 10.0 if not (low_vol and i > n - 30) else 0.5
        out.append(
            {
                "open": px,
                "high": px * 1.002,
                "low": px * 0.998,
                "close": px,
                "volume": vol,
                "open_time": 1_700_000_000_000 + i * 300_000,
            }
        )
    return out


def test_three_modes_catalog() -> None:
    assert len(TRADING_MODES) == 3
    assert TRADING_MODES[0]["id"] == "historical_backtesting"
    assert TRADING_MODES[1]["id"] == "live_market_paper_trading"
    assert TRADING_MODES[2]["id"] == "live_trading"
    assert "out_of_sample_testing" in TRADING_MODES[0]["features"]
    assert "never_enabled_automatically_after_restart" in TRADING_MODES[2]["features"]


def test_trading_modes_stage_in_workflow() -> None:
    assert "trading_modes" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("trading_modes") < WORKFLOW_STAGES.index("admin_dashboard")


def test_mode_resolution_and_live_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LIVE_TRADING_ENABLED", raising=False)
    monkeypatch.delenv("LEGAL_REQUIREMENTS_VERIFIED", raising=False)
    monkeypatch.delenv("PRD2_ALLOW_LIVE_UNLOCK", raising=False)
    eng = TradingModesEngine(TradingModesConfig())
    m1 = eng.resolve_mode("backtest")
    m2 = eng.resolve_mode("paper")
    m3 = eng.resolve_mode("live")
    assert m1["mode"] == "1" and m1["allowed"] is True
    assert m2["mode"] == "2" and m2["live_orders"] is False
    assert m3["mode"] == "3" and m3["allowed"] is False
    assert m3["live_orders"] is False
    gate = eng.evaluate_live_gate()
    assert gate["disabled_by_default"] is True
    assert gate["never_auto_enable_after_restart"] is True


def test_historical_backtest_oos_and_anti_overfit() -> None:
    candles = _candles(500, crash=True, low_vol=True)
    result = run_historical_backtest(candles, symbol="BTC/USDT", starting_capital=100.0)
    assert result["ok"] is True
    assert result["mode"] == "1"
    assert result["out_of_sample"] is True
    assert result["oos"] is not None
    assert result["walk_forward"] is not None
    assert result["anti_overfit_ok"] is True
    assert result["reported_on_insample_only"] is False
    assert result["performance_reported_on"] == "out_of_sample"
    assert "assumptions" in (result.get("oos") or {})
    assumptions = result["oos"]["assumptions"]
    assert assumptions["slippage_bps"] > 0
    assert assumptions["partial_fill_fraction"] > 0
    assert assumptions["regression_channel_reconstruction"] is True


def test_short_history_oos_uses_warmup() -> None:
    """Even ~140 bars should produce OOS metrics via IS warm-up (not fail OOS)."""
    candles = _candles(140, crash=True)
    result = run_historical_backtest(candles, symbol="BTC/USDT", starting_capital=100.0)
    assert result["ok"] is True
    assert result["out_of_sample"] is True
    assert result["oos"] is not None
    assert result["oos"].get("ok") is True
    assert result["performance_reported_on"] == "out_of_sample"


def test_forbidden_insample_optimization_report() -> None:
    candles = _candles(200)
    bad = run_historical_backtest(
        candles,
        optimize_on_full_then_report=True,
    )
    assert bad["ok"] is False
    assert bad["reason"] == "forbidden_insample_optimization_report"
    assert bad["anti_overfit_ok"] is False


def test_testing_progress_structure() -> None:
    eng = TradingModesEngine()
    progress = eng.testing_progress(
        last_backtest={
            "history_months": 8.0,
            "out_of_sample": True,
            "walk_forward": {"folds": []},
            "round_trips": 50,
            "stress_regimes_tested": ["crash", "low_volume", "high_volatility"],
            "anti_overfit_ok": True,
        }
    )
    ids = {c["id"] for c in progress["checks"]}
    assert "historical_data_months" in ids
    assert "simulated_trade_observations" in ids
    assert "paper_trading_days" in ids
    assert "no_in_sample_optimization_report" in ids
    hard = next(c for c in progress["checks"] if c["id"] == "no_in_sample_optimization_report")
    assert hard["hard_rule"] is True
    assert hard["met"] is True


def test_admin_trading_modes_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    client = TestClient(app)
    headers = {"X-Admin-Password": "change-me"}
    r = client.get("/api/admin/trading-modes/", headers=headers)
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["prd_section"] == 14
    assert len(data["modes"]) == 3
    assert data["resolved"]["mode"] in {"1", "2", "3"}
    assert data["live_gate"]["disabled_by_default"] is True

    cat = client.get("/api/admin/trading-modes/catalog", headers=headers)
    assert cat.status_code == 200
    assert cat.json()["hard_rules"]["never_auto_enable_live_after_restart"] is True

    paper = client.get("/api/admin/paper-trading/", headers=headers)
    assert paper.status_code == 200
    assert paper.json()["mode"] == "2"

    bt = client.get("/api/admin/backtesting/", headers=headers)
    assert bt.status_code == 200
    assert bt.json()["mode"] == "1"
