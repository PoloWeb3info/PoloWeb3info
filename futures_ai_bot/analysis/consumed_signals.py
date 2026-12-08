"""Durable one-place-per-signal ledger (survives hub restart).

After a successful place on a 4h arm ``signal_id``, that id is recorded so the
same live arm cannot place again — even if TP/SL/manual close clears the
position while the arm is still the active 4h break. New place only when a
new distinct ``signal_id`` appears.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any


_MAX_IDS_PER_SYMBOL = 64
_lock = threading.Lock()


def data_dir() -> Path:
    raw = os.getenv("FUTURES_DATA_DIR")
    if raw and str(raw).strip():
        return Path(str(raw).strip())
    droplet_root = Path("/opt/futures-ai-bot")
    if droplet_root.is_dir():
        return droplet_root / "data"
    return Path.cwd() / "data"


def consumed_signals_path() -> Path:
    override = os.getenv("FUTURES_CONSUMED_SIGNALS_PATH")
    if override and str(override).strip():
        return Path(str(override).strip())
    return data_dir() / "consumed_signals.json"


def _normalize_map(raw: Any) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if not isinstance(raw, dict):
        return out
    for sym, ids in raw.items():
        key = str(sym or "").upper().replace("/", "")
        if not key:
            continue
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in ids or []:
            sid = str(item or "").strip()
            if not sid or sid in seen:
                continue
            seen.add(sid)
            cleaned.append(sid)
        if cleaned:
            out[key] = cleaned[-_MAX_IDS_PER_SYMBOL:]
    return out


def load_consumed_map(*, path: Path | None = None) -> dict[str, set[str]]:
    p = path or consumed_signals_path()
    try:
        if not p.is_file():
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {}
    by_sym = _normalize_map((data or {}).get("by_symbol") if isinstance(data, dict) else {})
    return {sym: set(ids) for sym, ids in by_sym.items()}


def save_consumed_map(by_symbol: dict[str, set[str]], *, path: Path | None = None) -> Path:
    p = path or consumed_signals_path()
    payload = {
        "version": 1,
        "updated_at": time.time(),
        "by_symbol": {
            sym: sorted(ids)[-_MAX_IDS_PER_SYMBOL:]
            for sym, ids in sorted((by_symbol or {}).items())
            if ids
        },
    }
    with _lock:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(p)
    return p


def merge_consumed(
    memory: dict[str, set[str]],
    disk: dict[str, set[str]],
) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for src in (disk, memory):
        for sym, ids in (src or {}).items():
            key = str(sym or "").upper()
            if not key:
                continue
            bucket = out.setdefault(key, set())
            bucket.update(ids or ())
    return out


def record_consumed(
    by_symbol: dict[str, set[str]],
    *,
    symbol: str,
    signal_id: str | None,
) -> dict[str, set[str]]:
    """Add signal_id for symbol; returns updated map (mutates a copy)."""
    out = {k: set(v) for k, v in (by_symbol or {}).items()}
    sym = str(symbol or "").upper().replace("/", "")
    sid = str(signal_id or "").strip()
    if not sym or not sid:
        return out
    bucket = out.setdefault(sym, set())
    bucket.add(sid)
    # Cap in-memory growth similarly to disk
    if len(bucket) > _MAX_IDS_PER_SYMBOL:
        # Keep arbitrary but bounded; prefer newest inserts by re-building from sorted
        out[sym] = set(sorted(bucket)[-_MAX_IDS_PER_SYMBOL:])
    return out
