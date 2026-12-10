"""Lightweight in-process event bus (Redis Streams optional later)."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class Event:
    name: str
    payload: dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class EventBus:
    def __init__(self, history: int = 200):
        self._subs: dict[str, list[Callable[[Event], None]]] = defaultdict(list)
        self._history: deque[Event] = deque(maxlen=history)
        self._lock = threading.Lock()

    def subscribe(self, name: str, handler: Callable[[Event], None]) -> None:
        with self._lock:
            self._subs[name].append(handler)

    def publish(self, name: str, payload: dict[str, Any] | None = None) -> Event:
        ev = Event(name=name, payload=payload or {})
        with self._lock:
            self._history.append(ev)
            handlers = list(self._subs.get(name, []))
            handlers.extend(self._subs.get("*", []))
        for h in handlers:
            try:
                h(ev)
            except Exception:  # noqa: BLE001 — bus must not die on handler faults
                pass
        return ev

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._history)[-limit:]
        return [e.to_dict() for e in items]
