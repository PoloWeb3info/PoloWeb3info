"""Durable signal management ledger + audit log (PRD §15)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any


def _base_dir() -> Path:
    raw = (
        os.getenv("SIGNAL_MANAGEMENT_PATH")
        or os.getenv("SIGNAL_SNAPSHOT_PATH")
        or os.getenv("STATUS_PATH")
        or "/opt/spot-ta-bot/data/status.json"
    )
    base = Path(raw).resolve()
    if base.suffix:
        base = base.parent
    return base


def records_path() -> Path:
    return _base_dir() / "signal_management.json"


def audit_path() -> Path:
    return _base_dir() / "signal_management_audit.json"


def _read_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.is_file():
        return dict(default)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else dict(default)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return dict(default)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load_records(*, limit: int = 500) -> dict[str, Any]:
    raw = _read_json(records_path(), {"ok": True, "signals": []})
    signals = list(raw.get("signals") or [])
    signals = signals[-max(1, min(int(limit), 2000)) :]
    return {
        "ok": True,
        "signals": signals,
        "path": str(records_path()),
        "updated_at": raw.get("updated_at"),
        "count": len(signals),
    }


def save_records(signals: list[dict[str, Any]], *, max_records: int = 500) -> dict[str, Any]:
    trimmed = list(signals)[-max(1, int(max_records)) :]
    payload = {"ok": True, "signals": trimmed, "updated_at": time.time(), "count": len(trimmed)}
    _write_json(records_path(), payload)
    return payload


def load_audit(*, limit: int = 200) -> dict[str, Any]:
    raw = _read_json(audit_path(), {"ok": True, "entries": []})
    entries = list(raw.get("entries") or [])
    entries = entries[-max(1, min(int(limit), 2000)) :]
    return {
        "ok": True,
        "entries": entries,
        "path": str(audit_path()),
        "count": len(entries),
    }


def append_audit(entry: dict[str, Any], *, max_entries: int = 2000) -> dict[str, Any]:
    raw = _read_json(audit_path(), {"ok": True, "entries": []})
    entries = list(raw.get("entries") or [])
    row = {
        "ts": time.time(),
        **entry,
    }
    entries.append(row)
    entries = entries[-max(1, int(max_entries)) :]
    payload = {"ok": True, "entries": entries, "updated_at": time.time(), "count": len(entries)}
    _write_json(audit_path(), payload)
    return row
