"""Request-weight aware rate limiter (PRD §17).

Do not poll every endpoint continuously — prefer WebSocket for realtime;
REST for init / recovery / historical / reconciliation only.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RateLimitConfig:
    max_used_weight_1m: int = 1100  # soft budget under typical 1200/min IP limit
    min_interval_sec_by_usage: dict[str, float] = field(
        default_factory=lambda: {
            "realtime_market_data": 9999.0,  # never REST-poll for realtime
            "initialization_and_filters": 30.0,
            "initialization_and_reconciliation": 5.0,
            "historical_and_recovery": 1.0,
            "recovery_and_reconciliation": 2.0,
            "execution": 0.05,
        }
    )


class RateLimiter:
    def __init__(self, cfg: RateLimitConfig | None = None) -> None:
        self.cfg = cfg or RateLimitConfig()
        self._lock = threading.RLock()
        self._last_call: dict[str, float] = {}
        self._used_weight_window: list[tuple[float, int]] = []
        self._header_used_weight: int | None = None
        self._blocked: list[dict[str, Any]] = []

    def note_weight(self, weight: int, *, from_header: int | None = None) -> None:
        now = time.time()
        with self._lock:
            if from_header is not None:
                self._header_used_weight = int(from_header)
            self._used_weight_window.append((now, int(weight)))
            self._used_weight_window = [(t, w) for t, w in self._used_weight_window if now - t < 60.0]

    def used_weight_1m(self) -> int:
        now = time.time()
        with self._lock:
            self._used_weight_window = [(t, w) for t, w in self._used_weight_window if now - t < 60.0]
            local = sum(w for _, w in self._used_weight_window)
            if self._header_used_weight is not None:
                return max(local, self._header_used_weight)
            return local

    def allow(
        self,
        *,
        endpoint_id: str,
        usage: str,
        weight: int,
        force: bool = False,
    ) -> dict[str, Any]:
        """Return allow decision. Continuous realtime REST polling is refused."""
        if usage == "realtime_market_data" and not force:
            decision = {
                "ok": False,
                "allowed": False,
                "reason": "use_websocket_for_realtime_do_not_poll_rest",
                "endpoint_id": endpoint_id,
            }
            with self._lock:
                self._blocked.append({**decision, "ts": time.time()})
                self._blocked = self._blocked[-50:]
            return decision

        now = time.time()
        min_iv = float(self.cfg.min_interval_sec_by_usage.get(usage, 1.0))
        with self._lock:
            last = self._last_call.get(endpoint_id, 0.0)
            if not force and (now - last) < min_iv:
                decision = {
                    "ok": False,
                    "allowed": False,
                    "reason": "min_interval_not_elapsed",
                    "endpoint_id": endpoint_id,
                    "retry_after_sec": round(min_iv - (now - last), 3),
                    "usage": usage,
                }
                self._blocked.append({**decision, "ts": now})
                self._blocked = self._blocked[-50:]
                return decision

            used = self.used_weight_1m()
            if used + int(weight) > self.cfg.max_used_weight_1m and not force:
                decision = {
                    "ok": False,
                    "allowed": False,
                    "reason": "request_weight_budget_exceeded",
                    "endpoint_id": endpoint_id,
                    "used_weight_1m": used,
                    "budget": self.cfg.max_used_weight_1m,
                }
                self._blocked.append({**decision, "ts": now})
                self._blocked = self._blocked[-50:]
                return decision

            self._last_call[endpoint_id] = now
            used_after = self.used_weight_1m()

        return {
            "ok": True,
            "allowed": True,
            "endpoint_id": endpoint_id,
            "usage": usage,
            "weight": weight,
            "used_weight_1m": used_after,
        }

    def as_dict(self) -> dict[str, Any]:
        return {
            "used_weight_1m": self.used_weight_1m(),
            "header_used_weight": self._header_used_weight,
            "budget": self.cfg.max_used_weight_1m,
            "recent_blocks": list(self._blocked[-10:]),
            "policy": "websocket_realtime_rest_init_recovery_history_reconcile",
        }
