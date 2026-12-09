"""Step 8.2 — API Security (no shortcuts)."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from ai_futures_pro import __version__
from ai_futures_pro.security.api_security import (
    ApiKeyPermissionPolicy,
    ApiSecurityCenter,
    PrivateStreamAuth,
    harden_db_file,
    ip_allowed,
    parse_ip_whitelist,
)
from ai_futures_pro.security.crypto_box import SecretBox, mask_secret
from ai_futures_pro.security.redact import RedactingFilter, redact_text, sanitize_mapping
from ai_futures_pro.security.secrets_vault import SecretsVault


def test_version_at_least_081():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 8, 1]


def test_fernet_encrypt_decrypt_and_mask():
    box = SecretBox("master-secret-for-tests-32")
    token = box.encrypt("binance-secret-value")
    assert token.startswith("gAAAA")
    assert box.decrypt(token) == "binance-secret-value"
    assert "binance-secret-value" not in mask_secret("binance-secret-value")
    assert "…" in mask_secret("binance-secret-value")


def test_secrets_vault_encrypted_at_rest_never_browser_plaintext(tmp_path: Path):
    vault = SecretsVault.open(tmp_path / "api_secrets.enc.json", "vault-master-key")
    vault.ingest_env(
        binance_api_key="key-AAAA1111",
        binance_api_secret="secret-BBBB2222",
        coinglass_api_key="",
    )
    raw = (tmp_path / "api_secrets.enc.json").read_text(encoding="utf-8")
    assert "secret-BBBB2222" not in raw
    assert "key-AAAA1111" not in raw
    assert "gAAAA" in raw

    snap = vault.browser_safe_snapshot()
    assert snap["binance_api_secret"]["configured"] is True
    assert snap["binance_api_secret"]["value"] is None
    assert snap["binance_api_secret"]["plaintext_exposed"] is False
    assert snap["binance_api_secret"]["encrypted_at_rest"] is True
    assert "secret-BBBB2222" not in str(snap)

    # reopen decrypts for server use only
    vault2 = SecretsVault.open(tmp_path / "api_secrets.enc.json", "vault-master-key")
    assert vault2.get("binance_api_secret") == "secret-BBBB2222"


def test_withdrawal_disabled_and_futures_permissions(tmp_path: Path):
    pol = ApiKeyPermissionPolicy(withdrawals_enabled=False, futures_enabled=True)
    pol.assert_safe()
    with pytest.raises(PermissionError, match="withdrawal"):
        ApiKeyPermissionPolicy(withdrawals_enabled=True).assert_safe()
    vault = SecretsVault.open(tmp_path / "w.json", "mk")
    center = ApiSecurityCenter(vault=vault)
    with pytest.raises(PermissionError, match="withdrawal_disabled"):
        center.block_withdrawal(action="withdraw")
    center.assert_trade_permission(kind="futures")


def test_api_security_center_gates(tmp_path: Path):
    vault = SecretsVault.open(tmp_path / "sec.json", "mk")
    vault.put("binance_api_key", "k1")
    vault.put("binance_api_secret", "s1")
    db = tmp_path / "t.sqlite3"
    db.write_text("x", encoding="utf-8")
    center = ApiSecurityCenter(
        vault=vault,
        require_https=True,
        https_allow_private=True,
        ip_whitelist_raw="203.0.113.10,10.0.0.0/8",
        db_paths=[str(db)],
    )
    with pytest.raises(PermissionError):
        center.block_withdrawal(action="withdraw")

    assert center.check_ip("203.0.113.10")["ok"] is True
    assert center.check_ip("198.51.100.1")["ok"] is False

    assert center.check_https(scheme="https", client_ip="1.2.3.4")["ok"] is True
    assert center.check_https(scheme="http", client_ip="8.8.8.8")["ok"] is False
    assert center.check_https(scheme="http", client_ip="127.0.0.1")["ok"] is True

    authz = center.authorize_admin(authenticated=True, role="admin")
    assert authz["ok"] is True
    assert center.authorize_admin(authenticated=True, role="viewer")["ok"] is False
    assert center.authorize_admin(authenticated=False, role="admin")["ok"] is False

    ws = center.authorize_private_stream(
        session_ok=False, stream_name="private:account"
    )
    assert ws["ok"] is False
    ws_ok = center.authorize_private_stream(
        session_ok=True, stream_name="userData", listen_key_present=True
    )
    assert ws_ok["ok"] is True

    snap = center.snapshot()
    assert snap["api_secret_exposed_to_browser"] is False
    assert snap["withdrawal"]["disabled"] is True
    assert snap["https"]["mandatory"] is True
    assert snap["websocket"]["private_stream_authentication"] is True
    assert snap["logs"]["secret_leakage_prevented"] is True
    assert snap["admin_api"]["authentication"] is True
    assert snap["admin_api"]["authorization"] is True
    assert "s1" not in str(snap)

    hard = harden_db_file(db)
    assert hard["restricted"] is True


def test_ip_whitelist_parser():
    nets = parse_ip_whitelist("127.0.0.1, 10.0.0.0/8")
    assert ip_allowed("127.0.0.1", nets)
    assert ip_allowed("10.1.2.3", nets)
    assert not ip_allowed("8.8.8.8", nets)
    assert ip_allowed("8.8.8.8", [])  # disabled


def test_redact_and_sanitize():
    payload = {
        "binance_api_secret": "super-secret-value",
        "note": "Bearer abcdefghijklmnop",
        "nested": {"password": "pw123456", "ok": True},
    }
    safe = sanitize_mapping(payload)
    assert safe["binance_api_secret"] == "[REDACTED]"
    assert safe["nested"]["password"] == "[REDACTED]"
    assert "super-secret" not in redact_text("api_secret=super-secret-value-here")

    record = logging.LogRecord(
        name="t",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="api_secret=super-secret-value-here",
        args=(),
        exc_info=None,
    )
    assert RedactingFilter().filter(record) is True
    assert "super-secret-value-here" not in str(record.msg)


def test_private_stream_auth_public_ok():
    auth = PrivateStreamAuth()
    assert auth.authorize(session_ok=False, stream_name="btcusdt@aggTrade")["ok"] is True
