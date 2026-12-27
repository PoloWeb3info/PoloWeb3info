"""Pause Binance REST calls after HTTP 429 or 418 until Retry-After or the ban end."""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

_lock = threading.Lock()
_until = 0.0
_status = 0
_BANNED_UNTIL = re.compile(r"banned until (\d+)", re.I)


class BinancePaused(RuntimeError):
    """Raised instead of sending a request while the pause is active."""


def reset() -> None:
    global _until, _status
    with _lock:
        _until = 0.0
        _status = 0


def paused(now: float | None = None) -> bool:
    stamp = time.time() if now is None else now
    with _lock:
        return stamp < _until


def pause_until() -> float:
    with _lock:
        return _until


def pause_status() -> int:
    with _lock:
        return _status


def pause_message(now: float | None = None) -> str:
    stamp = time.time() if now is None else now
    with _lock:
        until = _until
        status = _status
    if stamp >= until or until <= 0:
        return ""
    from zoneinfo import ZoneInfo

    clock = datetime.fromtimestamp(until, ZoneInfo("Asia/Dhaka")).strftime("%H:%M:%S")
    return f"Binance requests paused until {clock} Asia/Dhaka ({status})"


def _until_from_response(status: int, headers, body: str, now: float) -> float:
    until = 0.0
    retry = ""
    if headers is not None:
        retry = str(headers.get("Retry-After") or headers.get("retry-after") or "")
    if retry:
        try:
            until = max(until, now + float(retry))
        except ValueError:
            try:
                parsed = parsedate_to_datetime(retry)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                until = max(until, parsed.timestamp())
            except Exception:
                pass
    match = _BANNED_UNTIL.search(body or "")
    if match:
        raw = int(match.group(1))
        stamp = raw / 1000.0 if raw > 10_000_000_000 else float(raw)
        until = max(until, stamp)
    if until <= now:
        until = now + (1800 if status == 418 else 60)
    return until


def note_limit(status: int, headers, body: str, now: float | None = None) -> None:
    if status not in {418, 429}:
        return
    stamp = time.time() if now is None else now
    until = _until_from_response(status, headers, body, stamp)
    global _until, _status
    with _lock:
        if until >= _until:
            _until = until
            _status = status


def check(protect: bool = False) -> None:
    if protect:
        return
    if paused():
        raise BinancePaused(pause_message())
