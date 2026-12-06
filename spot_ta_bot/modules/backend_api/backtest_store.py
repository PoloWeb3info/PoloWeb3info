"""In-process + file-backed backtest run index for §19 /api/admin/backtests."""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()


def _path() -> Path:
    raw = os.getenv("BACKTEST_RUNS_PATH") or os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
    return Path(raw).resolve().parent / "backtest_runs_index.json"


def _load() -> list[dict[str, Any]]:
    path = _path()
    if not path.is_file():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
        return rows if isinstance(rows, list) else []
    except Exception:  # noqa: BLE001
        return []


def _save(rows: list[dict[str, Any]]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows[-200:], indent=2), encoding="utf-8")


def save_run(result: dict[str, Any], *, symbol: str | None = None) -> dict[str, Any]:
    run_id = str(uuid.uuid4())
    row = {
        "id": run_id,
        "created_at": time.time(),
        "symbol": symbol,
        "status": "completed",
        "result": result,
    }
    with _LOCK:
        rows = _load()
        rows.append(row)
        _save(rows)
    return row


def list_runs(limit: int = 50) -> list[dict[str, Any]]:
    with _LOCK:
        rows = _load()
    out = []
    for r in reversed(rows[-limit:]):
        out.append(
            {
                "id": r.get("id"),
                "created_at": r.get("created_at"),
                "symbol": r.get("symbol"),
                "status": r.get("status"),
                "summary": {
                    "anti_overfit_ok": (r.get("result") or {}).get("anti_overfit_ok"),
                    "performance_reported_on": (r.get("result") or {}).get("performance_reported_on"),
                    "net_pnl_usdt": ((r.get("result") or {}).get("metrics") or {}).get("net_pnl_usdt")
                    if isinstance((r.get("result") or {}).get("metrics"), dict)
                    else (r.get("result") or {}).get("net_pnl_usdt"),
                },
            }
        )
    return out


def get_run(run_id: str) -> dict[str, Any] | None:
    with _LOCK:
        rows = _load()
    for r in rows:
        if str(r.get("id")) == str(run_id):
            return r
    return None
