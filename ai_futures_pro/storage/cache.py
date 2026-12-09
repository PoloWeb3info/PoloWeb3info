"""Live cache + lightweight queue — Redis when REDIS_URL set, else memory."""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from typing import Any


class MemoryCache:
    def __init__(self) -> None:
        self._data: dict[str, tuple[Any, float | None]] = {}
        self._queues: dict[str, deque[str]] = {}
        self._lock = threading.Lock()
        self.backend = "memory"

    def get(self, key: str) -> Any | None:
        with self._lock:
            item = self._data.get(key)
            if not item:
                return None
            val, exp = item
            if exp is not None and time.time() > exp:
                del self._data[key]
                return None
            return val

    def set(self, key: str, value: Any, ttl_sec: float | None = None) -> None:
        exp = (time.time() + ttl_sec) if ttl_sec else None
        with self._lock:
            self._data[key] = (value, exp)

    def push(self, queue: str, value: Any) -> None:
        raw = json.dumps(value, default=str)
        with self._lock:
            self._queues.setdefault(queue, deque(maxlen=5000)).append(raw)

    def pop(self, queue: str) -> Any | None:
        with self._lock:
            q = self._queues.get(queue)
            if not q:
                return None
            return json.loads(q.popleft())

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "backend": self.backend,
                "keys": len(self._data),
                "queues": {k: len(v) for k, v in self._queues.items()},
            }


class RedisCache:
    """Optional Redis adapter. Falls back to MemoryCache if import/connect fails."""

    def __init__(self, url: str):
        import redis  # type: ignore

        self._r = redis.Redis.from_url(url, decode_responses=True)
        self._r.ping()
        self.backend = "redis"
        self._mem = MemoryCache()  # local mirror for non-JSON objects

    def get(self, key: str) -> Any | None:
        raw = self._r.get(key)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return raw

    def set(self, key: str, value: Any, ttl_sec: float | None = None) -> None:
        raw = json.dumps(value, default=str)
        if ttl_sec:
            self._r.setex(key, int(ttl_sec), raw)
        else:
            self._r.set(key, raw)

    def push(self, queue: str, value: Any) -> None:
        self._r.rpush(queue, json.dumps(value, default=str))

    def pop(self, queue: str) -> Any | None:
        raw = self._r.lpop(queue)
        return json.loads(raw) if raw else None

    def stats(self) -> dict[str, Any]:
        return {"backend": self.backend, "ping": True}


def build_cache(redis_url: str = "") -> MemoryCache | RedisCache:
    if not redis_url:
        return MemoryCache()
    try:
        return RedisCache(redis_url)
    except Exception:  # noqa: BLE001
        return MemoryCache()
