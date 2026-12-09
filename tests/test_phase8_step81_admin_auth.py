"""Step 8.1 — Admin Authentication (no shortcuts)."""

from pathlib import Path

from ai_futures_pro import __version__
from ai_futures_pro.security.auth import AUTH_FEATURES, AdminAuth
from ai_futures_pro.security.passwords import hash_password, is_argon2_hash, verify_password
import pyotp


def test_version_at_least_080():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 8, 0]


def test_auth_features_complete():
    expected = {
        "environment_based_initial_admin_password",
        "argon2id_password_hashing",
        "secure_session",
        "two_factor_auth",
        "login_rate_limit",
        "brute_force_protection",
        "session_expiration",
        "login_history",
        "admin_action_audit",
    }
    assert set(AUTH_FEATURES) == expected


def test_argon2id_hash_and_verify():
    h = hash_password("correct-horse-battery")
    assert is_argon2_hash(h)
    assert verify_password("correct-horse-battery", h)
    assert not verify_password("wrong", h)


def test_bootstrap_login_session_expiry_and_history(tmp_path: Path):
    audits: list[tuple[str, dict]] = []
    auth = AdminAuth(
        "admin",
        "bootstrap-secret-99",
        "session-secret-xyz",
        data_dir=tmp_path,
        ttl_sec=3600,
        max_attempts=5,
        window_sec=900,
        lockout_sec=900,
        audit_fn=lambda k, p: audits.append((k, p)),
    )
    assert auth.auth_path.exists()
    assert is_argon2_hash(auth._password_hash)

    bad = auth.login("admin", "nope", ip="1.1.1.1")
    assert bad["ok"] is False
    assert bad["error"] == "bad_credentials"

    ok = auth.login("admin", "bootstrap-secret-99", ip="1.1.1.1", user_agent="pytest")
    assert ok["ok"] is True
    assert ok["token"]
    assert auth.valid(ok["token"]) is True
    assert any(k == "admin_login_success" for k, _ in audits)

    # Session expiration
    with auth._lock:
        auth._sessions[ok["token"]]["exp"] = 0
    assert auth.valid(ok["token"]) is False

    hist = auth.history.recent(10)
    assert any(not e["success"] for e in hist)
    assert any(e["success"] for e in hist)


def test_brute_force_lockout(tmp_path: Path):
    auth = AdminAuth(
        "admin",
        "pw-lock-test-1234",
        "sec",
        data_dir=tmp_path,
        max_attempts=3,
        window_sec=600,
        lockout_sec=600,
    )
    for _ in range(3):
        auth.login("admin", "wrong", ip="9.9.9.9")
    blocked = auth.login("admin", "pw-lock-test-1234", ip="9.9.9.9")
    assert blocked["ok"] is False
    assert blocked["error"] == "login_rate_limited"
    assert blocked["brute_force_protection"] is True


def test_password_change_syncs_env_hash(tmp_path: Path):
    env = tmp_path / ".env"
    env.write_text(
        "BOT_ADMIN_USERNAME=admin\nBOT_ADMIN_PASSWORD=old-password-here\nBOT_SESSION_SECRET=s\n",
        encoding="utf-8",
    )
    auth = AdminAuth(
        "admin",
        "old-password-here",
        "s",
        data_dir=tmp_path / "data",
        env_path=env,
        ttl_sec=600,
    )
    r = auth.change_password(
        current_password="old-password-here",
        new_password="new-password-12chars",
    )
    assert r["ok"] is True
    assert r["sessions_revoked"] is True
    assert r["env_sync"]["synced"] is True
    text = env.read_text(encoding="utf-8")
    assert "BOT_ADMIN_PASSWORD_HASH=$argon2id$" in text
    assert "BOT_ADMIN_PASSWORD=\n" in text or "BOT_ADMIN_PASSWORD=\r\n" in text or re_empty_pw(text)
    assert auth.login("admin", "new-password-12chars", ip="2.2.2.2")["ok"] is True
    assert auth.login("admin", "old-password-here", ip="2.2.2.2")["ok"] is False


def re_empty_pw(text: str) -> bool:
    for line in text.splitlines():
        if line.startswith("BOT_ADMIN_PASSWORD="):
            return line.strip() == "BOT_ADMIN_PASSWORD="
    return False


def test_totp_2fa_flow(tmp_path: Path):
    auth = AdminAuth(
        "admin",
        "twofactor-password-99",
        "sess-secret",
        data_dir=tmp_path,
        ttl_sec=600,
    )
    setup = auth.setup_2fa()
    assert setup["ok"] is True
    secret = setup["secret"]
    code = pyotp.TOTP(secret).now()
    assert auth.enable_2fa(code)["ok"] is True

    # Password alone → requires 2FA
    mid = auth.login("admin", "twofactor-password-99", ip="3.3.3.3")
    assert mid["ok"] is False
    assert mid["requires_2fa"] is True
    ticket = mid["pending_2fa_token"]
    code2 = pyotp.TOTP(secret).now()
    done = auth.complete_2fa(ticket, code2, ip="3.3.3.3")
    assert done["ok"] is True
    assert auth.valid(done["token"])

    # Direct login with totp
    code3 = pyotp.TOTP(secret).now()
    direct = auth.login(
        "admin", "twofactor-password-99", totp_code=code3, ip="3.3.3.4"
    )
    assert direct["ok"] is True


def test_env_hash_bootstrap(tmp_path: Path):
    h = hash_password("hash-only-password")
    auth = AdminAuth(
        "admin",
        "",  # no plaintext
        "sec",
        data_dir=tmp_path,
        password_hash=h,
    )
    assert auth.login("admin", "hash-only-password", ip="4.4.4.4")["ok"] is True
    snap = auth.snapshot()
    assert snap["step"] == "8.1"
    assert snap["hash_alg"] == "argon2id"
    assert snap["admin_action_audit"] is True
