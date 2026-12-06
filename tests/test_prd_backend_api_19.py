"""PRD §19 — Backend and API Design (secure internal API)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.backend_api import (
    HARD_RULES,
    SECURITY_CONTROLS,
    SUGGESTED_ENDPOINTS,
    BackendApiEngine,
    full_catalog,
)
from spot_ta_bot.modules.backend_api.rate_limit import ApiRateLimiter
from spot_ta_bot.modules.backend_api.rbac import has_permission, resolve_role


def test_catalog_has_suggested_groups_and_security() -> None:
    cat = full_catalog()
    assert cat["endpoint_count"] == len(SUGGESTED_ENDPOINTS) == 29
    assert cat["scope"] == "internal_application_api_not_binance"
    paths = {e["path"] for e in SUGGESTED_ENDPOINTS}
    assert "/api/admin/dashboard" in paths
    assert "/api/admin/bot/emergency-stop" in paths
    assert "/api/admin/backtests/{id}" in paths
    assert "/api/admin/paper/performance" in paths
    for ctrl in SECURITY_CONTROLS:
        assert ctrl in cat["security_controls"]
    assert "authentication_required" in HARD_RULES


def test_rbac_viewer_cannot_mutate() -> None:
    assert has_permission("dashboard.read", role="viewer")
    assert not has_permission("bot.control", role="viewer")
    assert not has_permission("bot.emergency", role="operator")
    assert has_permission("bot.control", role="operator")
    assert has_permission("bot.emergency", role="admin")
    # §21: unknown roles fail closed to viewer; legacy admin/operator aliases still work
    assert resolve_role("nope") == "viewer"
    assert resolve_role("admin") == "super_admin"
    assert resolve_role("operator") == "trading_manager"


def test_rate_limiter_blocks_excess_mutations() -> None:
    lim = ApiRateLimiter()
    lim.cfg.max_mutations_per_minute = 2
    assert lim.allow(key="t", mutating=True)["allowed"] is True
    assert lim.allow(key="t", mutating=True)["allowed"] is True
    blocked = lim.allow(key="t", mutating=True)
    assert blocked["allowed"] is False
    assert blocked["reason"] == "rate_limit_mutations_per_minute"


def test_engine_evaluate() -> None:
    snap = BackendApiEngine().evaluate()
    assert snap["ok"] is True
    assert snap["endpoint_count"] == 29
    assert "authentication" in snap["security_controls"]


def test_secure_endpoints_require_auth(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.setenv("ADMIN_API_AUDIT_PATH", str(tmp_path / "audit.json"))
    (tmp_path / "status.json").write_text("{}", encoding="utf-8")
    client = TestClient(app)
    assert client.get("/api/admin/dashboard").status_code == 401
    assert client.get("/api/admin/system-health").status_code == 401
    assert client.post("/api/admin/bot/pause").status_code == 401


def test_secure_endpoints_happy_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.setenv("ADMIN_ROLE", "admin")
    monkeypatch.setenv("ADMIN_API_AUDIT_PATH", str(tmp_path / "audit.json"))
    monkeypatch.setenv("STRATEGY_CONTROLS_PATH", str(tmp_path / "controls.json"))
    (tmp_path / "status.json").write_text(
        '{"symbol":"BTC/USDT","trading_mode":"simulation","capital":{"equity_usdt":100,"starting_usdt":100}}',
        encoding="utf-8",
    )
    client = TestClient(app)
    headers = {"X-Admin-Password": "change-me", "X-Admin-Role": "admin"}

    meta = client.get("/api/admin/backend-api/", headers=headers)
    assert meta.status_code == 200
    assert meta.json()["endpoint_count"] == 29

    dash = client.get("/api/admin/dashboard", headers=headers)
    assert dash.status_code == 200
    assert dash.json()["internal_api"] is True

    health = client.get("/api/admin/system-health", headers=headers)
    assert health.status_code == 200

    pause = client.post("/api/admin/bot/pause", headers=headers, json={"reason": "test"})
    assert pause.status_code == 200
    assert pause.json()["action"] == "pause_trading"

    # viewer cannot emergency-stop
    denied = client.post(
        "/api/admin/bot/emergency-stop",
        headers={"X-Admin-Password": "change-me", "X-Admin-Role": "viewer"},
        json={"reason": "nope"},
    )
    assert denied.status_code == 403

    orders = client.get("/api/admin/orders", headers=headers)
    assert orders.status_code == 200
    positions = client.get("/api/admin/positions", headers=headers)
    assert positions.status_code == 200
    paper = client.get("/api/admin/paper/performance", headers=headers)
    assert paper.status_code == 200

    # routes registered for suggested paths
    registered = {getattr(r, "path", None) for r in app.routes}
    for ep in SUGGESTED_ENDPOINTS:
        path = ep["path"]
        # FastAPI keeps `{id}` style params as declared
        assert path in registered, path
