"""PRD Architecture A — Admin Panel independent modules."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException

from spot_ta_bot.admin.deps import require_admin
from spot_ta_bot.admin.modules import ADMIN_MODULES
from spot_ta_bot.admin.panel import app


EXPECTED_TITLES = [
    "Dashboard",
    "Trading Control Center",
    "Exchange API Management",
    "Market Scanner",
    "Volume Breakout Top 100",
    "Professional Charting",
    "Indicator Management",
    "Regression Trend Engine",
    "Market Structure Engine",
    "Multi-Timeframe Analysis",
    "Strategy Management",
    "Signal Generation Engine",
    "Signal Management",
    "Trade Placement Workflow",
    "Stop-Loss / Take-Profit Engine",
    "Fee and Net Profit Engine",
    "Trade Management",
    "API Integration",
    "Database Structure",
    "Backend and API Design",
    "Security and Failure Management",
    "Admin Permissions",
    "Development Phases",
    "Final Acceptance Criteria",
    "Important Development Instructions",
    "Risk Management",
    "Backtesting",
    "Paper Trading",
    "Trading Modes (Paper / Backtest / Live Gate)",
    "Portfolio Management",
    "Performance Analytics",
    "Notifications",
    "System Logs",
    "Security Settings",
]


def test_admin_module_registry_has_named_modules() -> None:
    assert len(ADMIN_MODULES) == 34
    titles = [m["title"] for m in ADMIN_MODULES]
    assert titles == EXPECTED_TITLES


def test_all_admin_module_routes_are_registered() -> None:
    registered = []
    for route in app.routes:
        path = getattr(route, "path", None)
        if path:
            registered.append(path)
    for mod in ADMIN_MODULES:
        assert mod["path"] in registered, f"missing route {mod['path']}"
    assert "/api/admin/modules" in registered
    assert "/api/health" in registered


def test_admin_modules_via_testclient(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    client = TestClient(app)
    assert client.get("/api/health").json()["admin_modules"] == 34
    for mod in ADMIN_MODULES:
        assert client.get(mod["path"]).status_code == 401
        r = client.get(mod["path"], headers={"X-Admin-Password": "change-me"})
        assert r.status_code == 200, f"{mod['path']} -> {r.status_code} {r.text[:200]}"
        assert r.json().get("ok") is True


def test_admin_auth_rejects_missing_password() -> None:
    import asyncio
    from unittest.mock import MagicMock

    async def _run() -> None:
        req = MagicMock()
        req.client = MagicMock(host="127.0.0.1")
        with pytest.raises(HTTPException) as ei:
            await require_admin(req, None)
        assert ei.value.status_code == 401

    asyncio.run(_run())


def test_health_handler_reports_module_count() -> None:
    import asyncio
    from spot_ta_bot.admin.panel import health

    data = asyncio.run(health())
    assert data["ok"] is True
    assert data["admin_modules"] == 34
    assert data["spot_only"] is True
