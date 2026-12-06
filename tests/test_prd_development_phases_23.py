"""PRD §23 — Development Phases."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.modules import ADMIN_MODULES
from spot_ta_bot.admin.panel import app
from spot_ta_bot.engines import BACKEND_ENGINES
from spot_ta_bot.modules.development_phases import (
    DEVELOPMENT_PHASES,
    HARD_RULES,
    DevelopmentPhasesEngine,
    evaluate_phase_coverage,
    full_catalog,
)
from spot_ta_bot.workflow import WORKFLOW_STAGES


def test_catalog_has_eight_phases() -> None:
    cat = full_catalog()
    assert cat["phase_count"] == len(DEVELOPMENT_PHASES) == 8
    titles = [p["title"] for p in DEVELOPMENT_PHASES]
    assert titles == [
        "Foundation",
        "Charting",
        "Analysis Engine",
        "Strategy Engine",
        "Risk Engine",
        "Execution Simulation",
        "Testing and Optimization",
        "Security and Compliance",
    ]
    assert cat["live_mode_locked_unless_independently_approved"] is True
    assert "live_mode_remains_locked_unless_independently_approved" in HARD_RULES
    # Phase 8 includes live lock deliverable
    p8 = DEVELOPMENT_PHASES[7]
    ids = {d["id"] for d in p8["deliverables"]}
    assert "live_mode_locked" in ids
    assert "admin_permissions" in ids
    assert "security_audit" in ids


def test_coverage_marks_live_lock_enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.setenv("LEGAL_REQUIREMENTS_VERIFIED", "false")
    monkeypatch.setenv("PRD2_ALLOW_LIVE_UNLOCK", "false")
    cov = evaluate_phase_coverage()
    assert cov["ok"] is True
    assert cov["phase_count"] == 8
    assert cov["completion_pct"] == 100.0
    assert cov["live_orders_allowed"] is False
    assert cov["live_mode_locked_unless_independently_approved"] is True
    live = None
    for phase in cov["phases"]:
        for d in phase["deliverables"]:
            if d["id"] == "live_mode_locked":
                live = d
    assert live is not None
    assert live["status"] == "enforced_locked"


def test_engine_evaluate() -> None:
    snap = DevelopmentPhasesEngine().evaluate()
    assert snap["ok"] is True
    assert snap["phase_count"] == 8
    assert snap["live_mode_locked_unless_independently_approved"] is True
    assert snap["completion_pct"] == 100.0


def test_registry_wiring() -> None:
    assert any(m["id"] == "development_phases" for m in ADMIN_MODULES)
    assert any(e["id"] == "development_phases_engine" for e in BACKEND_ENGINES)
    assert "development_phases" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("development_phases") < WORKFLOW_STAGES.index("admin_dashboard")
    assert len(ADMIN_MODULES) == 33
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

    assert client.get("/api/admin/development-phases/").status_code == 401
    overview = client.get("/api/admin/development-phases/", headers=headers)
    assert overview.status_code == 200
    body = overview.json()
    assert body["ok"] is True
    assert body["phase_count"] == 8
    assert body["live_mode_locked_unless_independently_approved"] is True

    catalog = client.get("/api/admin/development-phases/catalog", headers=headers)
    assert catalog.status_code == 200
    assert catalog.json()["deliverable_count"] == 40

    lock = client.get("/api/admin/development-phases/live-lock", headers=headers)
    assert lock.status_code == 200
    assert lock.json()["live_orders_allowed"] is False
    assert lock.json()["hard_rule"] == "live_mode_remains_locked_unless_independently_approved"

    assert client.get("/api/health").json()["admin_modules"] == 33
