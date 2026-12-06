"""PRD §25 — Important Development Instructions."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.modules import ADMIN_MODULES
from spot_ta_bot.admin.panel import app
from spot_ta_bot.engines import BACKEND_ENGINES
from spot_ta_bot.modules.development_instructions import (
    EVALUATION_METRICS,
    FINAL_OBJECTIVE,
    FORBIDDEN_APPROACHES,
    HARD_RULES,
    PLATFORM_REQUIREMENTS,
    PRIORITIES,
    DevelopmentInstructionsEngine,
    evaluate_instructions,
    full_catalog,
)
from spot_ta_bot.workflow import WORKFLOW_STAGES


def test_catalog_priorities_and_forbidden() -> None:
    cat = full_catalog()
    assert cat["priority_count"] == len(PRIORITIES) == 10
    assert [p["n"] for p in PRIORITIES] == list(range(1, 11))
    assert PRIORITIES[0]["id"] == "capital_protection"
    assert PRIORITIES[-1]["id"] == "legal_compliance"
    assert "simple_rsi_buy_sell_bot" in FORBIDDEN_APPROACHES
    assert "promise_profitability" in FORBIDDEN_APPROACHES
    assert cat["never_promise_profitability"] is True
    assert cat["spot_only"] is True
    assert len(PLATFORM_REQUIREMENTS) == 4
    assert set(EVALUATION_METRICS) == {
        "net_expectancy",
        "profit_factor",
        "drawdown",
        "execution_costs",
        "out_of_sample_performance",
    }
    assert "not_a_simple_rsi_buy_sell_bot" in HARD_RULES
    assert "Binance Spot Technical Analysis" in FINAL_OBJECTIVE
    assert "Paper Trading" in FINAL_OBJECTIVE


def test_evaluate_aligned_while_live_locked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.setenv("LEGAL_REQUIREMENTS_VERIFIED", "false")
    monkeypatch.setenv("PRD2_ALLOW_LIVE_UNLOCK", "false")
    cov = evaluate_instructions()
    assert cov["ok"] is True
    assert cov["instructions_aligned"] is True
    assert cov["completion_pct"] == 100.0
    assert cov["checks"]["not_a_simple_rsi_buy_sell_bot"] is True
    assert cov["checks"]["capital_protection_first"] is True
    assert cov["checks"]["legal_compliance_gate"] is True
    assert cov["checks"]["never_promise_profitability"] is True
    assert cov["live_orders_allowed"] is False
    assert cov["platform_shape"]["has_regression"] is True
    assert cov["platform_shape"]["has_signal_generation"] is True
    assert cov["platform_shape"]["has_risk_approval"] is True


def test_engine_evaluate() -> None:
    snap = DevelopmentInstructionsEngine().evaluate()
    assert snap["ok"] is True
    assert snap["not_a_simple_rsi_buy_sell_bot"] is True
    assert snap["never_promise_profitability"] is True
    assert snap["priority_count"] == 10
    assert snap["instructions_aligned"] is True
    assert "Admin Panel" in snap["final_objective"]
    assert "Paper Trading" in snap["final_objective"]


def test_registry_wiring() -> None:
    assert any(m["id"] == "development_instructions" for m in ADMIN_MODULES)
    assert any(e["id"] == "development_instructions_engine" for e in BACKEND_ENGINES)
    assert "development_instructions" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("development_instructions") < WORKFLOW_STAGES.index("admin_dashboard")
    assert len(ADMIN_MODULES) == 34
    assert len(BACKEND_ENGINES) == 23
    assert len(WORKFLOW_STAGES) == 33


def test_admin_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.setenv("LEGAL_REQUIREMENTS_VERIFIED", "false")
    (tmp_path / "status.json").write_text("{}", encoding="utf-8")
    client = TestClient(app)
    headers = {"X-Admin-Password": "change-me"}

    assert client.get("/api/admin/development-instructions/").status_code == 401
    overview = client.get("/api/admin/development-instructions/", headers=headers)
    assert overview.status_code == 200
    body = overview.json()
    assert body["ok"] is True
    assert body["not_a_simple_rsi_buy_sell_bot"] is True
    assert body["never_promise_profitability"] is True
    assert body["priority_count"] == 10
    assert body["instructions_aligned"] is True

    catalog = client.get("/api/admin/development-instructions/catalog", headers=headers)
    assert catalog.status_code == 200
    assert catalog.json()["priority_count"] == 10
    assert "simple_rsi_buy_sell_bot" in catalog.json()["forbidden_approaches"]

    objective = client.get("/api/admin/development-instructions/final-objective", headers=headers)
    assert objective.status_code == 200
    assert "Paper Trading" in objective.json()["final_objective"]

    evaluate = client.get("/api/admin/development-instructions/evaluate", headers=headers)
    assert evaluate.status_code == 200
    assert evaluate.json()["instructions_aligned"] is True

    assert client.get("/api/health").json()["admin_modules"] == 34
