"""Admin panel session login gate (cookie auth)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.deps import SESSION_COOKIE
from spot_ta_bot.admin.panel import app


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.setenv("LEGAL_REQUIREMENTS_VERIFIED", "false")
    (tmp_path / "status.json").write_text("{}", encoding="utf-8")
    return TestClient(app)


def test_home_shows_login_gate_not_password_field(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200
    html = r.text
    assert 'id="login-gate"' in html
    assert 'id="login-form"' in html
    assert "Sign in" in html
    assert 'id="app-shell"' in html
    assert "Enter the admin password to open the control panel." in html
    assert 'placeholder="X-Admin-Password"' not in html
    assert 'id="logout"' in html


def test_login_logout_cookie_session(client: TestClient) -> None:
    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["authenticated"] is False

    bad = client.post("/api/login", json={"password": "wrong"})
    assert bad.status_code == 401

    ok = client.post("/api/login", json={"password": "change-me"})
    assert ok.status_code == 200
    body = ok.json()
    assert body["ok"] is True
    assert body["authenticated"] is True
    assert SESSION_COOKIE in ok.cookies

    me2 = client.get("/api/me")
    assert me2.json()["authenticated"] is True

    # Cookie alone unlocks protected admin routes (no password header).
    dash = client.get("/api/admin/modules")
    assert dash.status_code == 200
    assert dash.json()["ok"] is True

    out = client.post("/api/logout")
    assert out.status_code == 200
    assert out.json()["authenticated"] is False

    me3 = client.get("/api/me")
    assert me3.json()["authenticated"] is False
    assert client.get("/api/admin/modules").status_code == 401


def test_password_header_still_works(client: TestClient) -> None:
    r = client.get("/api/admin/modules", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    assert r.json()["ok"] is True


def test_session_persists_across_memory_clear(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redeploy used to wipe in-memory sessions — Redis/file persistence must keep cookie valid."""
    from spot_ta_bot.modules.security_failure import auth as auth_mod

    ok = client.post("/api/login", json={"password": "change-me"})
    assert ok.status_code == 200
    token = ok.cookies.get(SESSION_COOKIE)
    assert token

    # Simulate container process memory wipe while Redis/file still has the session.
    auth_mod._SESSIONS.clear()
    me = client.get("/api/me")
    assert me.json()["authenticated"] is True

    refreshed = client.post("/api/session/refresh")
    assert refreshed.status_code == 200
    body = refreshed.json()
    assert body["ok"] is True
    assert body["authenticated"] is True
    assert body.get("ttl_sec", 0) >= 300


def test_login_reports_persistent_session(client: TestClient) -> None:
    ok = client.post("/api/login", json={"password": "change-me"})
    body = ok.json()
    assert body.get("persistent") is True
    assert body.get("ttl_sec", 0) >= 3600
