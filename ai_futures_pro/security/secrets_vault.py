"""Encrypted-at-rest vault for exchange API credentials — Step 8.2.

Browser / admin JSON never receives plaintext secrets. Runtime keeps
plaintext only in memory after decrypt for server-side use (paper stubs).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ai_futures_pro.security.crypto_box import SecretBox, looks_like_ciphertext, mask_secret


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class VaultRecord:
    name: str
    encrypted: str
    fingerprint: str
    updated_at: str
    source: str = "env"


@dataclass
class SecretsVault:
    """Persist Fernet-encrypted API credentials; expose masks only."""

    path: Path
    box: SecretBox
    _records: dict[str, VaultRecord] = field(default_factory=dict)
    _plain: dict[str, str] = field(default_factory=dict)

    @classmethod
    def open(cls, path: Path | str, master_secret: str) -> "SecretsVault":
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        vault = cls(path=p, box=SecretBox(master_secret))
        vault._load()
        return vault

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for name, item in (raw.get("secrets") or {}).items():
            if not isinstance(item, dict):
                continue
            enc = str(item.get("encrypted") or "")
            self._records[name] = VaultRecord(
                name=name,
                encrypted=enc,
                fingerprint=str(item.get("fingerprint") or ""),
                updated_at=str(item.get("updated_at") or ""),
                source=str(item.get("source") or "file"),
            )
            if enc:
                try:
                    self._plain[name] = self.box.decrypt(enc)
                except ValueError:
                    # Wrong key / corrupt — leave unloaded
                    pass

    def _persist(self) -> None:
        payload = {
            "version": 1,
            "updated_at": _utc_now(),
            "secrets": {
                name: {
                    "encrypted": rec.encrypted,
                    "fingerprint": rec.fingerprint,
                    "updated_at": rec.updated_at,
                    "source": rec.source,
                }
                for name, rec in sorted(self._records.items())
            },
        }
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def put(self, name: str, plaintext: str, *, source: str = "env") -> None:
        if not plaintext:
            self._records.pop(name, None)
            self._plain.pop(name, None)
            self._persist()
            return
        if looks_like_ciphertext(plaintext):
            # Already encrypted token — store as-is after verifying decrypt
            enc = plaintext.strip()
            plain = self.box.decrypt(enc)
        else:
            plain = plaintext
            enc = self.box.encrypt(plain)
        self._plain[name] = plain
        self._records[name] = VaultRecord(
            name=name,
            encrypted=enc,
            fingerprint=self.box.fingerprint(plain),
            updated_at=_utc_now(),
            source=source,
        )
        self._persist()

    def get(self, name: str) -> str:
        return self._plain.get(name, "")

    def has(self, name: str) -> bool:
        return bool(self._plain.get(name))

    def ingest_env(
        self,
        *,
        binance_api_key: str = "",
        binance_api_secret: str = "",
        coinglass_api_key: str = "",
    ) -> dict[str, bool]:
        """Encrypt env plaintext into the vault (never leave secrets only in .env files long-term)."""
        changed: dict[str, bool] = {}
        mapping = {
            "binance_api_key": binance_api_key,
            "binance_api_secret": binance_api_secret,
            "coinglass_api_key": coinglass_api_key,
        }
        for name, value in mapping.items():
            if not value:
                continue
            existing = self._plain.get(name, "")
            if existing == value:
                changed[name] = False
                continue
            self.put(name, value, source="env_ingest")
            changed[name] = True
        return changed

    def browser_safe_snapshot(self) -> dict[str, Any]:
        """Public admin view — fingerprints / masks only, never ciphertext or plaintext."""
        out: dict[str, Any] = {}
        for name in ("binance_api_key", "binance_api_secret", "coinglass_api_key"):
            plain = self._plain.get(name, "")
            rec = self._records.get(name)
            out[name] = {
                "configured": bool(plain),
                "fingerprint": (rec.fingerprint if rec else self.box.fingerprint(plain)) if plain else "",
                "masked": mask_secret(plain) if plain else "",
                "encrypted_at_rest": bool(rec and rec.encrypted),
                "updated_at": rec.updated_at if rec else "",
                # Explicit: secret never returned
                "value": None,
                "plaintext_exposed": False,
            }
        return out
