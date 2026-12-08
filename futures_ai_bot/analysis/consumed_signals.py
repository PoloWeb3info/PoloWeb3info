"""Durable signal place ledger — hard one-place per 4h ``signal_id`` by default.

After a successful place, that ``signal_id`` stays consumed until a **new**
4h arm id appears. Soft 10m re-entry is off when ``HARD_ONE_PLACE_PER_SIGNAL=1``
(default). Legacy soft window remains available only if that flag is explicitly
disabled (then ``SIGNAL_REPLACE_COOLDOWN_SEC`` applies).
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

# Legacy soft window (only when HARD_ONE_PLACE_PER_SIGNAL=0)
DEFAULT_REPLACE_COOLDOWN_SEC = 600


def hard_one_place_per_signal() -> bool:
    """True (default): consumed signal_ids never soft-reopen."""
    raw = os.getenv("HARD_ONE_PLACE_PER_SIGNAL")
    if raw is None or not str(raw).strip():
        return True
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def replace_cooldown_sec() -> float:
    """Post-place hard window when soft re-entry mode is enabled.

    In hard one-place mode this value is unused for blocking (ledger = forever).
    """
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
        "hard_one_place": hard_one_place_per_signal(),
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
    hard_one_place: bool | None = None,
) -> set[str]:
    """Ids that must not re-arm / re-place.

    Hard one-place mode: every ledger id for the symbol.
    Soft mode: ids still inside the post-place cooldown window.
    """
    hard = hard_one_place_per_signal() if hard_one_place is None else bool(hard_one_place)
    sym = str(symbol or "").upper()
    bucket = (by_symbol or {}).get(sym) or {}
    if hard:
        return set(bucket.keys())
    cool = float(replace_cooldown_sec() if cooldown_sec is None else cooldown_sec)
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
    hard_one_place: bool | None = None,
) -> set[str]:
    """Ids past the hard window but still on the ledger (soft recheck).

    Empty when hard one-place mode is on.
    """
    hard = hard_one_place_per_signal() if hard_one_place is None else bool(hard_one_place)
    if hard:
        return set()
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
    hard_one_place: bool | None = None,
) -> float:
    hard = hard_one_place_per_signal() if hard_one_place is None else bool(hard_one_place)
    if hard:
        return 0.0  # permanent until new signal_id — no timed remaining
    cool = float(replace_cooldown_sec() if cooldown_sec is None else cooldown_sec)
    return max(0.0, cool - (float(now) - float(placed_at)))


# --- backward-compatible helpers used by older tests ---


def load_consumed_id_sets(*, path: Path | None = None) -> dict[str, set[str]]:
    m = load_consumed_map(path=path)
    return {sym: set(bucket.keys()) for sym, bucket in m.items()}
