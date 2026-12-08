"""Durable signal place ledger with a soft re-place window.

After a successful place on a 4h arm ``signal_id``, that id stays hard-blocked
for ``SIGNAL_REPLACE_COOLDOWN_SEC`` (default 10 minutes). After the window,
the same id may arm again; a new place is allowed only if the **full** gate is
still strong (4h arm + 1h zone + 30m Stoch + anti-chase + score). Each place
refreshes ``placed_at``.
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

# Soft one-place: hard block for this long after each successful place
DEFAULT_REPLACE_COOLDOWN_SEC = 600


def replace_cooldown_sec() -> float:
    raw = os.getenv("SIGNAL_REPLACE_COOLDOWN_SEC")
    if raw is None or not str(raw).strip():
        return float(DEFAULT_REPLACE_COOLDOWN_SEC)
    try:
        return max(0.0, float(raw))
    except ValueError:
        return float(DEFAULT_REPLACE_COOLDOWN_SEC)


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


# symbol -> signal_id -> placed_at (unix sec)
ConsumedMap = dict[str, dict[str, float]]


def _normalize_records(raw: Any, *, fallback_placed_at: float = 0.0) -> ConsumedMap:
    """Accept v2 {sid: placed_at} or legacy v1 [sid, ...] lists."""
    out: ConsumedMap = {}
    if not isinstance(raw, dict):
        return out
    for sym, payload in raw.items():
        key = str(sym or "").upper().replace("/", "")
        if not key:
            continue
        bucket: dict[str, float] = {}
        if isinstance(payload, dict):
            for sid, ts in payload.items():
                s = str(sid or "").strip()
                if not s:
                    continue
                try:
                    placed = float(ts if not isinstance(ts, dict) else ts.get("placed_at") or 0.0)
                except (TypeError, ValueError):
                    placed = float(fallback_placed_at)
                bucket[s] = placed
        elif isinstance(payload, list):
            for item in payload:
                if isinstance(item, dict):
                    s = str(item.get("signal_id") or "").strip()
                    try:
                        placed = float(item.get("placed_at") or fallback_placed_at)
                    except (TypeError, ValueError):
                        placed = float(fallback_placed_at)
                else:
                    s = str(item or "").strip()
                    placed = float(fallback_placed_at)
                if s:
                    bucket[s] = placed
        if bucket:
            # Keep newest by placed_at
            ordered = sorted(bucket.items(), key=lambda kv: kv[1])[-_MAX_IDS_PER_SYMBOL:]
            out[key] = dict(ordered)
    return out


def load_consumed_map(*, path: Path | None = None) -> ConsumedMap:
    p = path or consumed_signals_path()
    try:
        if not p.is_file():
            return {}
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    fallback = float(data.get("updated_at") or 0.0)
    return _normalize_records(data.get("by_symbol"), fallback_placed_at=fallback)


def save_consumed_map(by_symbol: ConsumedMap, *, path: Path | None = None) -> Path:
    p = path or consumed_signals_path()
    cleaned: ConsumedMap = {}
    for sym, bucket in sorted((by_symbol or {}).items()):
        if not bucket:
            continue
        ordered = sorted(bucket.items(), key=lambda kv: kv[1])[-_MAX_IDS_PER_SYMBOL:]
        cleaned[str(sym).upper()] = {sid: float(ts) for sid, ts in ordered}
    payload = {
        "version": 2,
        "updated_at": time.time(),
        "cooldown_sec": replace_cooldown_sec(),
        "by_symbol": cleaned,
    }
    with _lock:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(p)
    return p


def merge_consumed(memory: ConsumedMap, disk: ConsumedMap) -> ConsumedMap:
    out: ConsumedMap = {}
    for src in (disk, memory):
        for sym, bucket in (src or {}).items():
            key = str(sym or "").upper()
            if not key:
                continue
            dest = out.setdefault(key, {})
            for sid, ts in (bucket or {}).items():
                prev = dest.get(sid)
                dest[sid] = float(ts) if prev is None else max(float(prev), float(ts))
    return out


def record_consumed(
    by_symbol: ConsumedMap,
    *,
    symbol: str,
    signal_id: str | None,
    placed_at: float | None = None,
) -> ConsumedMap:
    out = {k: dict(v) for k, v in (by_symbol or {}).items()}
    sym = str(symbol or "").upper().replace("/", "")
    sid = str(signal_id or "").strip()
    if not sym or not sid:
        return out
    bucket = out.setdefault(sym, {})
    bucket[sid] = float(time.time() if placed_at is None else placed_at)
    if len(bucket) > _MAX_IDS_PER_SYMBOL:
        ordered = sorted(bucket.items(), key=lambda kv: kv[1])[-_MAX_IDS_PER_SYMBOL:]
        out[sym] = dict(ordered)
    return out


def placed_at_for(by_symbol: ConsumedMap, symbol: str, signal_id: str | None) -> float | None:
    sym = str(symbol or "").upper()
    sid = str(signal_id or "").strip()
    if not sym or not sid:
        return None
    bucket = (by_symbol or {}).get(sym) or {}
    ts = bucket.get(sid)
    return float(ts) if ts is not None else None


def hard_blocked_ids(
    by_symbol: ConsumedMap,
    *,
    symbol: str,
    now: float,
    cooldown_sec: float | None = None,
) -> set[str]:
    """Ids still inside the post-place hard window."""
    cool = float(replace_cooldown_sec() if cooldown_sec is None else cooldown_sec)
    sym = str(symbol or "").upper()
    bucket = (by_symbol or {}).get(sym) or {}
    out: set[str] = set()
    for sid, ts in bucket.items():
        if cool <= 0:
            continue
        if float(now) - float(ts) < cool:
            out.add(sid)
    return out


def soft_consumed_ids(
    by_symbol: ConsumedMap,
    *,
    symbol: str,
    now: float,
    cooldown_sec: float | None = None,
) -> set[str]:
    """Ids past the hard window but still on the ledger (eligible for strong recheck)."""
    cool = float(replace_cooldown_sec() if cooldown_sec is None else cooldown_sec)
    sym = str(symbol or "").upper()
    bucket = (by_symbol or {}).get(sym) or {}
    out: set[str] = set()
    for sid, ts in bucket.items():
        age = float(now) - float(ts)
        if cool <= 0 or age >= cool:
            out.add(sid)
    return out


def block_remaining_sec(
    *,
    placed_at: float,
    now: float,
    cooldown_sec: float | None = None,
) -> float:
    cool = float(replace_cooldown_sec() if cooldown_sec is None else cooldown_sec)
    return max(0.0, cool - (float(now) - float(placed_at)))


# --- backward-compatible helpers used by older tests ---


def load_consumed_id_sets(*, path: Path | None = None) -> dict[str, set[str]]:
    m = load_consumed_map(path=path)
    return {sym: set(bucket.keys()) for sym, bucket in m.items()}
