"""Store Binance API credentials on disk. Never return the secret to the UI."""

from __future__ import annotations

import json
import os
from pathlib import Path


class KeyStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self) -> tuple[str, str]:
        env_key = (os.getenv("BINANCE_API_KEY") or "").strip()
        env_secret = (os.getenv("BINANCE_API_SECRET") or "").strip()
        if env_key and env_secret:
            return env_key, env_secret
        if not self.path.exists():
            return "", ""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return "", ""
        return str(data.get("api_key") or "").strip(), str(data.get("api_secret") or "").strip()

    def save(self, api_key: str, api_secret: str) -> None:
        payload = {"api_key": api_key.strip(), "api_secret": api_secret.strip()}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.chmod(0o600)
        tmp.replace(self.path)
        self.path.chmod(0o600)

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()

    def public(self) -> dict:
        key, secret = self.load()
        masked = ""
        if key:
            masked = key[:4] + "…" + key[-4:] if len(key) > 8 else "••••"
        return {
            "configured": bool(key and secret),
            "api_key_masked": masked,
        }
