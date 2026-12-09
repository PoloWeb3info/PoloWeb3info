"""Step 8.3 — WebSocket Reliability.

শুধু WebSocket থাকলেই নিরাপদ নয়। Required controls:

1. Automatic Reconnection
2. Heartbeat
3. Sequence/Gap Detection
4. Duplicate Event Filtering
5. REST Snapshot Reconciliation
6. Private Order Stream
7. Account State Recovery
8. Connection Health Monitoring

Critical: WebSocket বন্ধ হলে Bot ভুল Price বা পুরোনো Position Data
দিয়ে নতুন Trade করবে না।
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from copy import deepcopy
from typing import Any, Callable


WS_RELIABILITY_FEATURES = (
    "automatic_reconnection",
    "heartbeat",
    "sequence_gap_detection",
    "duplicate_event_filtering",
    "rest_snapshot_reconciliation",
    "private_order_stream",
    "account_state_recovery",
    "connection_health_monitoring",
)


def _now() -> float:
    return time.time()


class _BoundedSet:
    """Insertion-ordered set with max size (duplicate event filter)."""

    def __init__(self, maxlen: int = 5000):
        self.maxlen = max(64, int(maxlen))
        self._data: OrderedDict[str, None] = OrderedDict()

    def add(self, key: str) -> bool:
        """Return True if newly added, False if duplicate."""
        if key in self._data:
            self._data.move_to_end(key)
            return False
        self._data[key] = None
        while len(self._data) > self.maxlen:
            self._data.popitem(last=False)
        return True

    def __contains__(self, key: str) -> bool:
        return key in self._data

    def __len__(self) -> int:
        return len(self._data)


class WebSocketReliability:
    """Paper-first WS reliability controller — gates trading on stream health."""

    name = "websocket_reliability_v1"

    def __init__(
        self,
        *,
        heartbeat_interval_sec: float = 15.0,
        heartbeat_timeout_sec: float = 45.0,
        max_mark_age_sec: float = 30.0,
        reconnect_base_sec: float = 1.0,
        reconnect_max_sec: float = 60.0,
        dedupe_capacity: int = 5000,
        paper_mode: bool = True,
    ):
        self.heartbeat_interval_sec = float(heartbeat_interval_sec)
        self.heartbeat_timeout_sec = float(heartbeat_timeout_sec)
        self.max_mark_age_sec = float(max_mark_age_sec)
        self.reconnect_base_sec = float(reconnect_base_sec)
        self.reconnect_max_sec = float(reconnect_max_sec)
        self.paper_mode = bool(paper_mode)
        self._lock = threading.RLock()
        self._seen_events = _BoundedSet(dedupe_capacity)
        self._marks: dict[str, dict[str, Any]] = {}
        self._private_orders: list[dict[str, Any]] = []
        self._account: dict[str, Any] = {}
        self._state: dict[str, Any] = {
            "connected": False,
            "connecting": False,
            "stream": None,
            "private_stream": None,
            "started_at": None,
            "connected_at": None,
            "disconnected_at": None,
            "last_message_at": None,
            "last_ping_at": None,
            "last_pong_at": None,
            "last_seq": None,
            "expected_seq": None,
            "gap_count": 0,
            "last_gap": None,
            "unresolved_gap": False,
            "duplicate_filtered": 0,
            "reconnect_count": 0,
            "reconnect_attempts": 0,
            "next_reconnect_at": None,
            "reconnect_delay_sec": self.reconnect_base_sec,
            "reconciling": False,
            "last_reconcile": None,
            "last_account_recovery": None,
            "block_reason": "ws_not_connected",
            "events": [],
        }

    # ---- connection lifecycle -------------------------------------------

    def connect(
        self,
        *,
        stream: str = "public:markPrice",
        private_stream: str = "private:order",
        simulated: bool | None = None,
    ) -> dict[str, Any]:
        sim = self.paper_mode if simulated is None else bool(simulated)
        with self._lock:
            now = _now()
            self._state["connecting"] = False
            self._state["connected"] = True
            self._state["stream"] = stream
            self._state["private_stream"] = private_stream
            self._state["started_at"] = self._state["started_at"] or now
            self._state["connected_at"] = now
            self._state["disconnected_at"] = None
            self._state["last_message_at"] = now
            self._state["last_pong_at"] = now
            self._state["last_ping_at"] = now
            self._state["unresolved_gap"] = False
            self._state["block_reason"] = None
            self._state["next_reconnect_at"] = None
            self._state["reconnect_delay_sec"] = self.reconnect_base_sec
            # Reset sequence baseline on fresh connect
            self._state["last_seq"] = 0
            self._state["expected_seq"] = 1
            self._note("connected", stream=stream, private_stream=private_stream, simulated=sim)
            return self._health_unlocked()

    def disconnect(self, reason: str = "disconnect") -> dict[str, Any]:
        with self._lock:
            now = _now()
            was = bool(self._state["connected"])
            self._state["connected"] = False
            self._state["connecting"] = False
            self._state["disconnected_at"] = now
            self._state["block_reason"] = f"websocket_disconnected:{reason}"
            # Stale marks must not drive new trades
            for sym, row in self._marks.items():
                row["trusted"] = False
                row["stale_reason"] = "websocket_disconnected"
            self._schedule_reconnect_unlocked()
            self._note("disconnected", reason=reason, was_connected=was)
            return self._health_unlocked()

    def _schedule_reconnect_unlocked(self) -> None:
        delay = float(self._state["reconnect_delay_sec"] or self.reconnect_base_sec)
        self._state["next_reconnect_at"] = _now() + delay
        self._state["connecting"] = True
        self._note("reconnect_scheduled", delay_sec=delay)

    def attempt_reconnect(self) -> dict[str, Any]:
        """Automatic reconnection attempt (exponential backoff)."""
        with self._lock:
            if self._state["connected"]:
                return {"ok": True, "already_connected": True, **self._health_unlocked()}
            self._state["reconnect_attempts"] = int(self._state["reconnect_attempts"]) + 1
            self._state["reconnect_count"] = int(self._state["reconnect_count"]) + 1
            delay = float(self._state["reconnect_delay_sec"] or self.reconnect_base_sec)
            # Successful paper reconnect
            health = self.connect(
                stream=self._state.get("stream") or "public:markPrice",
                private_stream=self._state.get("private_stream") or "private:order",
            )
            # Backoff grows only on failures — reset on success
            self._state["reconnect_delay_sec"] = self.reconnect_base_sec
            self._state["next_reconnect_at"] = None
            self._note(
                "reconnected",
                attempt=self._state["reconnect_attempts"],
                previous_delay_sec=delay,
            )
            return {"ok": True, "reconnected": True, **health}

    def on_reconnect_failed(self, error: str) -> dict[str, Any]:
        with self._lock:
            delay = min(
                self.reconnect_max_sec,
                max(
                    self.reconnect_base_sec,
                    float(self._state["reconnect_delay_sec"] or self.reconnect_base_sec) * 2,
                ),
            )
            self._state["reconnect_delay_sec"] = delay
            self._state["connected"] = False
            self._state["block_reason"] = f"reconnect_failed:{error}"
            self._schedule_reconnect_unlocked()
            self._note("reconnect_failed", error=error, next_delay_sec=delay)
            return self._health_unlocked()

    # ---- heartbeat ------------------------------------------------------

    def send_ping(self) -> dict[str, Any]:
        with self._lock:
            now = _now()
            self._state["last_ping_at"] = now
            self._note("ping", ts=now)
            if not self._state["connected"]:
                return {"ok": False, "error": "not_connected"}
            # Paper streams auto-pong
            if self.paper_mode:
                return self._on_pong_unlocked(now)
            return {"ok": True, "awaiting_pong": True, "ts": now}

    def on_pong(self) -> dict[str, Any]:
        with self._lock:
            return self._on_pong_unlocked(_now())

    def _on_pong_unlocked(self, ts: float) -> dict[str, Any]:
        self._state["last_pong_at"] = ts
        self._state["last_message_at"] = ts
        self._note("pong", ts=ts)
        return {"ok": True, "pong_at": ts}

    def heartbeat_ok(self) -> bool:
        with self._lock:
            return self._heartbeat_ok_unlocked()

    def _heartbeat_ok_unlocked(self) -> bool:
        if not self._state["connected"]:
            return False
        last = self._state.get("last_pong_at") or self._state.get("last_message_at")
        if last is None:
            return False
        return (_now() - float(last)) <= self.heartbeat_timeout_sec

    # ---- sequence / gap / duplicate -------------------------------------

    def ingest_event(
        self,
        *,
        event_id: str,
        seq: int | None = None,
        stream: str = "public",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Ingest a WS event with duplicate filter + sequence gap detection."""
        with self._lock:
            if not self._state["connected"]:
                return {
                    "ok": False,
                    "accepted": False,
                    "error": "not_connected",
                    "trading_allowed": False,
                }
            eid = str(event_id or "").strip()
            if not eid:
                return {"ok": False, "accepted": False, "error": "empty_event_id"}
            if not self._seen_events.add(eid):
                self._state["duplicate_filtered"] = int(self._state["duplicate_filtered"]) + 1
                self._note("duplicate_filtered", event_id=eid, stream=stream)
                return {
                    "ok": True,
                    "accepted": False,
                    "duplicate": True,
                    "event_id": eid,
                    "rule": "duplicate_event_filtering",
                }

            now = _now()
            self._state["last_message_at"] = now
            gap_info = None
            if seq is not None:
                seq_i = int(seq)
                expected = self._state.get("expected_seq")
                last = self._state.get("last_seq")
                if expected is not None and seq_i > int(expected):
                    # Gap detected
                    self._state["gap_count"] = int(self._state["gap_count"]) + 1
                    self._state["unresolved_gap"] = True
                    self._state["block_reason"] = "sequence_gap_detected"
                    gap_info = {
                        "expected": int(expected),
                        "got": seq_i,
                        "last_seq": last,
                    }
                    self._state["last_gap"] = {**gap_info, "ts": now}
                    self._note("sequence_gap", **gap_info)
                self._state["last_seq"] = seq_i
                self._state["expected_seq"] = seq_i + 1

            body = deepcopy(payload or {})
            # Route private order stream
            if stream.startswith("private:") or stream in {"order", "userData", "account"}:
                self._ingest_private_unlocked(stream, body, event_id=eid, seq=seq)

            # Mark price updates
            if "mark_price" in body or "markPrice" in body:
                sym = str(body.get("symbol") or body.get("s") or "").upper()
                px = body.get("mark_price", body.get("markPrice"))
                if sym and px is not None:
                    self._update_mark_unlocked(sym, float(px), ts=now, source="websocket")

            return {
                "ok": True,
                "accepted": True,
                "duplicate": False,
                "event_id": eid,
                "seq": seq,
                "gap": gap_info,
                "needs_reconcile": bool(gap_info),
            }

    def _ingest_private_unlocked(
        self,
        stream: str,
        body: dict[str, Any],
        *,
        event_id: str,
        seq: int | None,
    ) -> None:
        row = {
            "ts": _now(),
            "event_id": event_id,
            "seq": seq,
            "stream": stream,
            "payload": body,
        }
        self._private_orders.append(row)
        self._private_orders = self._private_orders[-200:]
        if "account" in body or stream.endswith("account"):
            acct = body.get("account") if isinstance(body.get("account"), dict) else body
            self._account.update({k: v for k, v in acct.items() if k != "payload"})
        self._note("private_order_stream_event", event_id=event_id, stream=stream)

    # ---- marks / freshness ----------------------------------------------

    def _update_mark_unlocked(
        self, symbol: str, price: float, *, ts: float, source: str
    ) -> None:
        self._marks[symbol] = {
            "symbol": symbol,
            "price": float(price),
            "ts": float(ts),
            "source": source,
            "trusted": bool(self._state["connected"]) and source == "websocket",
        }

    def update_mark(self, symbol: str, price: float, *, source: str = "websocket") -> None:
        with self._lock:
            self._update_mark_unlocked(symbol.upper(), float(price), ts=_now(), source=source)

    def get_mark(self, symbol: str) -> dict[str, Any] | None:
        """Return mark only if trusted and fresh — else None (do not trade on it)."""
        with self._lock:
            row = self._marks.get(symbol.upper())
            if not row:
                return None
            age = _now() - float(row["ts"])
            trusted = bool(row.get("trusted")) and self._state["connected"]
            fresh = age <= self.max_mark_age_sec
            if not trusted or not fresh:
                return {
                    "symbol": symbol.upper(),
                    "price": row["price"],
                    "age_sec": round(age, 3),
                    "trusted": False,
                    "fresh": fresh,
                    "usable_for_trading": False,
                    "reason": row.get("stale_reason")
                    or ("stale_mark" if not fresh else "untrusted_mark"),
                }
            return {
                "symbol": symbol.upper(),
                "price": row["price"],
                "age_sec": round(age, 3),
                "trusted": True,
                "fresh": True,
                "usable_for_trading": True,
                "source": row.get("source"),
            }

    # ---- REST snapshot reconciliation -----------------------------------

    def reconcile_rest(
        self,
        *,
        trigger: str,
        positions: list[dict[str, Any]] | None = None,
        orders: list[dict[str, Any]] | None = None,
        account: dict[str, Any] | None = None,
        marks: dict[str, float] | None = None,
        resolve_gap: bool = True,
    ) -> dict[str, Any]:
        """Reconcile local WS view against REST snapshots (source of truth)."""
        with self._lock:
            self._state["reconciling"] = True
            self._state["block_reason"] = f"rest_reconcile:{trigger}"
        try:
            now = _now()
            marks = marks or {}
            with self._lock:
                for sym, px in marks.items():
                    # REST marks restore price visibility but remain untrusted
                    # for *new* trades until WS heartbeat proves live again.
                    self._update_mark_unlocked(
                        str(sym).upper(), float(px), ts=now, source="rest_reconcile"
                    )
                    self._marks[str(sym).upper()]["trusted"] = False
                    self._marks[str(sym).upper()]["stale_reason"] = (
                        "rest_snapshot_not_live_ws"
                    )
                if account:
                    self._account = deepcopy(account)
                if resolve_gap:
                    self._state["unresolved_gap"] = False
                    if self._state.get("last_seq") is not None:
                        self._state["expected_seq"] = int(self._state["last_seq"]) + 1
                report = {
                    "ok": True,
                    "step": "8.3",
                    "trigger": trigger,
                    "ts": now,
                    "positions_n": len(positions or []),
                    "orders_n": len(orders or []),
                    "marks_n": len(marks),
                    "account_keys": sorted(self._account.keys()),
                    "gap_resolved": bool(resolve_gap),
                    "rule": "rest_is_source_of_truth_during_gap_or_disconnect",
                }
                self._state["last_reconcile"] = report
                self._note("rest_reconcile", trigger=trigger, marks_n=len(marks))
                return deepcopy(report)
        finally:
            with self._lock:
                self._state["reconciling"] = False
                if self._state["connected"] and self._heartbeat_ok_unlocked():
                    if not self._state["unresolved_gap"]:
                        self._state["block_reason"] = None

    def recover_account_state(
        self,
        *,
        trigger: str,
        account: dict[str, Any],
        positions: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Account State Recovery after disconnect / restart."""
        with self._lock:
            self._account = deepcopy(account or {})
            report = {
                "ok": True,
                "step": "8.3",
                "trigger": trigger,
                "ts": _now(),
                "account": {
                    k: self._account.get(k)
                    for k in (
                        "capital",
                        "available_margin",
                        "used_margin",
                        "wallet_balance",
                        "unrealized_pnl",
                    )
                    if k in self._account
                },
                "positions_n": len(positions or []),
                "rule": "account_state_recovered_from_rest_not_stale_ws_cache",
            }
            self._state["last_account_recovery"] = report
            self._note("account_state_recovery", trigger=trigger)
            return deepcopy(report)

    # ---- health / trading gate ------------------------------------------

    def tick(self) -> dict[str, Any]:
        """Connection health monitoring tick — heartbeat + auto-reconnect."""
        with self._lock:
            now = _now()
            actions: list[str] = []
            if self._state["connected"]:
                last_ping = self._state.get("last_ping_at")
                if last_ping is None or (now - float(last_ping)) >= self.heartbeat_interval_sec:
                    # release lock briefly via send_ping path
                    pass
            health = self._health_unlocked()

        if health.get("connected"):
            last_ping = health.get("last_ping_at")
            if last_ping is None or (now - float(last_ping or 0)) >= self.heartbeat_interval_sec:
                self.send_ping()
                actions.append("heartbeat_ping")

        health = self.health()
        if health.get("connected") and not health.get("heartbeat_ok"):
            # Heartbeat timeout → treat as disconnect
            self.disconnect(reason="heartbeat_timeout")
            actions.append("heartbeat_timeout_disconnect")
            health = self.health()

        if (
            not health.get("connected")
            and health.get("next_reconnect_at") is not None
            and now >= float(health["next_reconnect_at"])
        ):
            self.attempt_reconnect()
            actions.append("automatic_reconnection")
            health = self.health()

        health["tick_actions"] = actions
        return health

    def trading_allowed(self) -> bool:
        with self._lock:
            return self._trading_allowed_unlocked()

    def _trading_allowed_unlocked(self) -> bool:
        if not self._state["connected"]:
            return False
        if self._state["reconciling"]:
            return False
        if self._state["unresolved_gap"]:
            return False
        if not self._heartbeat_ok_unlocked():
            return False
        if self._state.get("block_reason"):
            # connected + healthy clears block_reason; if set, block
            return False
        return True

    def trade_gate(self) -> dict[str, Any]:
        with self._lock:
            allowed = self._trading_allowed_unlocked()
            reason = None
            if not allowed:
                if not self._state["connected"]:
                    reason = self._state.get("block_reason") or "websocket_disconnected"
                elif self._state["reconciling"]:
                    reason = "rest_reconcile_in_progress"
                elif self._state["unresolved_gap"]:
                    reason = "sequence_gap_unresolved"
                elif not self._heartbeat_ok_unlocked():
                    reason = "heartbeat_stale"
                else:
                    reason = self._state.get("block_reason") or "ws_unhealthy"
            return {
                "allowed": allowed,
                "connected": bool(self._state["connected"]),
                "heartbeat_ok": self._heartbeat_ok_unlocked(),
                "reconciling": bool(self._state["reconciling"]),
                "unresolved_gap": bool(self._state["unresolved_gap"]),
                "block_reason": reason,
                "rule": "no_new_trades_on_stale_ws_price_or_position_data",
            }

    def _health_unlocked(self) -> dict[str, Any]:
        now = _now()
        last_msg = self._state.get("last_message_at")
        return {
            "ok": True,
            "step": "8.3",
            "engine": self.name,
            "features": list(WS_RELIABILITY_FEATURES),
            "connected": bool(self._state["connected"]),
            "connecting": bool(self._state["connecting"]),
            "stream": self._state.get("stream"),
            "private_stream": self._state.get("private_stream"),
            "paper_mode": self.paper_mode,
            "heartbeat_ok": self._heartbeat_ok_unlocked(),
            "heartbeat_interval_sec": self.heartbeat_interval_sec,
            "heartbeat_timeout_sec": self.heartbeat_timeout_sec,
            "last_message_at": last_msg,
            "last_message_age_sec": (
                round(now - float(last_msg), 3) if last_msg is not None else None
            ),
            "last_ping_at": self._state.get("last_ping_at"),
            "last_pong_at": self._state.get("last_pong_at"),
            "last_seq": self._state.get("last_seq"),
            "expected_seq": self._state.get("expected_seq"),
            "gap_count": int(self._state["gap_count"]),
            "unresolved_gap": bool(self._state["unresolved_gap"]),
            "last_gap": deepcopy(self._state.get("last_gap")),
            "duplicate_filtered": int(self._state["duplicate_filtered"]),
            "reconnect_count": int(self._state["reconnect_count"]),
            "reconnect_attempts": int(self._state["reconnect_attempts"]),
            "next_reconnect_at": self._state.get("next_reconnect_at"),
            "reconnect_delay_sec": self._state.get("reconnect_delay_sec"),
            "reconciling": bool(self._state["reconciling"]),
            "trading_allowed": self._trading_allowed_unlocked(),
            "block_reason": self._block_reason_unlocked(),
            "marks_tracked": len(self._marks),
            "private_order_events": len(self._private_orders),
            "account_recovered": bool(self._state.get("last_account_recovery")),
            "last_reconcile": deepcopy(self._state.get("last_reconcile")),
            "last_account_recovery": deepcopy(self._state.get("last_account_recovery")),
            "max_mark_age_sec": self.max_mark_age_sec,
            "rule": "websocket_down_blocks_new_trades_no_stale_price_or_position",
        }

    def _block_reason_unlocked(self) -> str | None:
        if self._trading_allowed_unlocked():
            return None
        if not self._state["connected"]:
            return self._state.get("block_reason") or "websocket_disconnected"
        if self._state["reconciling"]:
            return "rest_reconcile_in_progress"
        if self._state["unresolved_gap"]:
            return "sequence_gap_unresolved"
        if not self._heartbeat_ok_unlocked():
            return "heartbeat_stale"
        return self._state.get("block_reason") or "ws_unhealthy"

    def health(self) -> dict[str, Any]:
        with self._lock:
            h = self._health_unlocked()
            h["block_reason"] = self._block_reason_unlocked()
            h["trading_allowed"] = self._trading_allowed_unlocked()
            h["trade_gate"] = {
                "allowed": h["trading_allowed"],
                "block_reason": h["block_reason"],
                "rule": "no_new_trades_on_stale_ws_price_or_position_data",
            }
            return h

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            h = self.health()
            h["recent_events"] = list(self._state["events"][-30:])
            h["private_orders_tail"] = list(self._private_orders[-10:])
            h["account"] = deepcopy(self._account)
            marks_out = {}
            for sym, row in list(self._marks.items())[:40]:
                age = _now() - float(row["ts"])
                marks_out[sym] = {
                    "price": row["price"],
                    "age_sec": round(age, 3),
                    "trusted": bool(row.get("trusted")) and self._state["connected"],
                    "source": row.get("source"),
                    "usable_for_trading": bool(row.get("trusted"))
                    and self._state["connected"]
                    and age <= self.max_mark_age_sec,
                }
            h["marks"] = marks_out
            return h

    def _note(self, kind: str, **extra: Any) -> None:
        self._state["events"].append({"ts": _now(), "kind": kind, **extra})
        self._state["events"] = self._state["events"][-200:]
