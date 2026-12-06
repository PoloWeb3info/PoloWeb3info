"""PRD §24 — Final Acceptance Criteria."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.modules import ADMIN_MODULES
from spot_ta_bot.admin.panel import app
from spot_ta_bot.engines import BACKEND_ENGINES
from spot_ta_bot.modules.acceptance_criteria import (
    ACCEPTANCE_CRITERIA,
    HARD_RULES,
    AcceptanceCriteriaEngine,
    evaluate_acceptance,
    full_catalog,
)
from spot_ta_bot.workflow import WORKFLOW_STAGES


def test_catalog_has_sixteen_criteria() -> None:
    cat = full_catalog()
    assert cat["criterion_count"] == len(ACCEPTANCE_CRITERIA) == 16
    assert [c["n"] for c in ACCEPTANCE_CRITERIA] == list(range(1, 17))
    assert cat["live_trading_disabled_until_legal_and_independent_approval"] is True
    assert "live_trading_disabled_until_legal_and_independent_approval" in HARD_RULES
    assert ACCEPTANCE_CRITERIA[-1]["id"] == "live_disabled_until_legal_approval"
    assert ACCEPTANCE_CRITERIA[-1].get("hard_rule") is True


def test_evaluate_all_pass_while_live_locked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.setenv("LEGAL_REQUIREMENTS_VERIFIED", "false")
    monkeypatch.setenv("PRD2_ALLOW_LIVE_UNLOCK", "false")
    cov = evaluate_acceptance()
    assert cov["ok"] is True
    assert cov["criterion_count"] == 16
    assert cov["satisfied_count"] == 16
    assert cov["completion_pct"] == 100.0
    assert cov["project_complete"] is True
    assert cov["invariants"]["risk_approval_before_execution"] is True
    assert cov["invariants"]["live_orders_allowed"] is False
    live = next(c for c in cov["criteria"] if c["id"] == "live_disabled_until_legal_approval")
    assert live["satisfied"] is True
    assert live["status"] == "pass"


def test_engine_evaluate() -> None:
    snap = AcceptanceCriteriaEngine().evaluate()
    assert snap["ok"] is True
    assert snap["criterion_count"] == 16
    assert snap["live_trading_disabled_until_legal_and_independent_approval"] is True
    assert snap["completion_pct"] == 100.0


def test_registry_wiring() -> None:
    assert any(m["id"] == "acceptance_criteria" for m in ADMIN_MODULES)
    assert any(e["id"] == "acceptance_criteria_engine" for e in BACKEND_ENGINES)
    assert "acceptance_criteria" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("acceptance_criteria") < WORKFLOW_STAGES.index("admin_dashboard")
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

    assert client.get("/api/admin/acceptance-criteria/").status_code == 401
    overview = client.get("/api/admin/acceptance-criteria/", headers=headers)
    assert overview.status_code == 200
    body = overview.json()
    assert body["ok"] is True
    assert body["criterion_count"] == 16
    assert body["live_trading_disabled_until_legal_and_independent_approval"] is True

    catalog = client.get("/api/admin/acceptance-criteria/catalog", headers=headers)
    assert catalog.status_code == 200
    assert catalog.json()["criterion_count"] == 16

    gate = client.get("/api/admin/acceptance-criteria/live-gate", headers=headers)
    assert gate.status_code == 200
    assert gate.json()["live_orders_allowed"] is False
    assert gate.json()["satisfied"] is True

    assert client.get("/api/health").json()["admin_modules"] == 34
