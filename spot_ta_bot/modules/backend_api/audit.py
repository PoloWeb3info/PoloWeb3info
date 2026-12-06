"""Audit logging for internal admin API calls (PRD §19)."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_MEM: list[dict[str, Any]] = []


def _path() -> Path:
    raw = os.getenv("ADMIN_API_AUDIT_PATH") or os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
    base = Path(raw).resolve().parent
    return base / "admin_api_audit.json"


def record_api_audit(
    *,
    actor: str,
    method: str,
    path: str,
    permission: str,
    ok: bool,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row = {
        "ts": time.time(),
        "actor": actor,
        "method": method.upper(),
        "path": path,
        "permission": permission,
        "ok": ok,
        "detail": detail or {},
    }
    with _LOCK:
        _MEM.append(row)
        del _MEM[:-200]
        path_f = _path()
        try:
            path_f.parent.mkdir(parents=True, exist_ok=True)
            existing: list[dict[str, Any]] = []
            if path_f.is_file():
                try:
                    existing = json.loads(path_f.read_text(encoding="utf-8"))
                    if not isinstance(existing, list):
                        existing = []
                except Exception:  # noqa: BLE001
                    existing = []
            existing.append(row)
            path_f.write_text(json.dumps(existing[-500:], indent=2), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    # Best-effort durable DB write
    try:
        from spot_ta_bot.db.postgres import PostgresStore

        PostgresStore().insert_admin_activity(
            actor,
            "backend_api",
            f"{method.upper()} {path}",
            {"permission": permission, "ok": ok, **(detail or {})},
        )
    except Exception:  # noqa: BLE001
        pass
    return row


def recent_audits(limit: int = 50) -> list[dict[str, Any]]:
    with _LOCK:
        mem = list(_MEM[-limit:])
    if mem:
        return list(reversed(mem))
    path_f = _path()
    if not path_f.is_file():
        return []
    try:
        rows = json.loads(path_f.read_text(encoding="utf-8"))
        if isinstance(rows, list):
            return list(reversed(rows[-limit:]))
    except Exception:  # noqa: BLE001
        pass
    return []
