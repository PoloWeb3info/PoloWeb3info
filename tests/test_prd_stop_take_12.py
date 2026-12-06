"""PRD §12 — Stop-Loss and Take-Profit Engine."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.execution.engine import ExecutionEngine, OpenPosition
from spot_ta_bot.modules.stop_take import (
    STOP_LOSS_MODES,
    TAKE_PROFIT_FEATURES,
    PaperRiskLimits,
    StopTakeConfig,
    evaluate_paper_risk_gates,
    manage_open_stops,
    plan_stop_take,
)
from spot_ta_bot.workflow import WORKFLOW_STAGES


def test_workflow_includes_stop_take_stage() -> None:
    assert "stop_take_engine" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("stop_take_engine") > WORKFLOW_STAGES.index("protection_and_exit")
    assert WORKFLOW_STAGES.index("stop_take_engine") < WORKFLOW_STAGES.index("trade_monitoring")


def test_supported_modes_catalog() -> None:
    assert "fixed_percentage" in STOP_LOSS_MODES
    assert "atr_based" in STOP_LOSS_MODES
    assert "swing_low_based" in STOP_LOSS_MODES
    assert "regression_structure_based" in STOP_LOSS_MODES
    assert "fixed_risk_reward_target" in TAKE_PROFIT_FEATURES
    assert "partial_take_profit" in TAKE_PROFIT_FEATURES
    assert "trailing_stop" in TAKE_PROFIT_FEATURES
    assert "break_even_stop" in TAKE_PROFIT_FEATURES


def test_fixed_percentage_and_rr_plan() -> None:
    plan = plan_stop_take(entry_price=100.0, cfg=StopTakeConfig(fixed_stop_pct=1.0, risk_reward_ratio=1.5))
    assert plan.ok is True
    assert abs(plan.stop_loss_price - 99.0) < 1e-9
    assert abs(plan.take_profit_price - 101.5) < 1e-9
    assert plan.use_oco is True
    assert plan.as_dict()["never_open_short"] is True


def test_atr_based_stop() -> None:
    plan = plan_stop_take(
        entry_price=100.0,
        cfg=StopTakeConfig(stop_mode="atr_based", atr_multiplier=2.0, risk_reward_ratio=2.0),
        atr=1.0,
    )
    assert abs(plan.stop_loss_price - 98.0) < 1e-9
    assert abs(plan.take_profit_price - 104.0) < 1e-9


def test_swing_low_and_regression_stops() -> None:
    swing = plan_stop_take(
        entry_price=100.0,
        cfg=StopTakeConfig(stop_mode="swing_low_based", swing_buffer_pct=0.0),
        market_structure={"swing_low": [{"kind": "swing_low", "price": 97.5}]},
    )
    assert abs(swing.stop_loss_price - 97.5) < 1e-9

    reg = plan_stop_take(
        entry_price=100.0,
        cfg=StopTakeConfig(stop_mode="regression_structure_based", regression_buffer_pct=0.0),
        regression={"channel": {"lower": 96.0}},
    )
    assert abs(reg.stop_loss_price - 96.0) < 1e-9


def test_paper_risk_limits_and_consecutive_losses() -> None:
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    exe.portfolio.fills = [
        {"side": "sell", "pnl": -1.2, "ts": 1_000.0},
        {"side": "sell", "pnl": -1.1, "ts": 1_100.0},
        {"side": "sell", "pnl": -1.0, "ts": 1_200.0},
    ]
    gates = evaluate_paper_risk_gates(
        portfolio=exe.portfolio,
        limits=PaperRiskLimits(max_consecutive_losses=3, max_daily_loss_pct=50.0, max_weekly_loss_pct=50.0),
        now=1_200.0,
    )
    assert gates["allow_new_entry"] is False
    assert "max_consecutive_losses" in gates["failed"]
    assert gates["limits"]["validated_for_live"] is False
    assert gates["never_open_short"] is True


def test_break_even_and_trailing_and_partial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    exe.portfolio.position = OpenPosition(
        symbol="BTC/USDT",
        qty=1.0,
        entry_px=100.0,
        stop_px=99.0,
        take_px=103.0,
        opened_at=0.0,
        size_usdt=100.0,
    )
    plan = plan_stop_take(entry_price=100.0, cfg=StopTakeConfig(fixed_stop_pct=1.0, risk_reward_ratio=3.0))
    exe.portfolio.position.protection_meta = {"plan": plan.as_dict()}

    # Move to BE activation (1R = 101)
    mgmt = manage_open_stops(execution=exe, plan=plan, mark_price=101.2)
    assert "break_even_stop_armed" in mgmt["actions"] or exe.portfolio.position.stop_px >= 100.0

    # Trailing further up
    mgmt2 = manage_open_stops(execution=exe, plan=plan, mark_price=102.0)
    assert mgmt2["ok"] is True
    assert exe.portfolio.position is not None
    assert exe.portfolio.position.stop_px >= 100.0

    # Partial at 1R already passed — force not taken then hit
    exe.portfolio.position.protection_meta["partial_taken"] = False
    before_qty = exe.portfolio.position.qty
    mgmt3 = manage_open_stops(execution=exe, plan=plan, mark_price=101.5)
    assert "partial_take_profit" in (mgmt3.get("actions") or []) or exe.portfolio.position.qty < before_qty


def test_protective_oco_orders() -> None:
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    exe.portfolio.position = OpenPosition(
        symbol="BTC/USDT",
        qty=0.01,
        entry_px=100.0,
        stop_px=0.0,
        take_px=0.0,
        opened_at=0.0,
        size_usdt=10.0,
    )
    placed = exe.place_protective_exits(stop_px=99.0, take_px=101.5, qty=0.01, symbol="BTC/USDT", oco=True)
    assert placed["ok"] is True
    assert placed["oco"] is True
    assert placed["oco_group_id"]
    assert placed["never_open_short"] is True
    assert len(placed["orders"]) == 2


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_admin_stop_take(env: Path) -> None:
    client = TestClient(app)
    r = client.get("/api/admin/stop-take/", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "12_stop_loss_and_take_profit_engine"
    assert len(body["supported_stop_modes"]) == 4
    assert len(body["supported_take_profit_features"]) == 4
    assert body["paper_limits"]["risk_per_trade_pct"] == 0.25
    assert body["paper_limits"]["max_daily_loss_pct"] == 1.0
    assert body["paper_limits"]["max_weekly_loss_pct"] == 2.5
    assert body["paper_limits"]["max_drawdown_pct"] == 5.0
    assert body["paper_limits"]["max_simultaneous_positions"] == 4
    assert body["paper_limits"]["max_consecutive_losses"] == 3
    assert body["paper_limits"]["validated_for_live"] is False
    assert "spot_only_never_short" in body["features"]

    r2 = client.get("/api/admin/stop-take/plan", headers={"X-Admin-Password": "change-me"})
    assert r2.status_code == 200
    assert r2.json()["places_order"] is False

    r3 = client.get("/api/admin/stop-take/paper-limits", headers={"X-Admin-Password": "change-me"})
    assert r3.status_code == 200
    assert r3.json()["hard_rule"] == "paper_limits_must_validate_before_live"
