"""Live entries from a volume-spike signal. Orders stay off until the master switch is on."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

TRADE_WINDOW_SEC = 5.0
MAX_CHASE = 0.003
MAX_SPREAD = 0.0015
STOP_USD = 0.20
TAKE_USD = 0.60
MARGIN_USD = 3.0
LEVERAGE = 10
MAX_OPEN = 8


def trade_switch_on(path: Path) -> bool:
    """Master switch. Missing or unreadable means off."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    return bool(isinstance(raw, dict) and raw.get("enabled") is True)


def exit_dollars(path: Path) -> tuple[float, float]:
    """Stop and target dollars for a new trade. Missing or unreadable keeps 0.20 and 0.60."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        stop = float(raw.get("stop_usd"))
        take = float(raw.get("take_usd"))
    except Exception:
        return STOP_USD, TAKE_USD
    if not (0 < stop <= 5 and 0 < take <= 20 and take > stop):
        return STOP_USD, TAKE_USD
    return stop, take


def side_trade_on(path: Path, side: str) -> bool:
    """BUY trades default on. SELL trades stay off unless the saved file clearly turns them on.

    A sides file that exists but cannot be read turns both sides off.
    """
    side = str(side or "").upper()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return False
        if not isinstance(raw, dict):
            return False
    else:
        raw = None
    if raw is None:
        return side == "LONG"
    if side == "SHORT":
        return raw.get("sell") is True
    if side == "LONG":
        return raw.get("buy") is not False
    return False


def dollar_exits(side: str, fill: float, qty: float, tick: str, stop_usd: float = STOP_USD, take_usd: float = TAKE_USD) -> tuple[str, str]:
    """Stop and target prices whose distance times filled quantity is the dollar exit."""
    from trend_bot.live import _floor_step

    if fill <= 0 or qty <= 0:
        return "0", "0"
    stop_dist = float(stop_usd) / float(qty)
    take_dist = float(take_usd) / float(qty)
    if side == "LONG":
        stop = fill - stop_dist
        take = fill + take_dist
    else:
        stop = fill + stop_dist
        take = fill - take_dist
    return _floor_step(stop, tick), _floor_step(take, tick)


def dollar_value(fill: float, exit_price: float, qty: float) -> float:
    return abs(float(fill) - float(exit_price)) * float(qty)


class TradeLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, row: dict) -> None:
        row = dict(row)
        row.setdefault("at", time.time())
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


class SignalOrders:
    """One order per live signal. A restart, a retry, or a second event cannot send it twice."""

    def __init__(self, path: Path, log: TradeLog) -> None:
        self.path = path
        self.log = log
        self.seen: set[str] = set()
        self.intents: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return
        self.seen = set(raw.get("seen") or [])
        self.intents = dict(raw.get("intents") or {})

    def save(self) -> None:
        with self._lock:
            self._save_locked()

    def _save_locked(self) -> None:
        payload = {"seen": sorted(self.seen), "intents": self.intents}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        tmp.replace(self.path)

    def remember(self, signal_id: str) -> None:
        with self._lock:
            self.seen.add(signal_id)
            self._save_locked()

    def claim(self, signal_id: str) -> bool:
        """True only for the first claim. The claim is saved before any order."""
        with self._lock:
            if signal_id in self.seen or signal_id in self.intents:
                return False
            self.seen.add(signal_id)
            self.intents[signal_id] = {"status": "claimed", "at": time.time()}
            self._save_locked()
            return True

    def finish(self, signal_id: str, status: str) -> None:
        with self._lock:
            self.intents.pop(signal_id, None)
            self.seen.add(signal_id)
            self._save_locked()
        self.log.write({"signal_id": signal_id, "status": status})


def skip_reason(
    *,
    switch_on: bool,
    started_at: float,
    trigger_time: float,
    now: float,
    signal_price: float,
    last_price: float,
    bid: float,
    ask: float,
    stream_age: float,
    paused: bool,
    slots: int,
    min_reason: str,
) -> str:
    """Empty when this fresh signal may be ordered. Otherwise the skip reason."""
    if not switch_on:
        return "master switch off"
    if paused:
        return "exchange pause"
    if trigger_time < started_at:
        return "signal existed before startup"
    if now - trigger_time > TRADE_WINDOW_SEC:
        return "signal missed, older than a few seconds"
    if stream_age > TRADE_WINDOW_SEC:
        return "stream data stale"
    if signal_price <= 0 or last_price <= 0:
        return "price missing"
    if abs(last_price / signal_price - 1.0) > MAX_CHASE:
        return "price already moved away from the signal"
    if bid <= 0 or ask <= 0 or ask < bid:
        return "spread missing"
    mid = (bid + ask) / 2.0
    if mid <= 0 or (ask - bid) / mid > MAX_SPREAD:
        return "spread too wide"
    if slots <= 0:
        return "8-trade limit"
    if min_reason:
        return min_reason
    return ""
