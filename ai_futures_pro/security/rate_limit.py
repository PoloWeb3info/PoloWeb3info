"""Login rate limit + brute-force protection — Step 8.1."""

from __future__ import annotations

import threading
import time
from typing import Any


class LoginBruteForceGuard:
    """Per-IP and per-username attempt windows with lockout."""

    name = "login_brute_force_guard_v1"

    def __init__(
        self,
        *,
        max_attempts: int = 5,
        window_sec: int = 900,
        lockout_sec: int = 900,
    ):
        self.max_attempts = max(1, int(max_attempts))
        self.window_sec = max(60, int(window_sec))
        self.lockout_sec = max(60, int(lockout_sec))
        self._lock = threading.RLock()
        # key -> list[ts]
        self._attempts: dict[str, list[float]] = {}
        # key -> lockout_until
        self._lockouts: dict[str, float] = {}

    def _prune(self, key: str, now: float) -> None:
        cut = now - self.window_sec
        self._attempts[key] = [t for t in self._attempts.get(key, []) if t >= cut]
        until = self._lockouts.get(key)
        if until is not None and until <= now:
            self._lockouts.pop(key, None)

    def status(self, *, ip: str, username: str) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            keys = [f"ip:{ip or 'unknown'}", f"user:{(username or '').lower() or 'unknown'}"]
            for k in keys:
                self._prune(k, now)
            blocked = []
            retry_after = 0.0
            for k in keys:
                until = self._lockouts.get(k)
                if until and until > now:
                    blocked.append(k)
                    retry_after = max(retry_after, until - now)
                elif len(self._attempts.get(k, [])) >= self.max_attempts:
                    blocked.append(k)
                    retry_after = max(retry_after, self.window_sec)
            return {
                "allowed": not blocked,
                "blocked_keys": blocked,
                "retry_after_sec": int(retry_after) if blocked else 0,
                "max_attempts": self.max_attempts,
                "window_sec": self.window_sec,
                "lockout_sec": self.lockout_sec,
            }

    def check(self, *, ip: str, username: str) -> dict[str, Any]:
        st = self.status(ip=ip, username=username)
        if not st["allowed"]:
            return {
                "ok": False,
                "error": "login_rate_limited",
                "retry_after_sec": st["retry_after_sec"],
                "brute_force_protection": True,
                **st,
            }
        return {"ok": True, **st}

    def record_failure(self, *, ip: str, username: str) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            out = {}
            for key in (f"ip:{ip or 'unknown'}", f"user:{(username or '').lower() or 'unknown'}"):
                self._prune(key, now)
                self._attempts.setdefault(key, []).append(now)
                if len(self._attempts[key]) >= self.max_attempts:
                    self._lockouts[key] = now + self.lockout_sec
                    out[key] = {"locked_until": self._lockouts[key], "attempts": len(self._attempts[key])}
                else:
                    out[key] = {
                        "attempts": len(self._attempts[key]),
                        "remaining": self.max_attempts - len(self._attempts[key]),
                    }
            return {"ok": True, "recorded": out, **self.status(ip=ip, username=username)}

    def record_success(self, *, ip: str, username: str) -> None:
        with self._lock:
            for key in (f"ip:{ip or 'unknown'}", f"user:{(username or '').lower() or 'unknown'}"):
                self._attempts.pop(key, None)
                self._lockouts.pop(key, None)
