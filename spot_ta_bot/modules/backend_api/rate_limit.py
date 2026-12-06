"""Appropriate rate limiting for internal admin API (PRD §19)."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any


@dataclass
class ApiRateLimitConfig:
    max_requests_per_minute: int = 120
    max_mutations_per_minute: int = 30


class ApiRateLimiter:
    def __init__(self, cfg: ApiRateLimitConfig | None = None) -> None:
        self.cfg = cfg or ApiRateLimitConfig()
        self._lock = threading.RLock()
        self._hits: list[tuple[float, str]] = []
        self._blocks: list[dict[str, Any]] = []

    def _prune(self, now: float) -> None:
        self._hits = [(t, k) for t, k in self._hits if now - t < 60.0]

    def allow(self, *, key: str = "admin", mutating: bool = False) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._prune(now)
            total = len(self._hits)
            mut = sum(1 for _, k in self._hits if k.endswith(":mut"))
            if total >= self.cfg.max_requests_per_minute:
                decision = {
                    "ok": False,
                    "allowed": False,
                    "reason": "rate_limit_requests_per_minute",
                    "limit": self.cfg.max_requests_per_minute,
                }
                self._blocks.append({**decision, "ts": now})
                self._blocks = self._blocks[-40:]
                return decision
            if mutating and mut >= self.cfg.max_mutations_per_minute:
                decision = {
                    "ok": False,
                    "allowed": False,
                    "reason": "rate_limit_mutations_per_minute",
                    "limit": self.cfg.max_mutations_per_minute,
                }
                self._blocks.append({**decision, "ts": now})
                self._blocks = self._blocks[-40:]
                return decision
            tag = f"{key}:mut" if mutating else f"{key}:read"
            self._hits.append((now, tag))
            return {
                "ok": True,
                "allowed": True,
                "used_1m": total + 1,
                "mutations_1m": mut + (1 if mutating else 0),
                "budget_requests": self.cfg.max_requests_per_minute,
                "budget_mutations": self.cfg.max_mutations_per_minute,
            }

    def as_dict(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._prune(now)
            return {
                "used_1m": len(self._hits),
                "mutations_1m": sum(1 for _, k in self._hits if k.endswith(":mut")),
                "budget_requests": self.cfg.max_requests_per_minute,
                "budget_mutations": self.cfg.max_mutations_per_minute,
                "recent_blocks": list(self._blocks[-10:]),
            }


_GLOBAL = ApiRateLimiter()


def global_limiter() -> ApiRateLimiter:
    return _GLOBAL
