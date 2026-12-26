"""Secure on-disk Binance API credential store (never logged / never echoed)."""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path


def secrets_dir() -> Path:
    raw = os.getenv("FUTURES_SECRETS_DIR")
    if raw and str(raw).strip():
        return Path(str(raw).strip())
    # Prefer droplet install path when the app is installed there
    droplet_root = Path("/opt/futures-ai-bot")
    if droplet_root.is_dir():
        return droplet_root / "secrets"
    return Path.cwd() / "secrets"


def secrets_file() -> Path:
    return secrets_dir() / "binance.env"


@dataclass
class ApiKeyStatus:
    configured: bool
    api_key_hint: str = ""
    path: str = ""
    withdraw_permission_must_be_off: bool = True
    futures_permission_required: bool = True
    ip_whitelist_recommended: bool = True

    def as_dict(self) -> dict:
        return {
            "configured": self.configured,
            "api_key_hint": self.api_key_hint,
            "path": self.path,
            "withdraw_permission_must_be_off": self.withdraw_permission_must_be_off,
            "futures_permission_required": self.futures_permission_required,
            "ip_whitelist_recommended": self.ip_whitelist_recommended,
            "note": "Secret is write-only. Enable Futures; keep Withdrawals OFF; restrict IP.",
        }


def _mask_key(key: str) -> str:
    k = (key or "").strip()
    if len(k) < 8:
        return "••••" if k else ""
    return f"{k[:4]}…{k[-4:]}"


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.is_file():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip().strip("\"'")
    return out


def load_api_credentials() -> tuple[str, str]:
    """Return (api_key, api_secret). Env overrides file when both set."""
    key = (os.getenv("BINANCE_API_KEY") or "").strip()
    secret = (os.getenv("BINANCE_API_SECRET") or "").strip()
    if key and secret:
        return key, secret
    data = _parse_env_file(secrets_file())
    return (
        key or data.get("BINANCE_API_KEY", "").strip(),
        secret or data.get("BINANCE_API_SECRET", "").strip(),
    )


def api_key_status() -> ApiKeyStatus:
    key, secret = load_api_credentials()
    configured = bool(key and secret)
    return ApiKeyStatus(
        configured=configured,
        api_key_hint=_mask_key(key) if configured else "",
        path=str(secrets_file()),
    )


def save_api_credentials(api_key: str, api_secret: str) -> ApiKeyStatus:
    key = (api_key or "").strip()
    secret = (api_secret or "").strip()
    if not key or not secret:
        raise ValueError("api_key_and_secret_required")
    if re.search(r"[\r\n]", key) or re.search(r"[\r\n]", secret):
        raise ValueError("invalid_credential_chars")
    path = secrets_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Quote values so systemd/#-safe if later sourced; keep simple KEY=value
    body = (
        "# Futures AI Binance credentials — chmod 600; withdrawals must stay OFF\n"
        f"BINANCE_API_KEY={key}\n"
        f"BINANCE_API_SECRET={secret}\n"
    )
    path.write_text(body, encoding="utf-8")
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)  # 0o600
    # Also export into process for immediate use (not persisted beyond process)
    os.environ["BINANCE_API_KEY"] = key
    os.environ["BINANCE_API_SECRET"] = secret
    return api_key_status()


def clear_api_credentials() -> ApiKeyStatus:
    path = secrets_file()
    if path.is_file():
        path.unlink()
    os.environ.pop("BINANCE_API_KEY", None)
    os.environ.pop("BINANCE_API_SECRET", None)
    return api_key_status()
