"""PRD Admin Panel §3.3 — Exchange API Management security + actions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules import exchange_credentials as creds


@pytest.fixture()
def cred_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("EXCHANGE_CREDENTIALS_PATH", str(tmp_path / "exchange_credentials.enc.json"))
    monkeypatch.setenv("EXCHANGE_CREDENTIALS_KEY", "test-passphrase-for-fernet-derivation")
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_store_encrypts_and_masks(cred_env: Path) -> None:
    rec = creds.store_credentials(api_name="Test Bot", api_key="abcdEFGH12345678", api_secret="super-secret-value")
    assert rec.api_key_hint == "****5678"
    assert "super-secret" not in rec.api_secret_encrypted
    assert "abcdEFGH" not in rec.api_key_encrypted
    raw = json.loads(Path(cred_env / "exchange_credentials.enc.json").read_text())
    assert "super-secret-value" not in json.dumps(raw)
    assert "abcdEFGH12345678" not in json.dumps(raw)
    view = creds.public_view(rec)
    assert view["api_secret_display"] == "••••••••"
    assert "api_secret" not in view
    assert view["api_key_hint"] == "****5678"
    assert view["withdraw_permission"] is False


def test_public_view_never_includes_plaintext(cred_env: Path) -> None:
    creds.store_credentials(api_name="X", api_key="KEYKEYKEYKEY9999", api_secret="SECRETTTTT")
    dumped = json.dumps(creds.public_view())
    assert "SECRETTTTT" not in dumped
    assert "KEYKEYKEYKEY9999" not in dumped


def test_disconnect_wipes(cred_env: Path) -> None:
    creds.store_credentials(api_name="X", api_key="KEYKEYKEYKEY9999", api_secret="SECRETTTTT")
    creds.clear_credentials()
    view = creds.public_view()
    assert view["api_key_present"] is False
    assert view["api_secret_present"] is False
    assert view["connection_status"] == "disconnected"


def test_api_get_scrubbed(cred_env: Path) -> None:
    creds.store_credentials(api_name="LiveName", api_key="ABCDEFGH1234WXYZ", api_secret="do-not-leak-me")
    client = TestClient(app)
    body = client.get("/api/admin/exchange-api/", headers={"X-Admin-Password": "change-me"}).json()
    assert body["section"] == "3.3_exchange_api_management"
    blob = json.dumps(body)
    assert "do-not-leak-me" not in blob
    assert "ABCDEFGH1234WXYZ" not in blob
    assert body["api_key_hint"] == "****WXYZ"
    assert body["settings"]["api_secret_present"] is True
    assert body["withdraw_permission_forbidden"] is True
    assert body["public_market_data_without_credentials"] is True


def test_connect_and_disconnect_endpoints(cred_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_verify():
        rec = creds.load_record()
        rec.connected = True
        rec.connection_status = "connected"
        rec.last_successful_connection_ts = 1.0
        rec.permission_status = "ok_min_spot_read_trade"
        rec.ip_restriction_status = "enabled"
        creds.save_record(rec)
        return {"ok": True, "view": creds.public_view(rec)}

    monkeypatch.setattr(creds, "verify_connection", fake_verify)
    client = TestClient(app)
    headers = {
        "X-Admin-Password": "change-me",
        "X-Admin-Role": "super_admin",
        "X-Confirm-High-Risk": "CONFIRM",
    }
    r = client.post(
        "/api/admin/exchange-api/connect",
        headers=headers,
        json={"api_name": "Bot", "api_key": "ABCDEFGH1234WXYZ", "api_secret": "secret-secret"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "secret-secret" not in json.dumps(body)
    assert body["view"]["connection_status"] == "connected"
    d = client.post("/api/admin/exchange-api/disconnect", headers=headers).json()
    assert d["ok"] is True
    assert d["view"]["api_secret_present"] is False


def test_verify_rejects_withdraw_permission(cred_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    creds.store_credentials(api_name="X", api_key="ABCDEFGH1234WXYZ", api_secret="secret-secret")

    def fake_signed(path, params=None):
        if path.endswith("/account") and "/sapi/" not in path:
            return {"canTrade": True}
        return {
            "ipRestrict": True,
            "enableReading": True,
            "enableSpotAndMarginTrading": True,
            "enableWithdrawals": True,
        }

    monkeypatch.setattr(creds, "_signed_get", fake_signed)
    result = creds.verify_connection()
    assert result["ok"] is False
    assert "withdraw" in result["error"]
    assert result["view"]["connection_status"] == "error"


def test_ui_contains_exchange_fields() -> None:
    html = TestClient(app).get("/").text
    assert "Exchange API Management" in html
    assert "API Name" in html
    assert "API Key" in html
    assert "API Secret" in html
    assert "Connect API" in html
    assert "Verify Connection" in html
    assert "Test Account Access" in html
    assert "Disconnect API" in html
    assert "Rotate Credentials" in html
    # Paste must survive auto-refresh; clear only after successful store.
    assert "clearCredInputs" in html
    assert "X-Confirm-High-Risk" in html
    assert "exchangeCredInputsBusy" in html
    assert "kept until Connect succeeds" in html


def test_connect_requires_high_risk_confirm(cred_env: Path) -> None:
    client = TestClient(app)
    r = client.post(
        "/api/admin/exchange-api/connect",
        headers={"X-Admin-Password": "change-me", "X-Admin-Role": "super_admin"},
        json={"api_name": "Bot", "api_key": "ABCDEFGH1234WXYZ", "api_secret": "secret-secret"},
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "confirmation_required"
