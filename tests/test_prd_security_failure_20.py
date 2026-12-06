"""PRD §20 — Security and Failure Management."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.modules import ADMIN_MODULES
from spot_ta_bot.admin.panel import app
from spot_ta_bot.engines import BACKEND_ENGINES
from spot_ta_bot.modules.security_failure import (
    CRITICAL_FAILURE_RULES,
    HARD_RULES,
    SECURITY_CONTROLS,
    SecurityFailureEngine,
    evaluate_failure_gates,
    full_catalog,
    mark_reconcile_complete,
    mark_restart,
    register_client_order_id,
)
from spot_ta_bot.modules.security_failure.auth import (
    create_session,
    generate_totp_secret,
    password_strength,
    validate_csrf,
    verify_totp,
    _totp_at,
)
from spot_ta_bot.modules.security_failure.ops import create_database_backup
from spot_ta_bot.workflow import WORKFLOW_STAGES


def test_catalog_controls_and_rules() -> None:
    cat = full_catalog()
    assert cat["security_is_mandatory"] is True
    assert cat["control_count"] == len(SECURITY_CONTROLS) == 17
    assert cat["rule_count"] == len(CRITICAL_FAILURE_RULES) == 8
    ids = {c["id"] for c in SECURITY_CONTROLS}
    assert "two_factor_authentication" in ids
    assert "duplicate_order_protection" in ids
    assert "data_staleness_detection" in ids
    assert "never_auto_enable_live_after_restart" in HARD_RULES


def test_totp_and_password_policy() -> None:
    secret = generate_totp_secret()
    code = _totp_at(secret)
    assert verify_totp(secret, code) is True
    assert verify_totp(secret, "000000") is False
    weak = password_strength("change-me")
    assert weak["ok"] is False
    strong = password_strength("Str0ng!Passw0rd")
    assert strong["ok"] is True


def test_session_csrf_and_duplicate_orders() -> None:
    sess = create_session(role="admin", ip="127.0.0.1")
    assert sess["ok"] is True
    from spot_ta_bot.modules.security_failure.auth import get_session

    s = get_session(sess["session_token"])
    assert s is not None
    assert validate_csrf(s, sess["csrf_token"], mutating=True) is True
    assert validate_csrf(s, "bad", mutating=True) is False
    cid = "cid-test-unique-1"
    assert register_client_order_id(cid)["allowed"] is True
    assert register_client_order_id(cid)["allowed"] is False


def test_failure_gates_stale_and_restart(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REQUIRE_BALANCE_VERIFY", raising=False)
    mark_restart()
    gates = evaluate_failure_gates(
        api_monitor={"ok": True, "last_ok_ts": 0},
        websocket={"connected": False, "running": False},
        last_price_ts=0,
        now=1_700_000_000.0,
    )
    assert gates.allow_new_signals is False
    assert gates.block_until_reconciled is True
    assert gates.allow_new_entries is False
    assert gates.live_auto_enable_forbidden is True
    assert "stale_market_data_disables_signals" in gates.rules_triggered
    assert "restart_reconcile_before_resume" in gates.rules_triggered

    mark_reconcile_complete(balances_ok=True, orders_ok=True)
    fresh = evaluate_failure_gates(
        api_monitor={"ok": True, "last_ok_ts": 1_700_000_000.0},
        websocket={"connected": True, "running": True, "last_message_ts": 1_700_000_000.0},
        last_price_ts=1_700_000_000.0,
        risk_ok=True,
        now=1_700_000_000.0,
    )
    assert fresh.allow_new_signals is True
    assert fresh.block_until_reconciled is False
    assert fresh.allow_new_entries is True

    rejected = evaluate_failure_gates(
        api_monitor={"ok": True, "last_ok_ts": 1_700_000_000.0},
        websocket={"connected": True, "running": True},
        last_price_ts=1_700_000_000.0,
        risk_ok=False,
        now=1_700_000_000.0,
    )
    assert rejected.reject_trade is True
    assert "risk_calc_failure_rejects_trade" in rejected.rules_triggered


def test_engine_and_backup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text("{}", encoding="utf-8")
    snap = SecurityFailureEngine().evaluate(
        api_monitor={"ok": True, "last_ok_ts": 9_999_999_999},
        websocket={"connected": True, "running": True, "last_message_ts": 9_999_999_999},
        last_price_ts=9_999_999_999,
    )
    assert snap["ok"] is True
    assert snap["security_is_mandatory"] is True
    assert snap["control_count"] == 17
    assert snap["gates"]["live_auto_enable_forbidden"] is True
    backup = create_database_backup()
    assert backup["ok"] is True
    assert "path" in backup


def test_registry_wiring() -> None:
    assert any(m["id"] == "security_failure" for m in ADMIN_MODULES)
    assert any(e["id"] == "security_failure_engine" for e in BACKEND_ENGINES)
    assert "security_failure" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("security_failure") < WORKFLOW_STAGES.index("admin_dashboard")
    assert len(ADMIN_MODULES) == 33
    assert len(BACKEND_ENGINES) == 23
    assert len(WORKFLOW_STAGES) == 33


def test_admin_security_failure_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.setenv("ADMIN_ROLE", "admin")
    monkeypatch.setenv("ADMIN_API_AUDIT_PATH", str(tmp_path / "audit.json"))
    (tmp_path / "status.json").write_text("{}", encoding="utf-8")
    client = TestClient(app)
    headers = {"X-Admin-Password": "change-me", "X-Admin-Role": "admin"}

    assert client.get("/api/admin/security-failure/").status_code == 401
    overview = client.get("/api/admin/security-failure/", headers=headers)
    assert overview.status_code == 200
    body = overview.json()
    assert body["ok"] is True
    assert body["control_count"] == 17
    assert body["rule_count"] == 8

    catalog = client.get("/api/admin/security-failure/catalog", headers=headers)
    assert catalog.status_code == 200
    assert catalog.json()["security_is_mandatory"] is True

    gates = client.get("/api/admin/security-failure/gates", headers=headers)
    assert gates.status_code == 200
    assert "evaluate" in gates.json()

    sec = client.get("/api/admin/security/", headers=headers)
    assert sec.status_code == 200
    assert sec.json()["security_is_mandatory"] is True

    assert client.get("/api/health").json()["admin_modules"] == 33
