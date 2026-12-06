"""Durable trade-management audit + rejected/cancelled ledger (PRD §16)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any


def _base_dir() -> Path:
    raw = (
        os.getenv("TRADE_MANAGEMENT_PATH")
        or os.getenv("STATUS_PATH")
        or "/opt/spot-ta-bot/data/status.json"
    )
    base = Path(raw).resolve()
    if base.suffix:
        base = base.parent
    return base


def ledger_path() -> Path:
    return _base_dir() / "trade_management_ledger.json"


def audit_path() -> Path:
    return _base_dir() / "trade_management_audit.json"


def _read(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    if not path.is_file():
        return dict(default)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else dict(default)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return dict(default)


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load_ledger() -> dict[str, Any]:
    return _read(
        ledger_path(),
        {"ok": True, "rejected_orders": [], "cancelled_orders": [], "partial_fills": []},
    )


def save_ledger(payload: dict[str, Any]) -> None:
    payload = {**payload, "updated_at": time.time()}
    _write(ledger_path(), payload)


def append_ledger_item(bucket: str, item: dict[str, Any], *, max_items: int = 500) -> dict[str, Any]:
    data = load_ledger()
    rows = list(data.get(bucket) or [])
    key = item.get("order_id") or item.get("trade_id") or item.get("id")
    if key:
        rows = [r for r in rows if (r.get("order_id") or r.get("trade_id") or r.get("id")) != key]
    rows.append({**item, "recorded_at": time.time()})
    data[bucket] = rows[-max(1, int(max_items)) :]
    save_ledger(data)
    return item


def append_audit(entry: dict[str, Any], *, max_entries: int = 2000) -> dict[str, Any]:
    raw = _read(audit_path(), {"ok": True, "entries": []})
    entries = list(raw.get("entries") or [])
    row = {"ts": time.time(), **entry}
    entries.append(row)
    payload = {
        "ok": True,
        "entries": entries[-max(1, int(max_entries)) :],
        "updated_at": time.time(),
        "count": min(len(entries), max_entries),
    }
    _write(audit_path(), payload)
    return row


def load_audit(*, limit: int = 100) -> dict[str, Any]:
    raw = _read(audit_path(), {"ok": True, "entries": []})
    entries = list(raw.get("entries") or [])
    entries = list(reversed(entries))[: max(1, min(int(limit), 500))]
    return {"ok": True, "entries": entries, "count": len(entries), "path": str(audit_path())}
