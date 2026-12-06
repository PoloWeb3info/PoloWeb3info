"""Redis temporary market data + job coordination (Architecture C)."""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any


class RedisStore:
    def __init__(self, url: str | None = None) -> None:
        self.url = url or os.getenv("REDIS_URL") or ""
        self._client = None
        self.last_error = ""
        self.enabled = bool(self.url)

    def connect(self) -> bool:
        if not self.enabled:
            self.last_error = "REDIS_URL_not_set"
            return False
        try:
            import redis

            if self._client is None:
                self._client = redis.Redis.from_url(self.url, decode_responses=True)
            self._client.ping()
            self.last_error = ""
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            self._client = None
            return False

    def health(self) -> dict[str, Any]:
        ok = self.connect()
        info: dict[str, Any] = {}
        if ok and self._client is not None:
            try:
                info = {
                    "dbsize": int(self._client.dbsize()),
                    "ping": True,
                }
            except Exception as exc:  # noqa: BLE001
                ok = False
                self.last_error = str(exc)
        return {"ok": ok, "enabled": self.enabled, "error": self.last_error or None, **info}

    def cache_market(self, symbol: str, *, ticker: dict, book: dict, ttl_sec: int = 30) -> None:
        if not self.connect() or self._client is None:
            return
        pipe = self._client.pipeline()
        pipe.setex(f"market:{symbol}:ticker", ttl_sec, json.dumps(ticker))
        pipe.setex(f"market:{symbol}:book", ttl_sec, json.dumps(book))
        pipe.setex(f"market:{symbol}:updated_at", ttl_sec, str(time.time()))
        pipe.execute()

    def get_market(self, symbol: str) -> dict[str, Any]:
        if not self.connect() or self._client is None:
            return {}
        ticker = self._client.get(f"market:{symbol}:ticker")
        book = self._client.get(f"market:{symbol}:book")
        return {
            "ticker": json.loads(ticker) if ticker else None,
            "book": json.loads(book) if book else None,
        }

    def enqueue_job(self, queue: str, payload: dict[str, Any]) -> str:
        job_id = str(uuid.uuid4())
        if not self.connect() or self._client is None:
            return job_id
        body = json.dumps({"id": job_id, "ts": time.time(), "payload": payload})
        self._client.lpush(f"jobs:{queue}", body)
        return job_id

    def dequeue_job(self, queue: str, timeout_sec: int = 1) -> dict[str, Any] | None:
        if not self.connect() or self._client is None:
            return None
        item = self._client.brpop(f"jobs:{queue}", timeout=timeout_sec)
        if not item:
            return None
        _, raw = item
        return json.loads(raw)

    def acquire_lock(self, name: str, ttl_sec: int = 10, owner: str | None = None) -> str | None:
        if not self.connect() or self._client is None:
            return None
        token = owner or str(uuid.uuid4())
        ok = self._client.set(f"jobs:lock:{name}", token, nx=True, ex=ttl_sec)
        return token if ok else None

    def release_lock(self, name: str, token: str) -> bool:
        if not self.connect() or self._client is None:
            return False
        key = f"jobs:lock:{name}"
        cur = self._client.get(key)
        if cur == token:
            self._client.delete(key)
            return True
        return False

    def heartbeat(self, worker: str, ttl_sec: int = 30) -> None:
        if not self.connect() or self._client is None:
            return
        self._client.setex(f"jobs:heartbeat:{worker}", ttl_sec, str(time.time()))
