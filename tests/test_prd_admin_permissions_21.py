"""PRD §21 — Admin Permissions (Super Admin / Trading Manager / Viewer)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.modules import ADMIN_MODULES
from spot_ta_bot.admin.panel import app
from spot_ta_bot.engines import BACKEND_ENGINES
from spot_ta_bot.modules.admin_permissions import (
    ADMIN_ROLES,
    HARD_RULES,
    HIGH_RISK_ACTIONS,
    ROLE_SUPER_ADMIN,
    ROLE_TRADING_MANAGER,
    ROLE_VIEWER,
    AdminPermissionsEngine,
    full_catalog,
    require_high_risk_authorization,
)
from spot_ta_bot.modules.backend_api.rbac import has_permission, resolve_role
from spot_ta_bot.workflow import WORKFLOW_STAGES


def test_catalog_roles_and_high_risk() -> None:
    cat = full_catalog()
    assert cat["role_count"] == len(ADMIN_ROLES) == 3
    ids = {r["id"] for r in ADMIN_ROLES}
    assert ids == {ROLE_SUPER_ADMIN, ROLE_TRADING_MANAGER, ROLE_VIEWER}
    assert cat["high_risk_count"] == len(HIGH_RISK_ACTIONS) == 6
    assert "high_risk_requires_super_admin" in HARD_RULES
    assert "high_risk_requires_additional_confirmation" in HARD_RULES
    assert cat["confirmation_header"] == "X-Confirm-High-Risk"
    assert cat["confirmation_phrase"] == "CONFIRM"


def test_role_capabilities() -> None:
    assert has_permission("dashboard.read", role="viewer")
    assert has_permission("signals.read", role="viewer")
    assert has_permission("performance.read", role="viewer")
    assert not has_permission("strategies.write", role="viewer")
    assert not has_permission("paper.write", role="viewer")
    assert not has_permission("bot.control", role="viewer")

    assert has_permission("strategies.write", role="trading_manager")
    assert has_permission("paper.write", role="trading_manager")
    assert has_permission("bot.control", role="trading_manager")
    assert not has_permission("bot.emergency", role="trading_manager")
    assert not has_permission("security.write", role="trading_manager")
    assert not has_permission("risk.write", role="trading_manager")
    assert not has_permission("api.credentials.write", role="trading_manager")

    assert has_permission("bot.emergency", role="super_admin")
    assert has_permission("security.write", role="super_admin")
    assert has_permission("risk.write", role="super_admin")
    assert has_permission("api.credentials.write", role="super_admin")

    # legacy aliases
    assert resolve_role("admin") == ROLE_SUPER_ADMIN
    assert resolve_role("operator") == ROLE_TRADING_MANAGER
    assert resolve_role("viewer") == ROLE_VIEWER


def test_high_risk_requires_super_admin_and_confirm() -> None:
    denied_role = require_high_risk_authorization(
        role=ROLE_TRADING_MANAGER,
        permission="bot.emergency",
        confirm_header="CONFIRM",
    )
    assert denied_role["ok"] is False
    assert denied_role["error"] == "super_admin_required"

    denied_confirm = require_high_risk_authorization(
        role=ROLE_SUPER_ADMIN,
        permission="bot.emergency",
        confirm_header=None,
    )
    assert denied_confirm["ok"] is False
    assert denied_confirm["error"] == "confirmation_required"

    ok = require_high_risk_authorization(
        role=ROLE_SUPER_ADMIN,
        permission="bot.emergency",
        confirm_header="CONFIRM",
    )
    assert ok["ok"] is True
    assert ok["confirmed"] is True


def test_engine_evaluate() -> None:
    snap = AdminPermissionsEngine().evaluate(role="trading_manager")
    assert snap["ok"] is True
    assert snap["role_count"] == 3
    assert snap["active_role"] == ROLE_TRADING_MANAGER
    assert snap["checks"]["trading_manager_no_emergency"] is True
    assert snap["checks"]["viewer_read_only"] is True


def test_registry_wiring() -> None:
    assert any(m["id"] == "admin_permissions" for m in ADMIN_MODULES)
    assert any(e["id"] == "admin_permissions_engine" for e in BACKEND_ENGINES)
    assert "admin_permissions" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("admin_permissions") < WORKFLOW_STAGES.index("admin_dashboard")
    assert len(ADMIN_MODULES) == 33
    assert len(BACKEND_ENGINES) == 23
    assert len(WORKFLOW_STAGES) == 33


def test_admin_endpoints_and_emergency_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.setenv("ADMIN_ROLE", "super_admin")
    monkeypatch.setenv("ADMIN_API_AUDIT_PATH", str(tmp_path / "audit.json"))
    monkeypatch.setenv("STRATEGY_CONTROLS_PATH", str(tmp_path / "controls.json"))
    (tmp_path / "status.json").write_text(
        '{"symbol":"BTC/USDT","trading_mode":"simulation","capital":{"equity_usdt":100,"starting_usdt":100}}',
        encoding="utf-8",
    )
    client = TestClient(app)
    headers = {"X-Admin-Password": "change-me", "X-Admin-Role": "super_admin"}

    assert client.get("/api/admin/admin-permissions/").status_code == 401
    overview = client.get("/api/admin/admin-permissions/", headers=headers)
    assert overview.status_code == 200
    body = overview.json()
    assert body["ok"] is True
    assert body["role_count"] == 3
    assert body["high_risk_count"] == 6

    roles = client.get("/api/admin/admin-permissions/roles", headers=headers)
    assert roles.status_code == 200

    # trading manager cannot emergency-stop
    tm_denied = client.post(
        "/api/admin/bot/emergency-stop",
        headers={"X-Admin-Password": "change-me", "X-Admin-Role": "trading_manager"},
        json={"reason": "nope"},
    )
    assert tm_denied.status_code == 403

    # super admin without confirm blocked
    no_confirm = client.post(
        "/api/admin/bot/emergency-stop",
        headers=headers,
        json={"reason": "need confirm"},
    )
    assert no_confirm.status_code == 403
    assert "confirmation" in (no_confirm.json().get("detail") or "")

    # super admin + confirm allowed
    ok = client.post(
        "/api/admin/bot/emergency-stop",
        headers={**headers, "X-Confirm-High-Risk": "CONFIRM"},
        json={"reason": "confirmed"},
    )
    assert ok.status_code == 200
    assert ok.json().get("ok") is True or ok.json().get("action") == "emergency_kill_switch"

    assert client.get("/api/health").json()["admin_modules"] == 33
