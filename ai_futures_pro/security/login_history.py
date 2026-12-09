"""Login history persistence — Step 8.1."""

from __future__ import annotations

import json
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any


class LoginHistoryStore:
    name = "login_history_v1"

    def __init__(self, data_dir: Path | None = None, *, max_entries: int = 500):
        self.data_dir = Path(data_dir) if data_dir else Path(".")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "login_history.json"
        self.max_entries = max(50, int(max_entries))
        self._lock = threading.RLock()
        self.entries: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict) and isinstance(raw.get("entries"), list):
                        self.entries = list(raw["entries"])[-self.max_entries :]
                        return
                except (OSError, json.JSONDecodeError, TypeError):
                    pass
            self._persist()

    def _persist(self) -> None:
        payload = {
            "engine": self.name,
            "step": "8.1",
            "updated_at": time.time(),
            "entries": deepcopy(self.entries[-self.max_entries :]),
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        tmp.replace(self.path)
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    def record(
        self,
        *,
        username: str,
        success: bool,
        ip: str | None = None,
        user_agent: str | None = None,
        reason: str | None = None,
        requires_2fa: bool = False,
    ) -> dict[str, Any]:
        row = {
            "ts": time.time(),
            "username": username,
            "success": bool(success),
            "ip": ip or "unknown",
            "user_agent": (user_agent or "")[:240],
            "reason": reason,
            "requires_2fa": bool(requires_2fa),
        }
        with self._lock:
            self.entries.append(row)
            if len(self.entries) > self.max_entries:
                self.entries = self.entries[-self.max_entries :]
            self._persist()
            return deepcopy(row)

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            return deepcopy(list(reversed(self.entries[-max(1, int(limit)) :])))
