"""Step 6.6 — Position Recovery.

Server Restart বা WebSocket Disconnect হলে:
- Exchange থেকে Open Positions পুনরায় Load
- Existing Orders Sync
- Missing Protective Order শনাক্ত
- Duplicate Order Prevention
- State Recovery
- প্রয়োজন হলে New Trade Temporarily Block

Bot বন্ধ থাকলেও Exchange-এ Position খোলা থাকতে পারে।
"""

from __future__ import annotations

import time
import threading
from copy import deepcopy
from typing import Any, Callable


RECOVERY_ACTIONS = (
    "reload_open_positions",
    "sync_existing_orders",
    "detect_missing_protective_orders",
    "duplicate_order_prevention",
    "state_recovery",
    "temporary_new_trade_block",
)


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


class PositionRecovery:
    """Reconcile local state with exchange after restart / disconnect."""

    name = "position_recovery_v1"

    def __init__(
        self,
        *,
        block_new_trades_until_ready: bool = True,
        auto_place_missing_protective: bool = False,
    ):
        self.block_new_trades_until_ready = block_new_trades_until_ready
        self.auto_place_missing_protective = auto_place_missing_protective
        self._lock = threading.RLock()
        self._state: dict[str, Any] = {
            "ready": False,
            "recovering": False,
            "new_trades_blocked": bool(block_new_trades_until_ready),
            "block_reason": "awaiting_initial_recovery",
            "last_recovery": None,
            "seen_client_order_ids": set(),
            "ws_connected": True,
        }

    # ---- trade gate -----------------------------------------------------

    def new_trades_allowed(self) -> bool:
        with self._lock:
            if self._state["new_trades_blocked"] or self._state["recovering"]:
                return False
            return bool(self._state["ready"])

    def trade_block_status(self) -> dict[str, Any]:
        with self._lock:
            allowed = (
                not self._state["new_trades_blocked"]
                and not self._state["recovering"]
                and bool(self._state["ready"])
            )
            return {
                "allowed": allowed,
                "ready": self._state["ready"],
                "recovering": self._state["recovering"],
                "new_trades_blocked": self._state["new_trades_blocked"],
                "block_reason": self._state["block_reason"],
                "ws_connected": self._state["ws_connected"],
            }

    def block_new_trades(self, reason: str) -> None:
        with self._lock:
            self._state["new_trades_blocked"] = True
            self._state["block_reason"] = reason
            self._state["ready"] = False

    def unblock_new_trades(self) -> None:
        with self._lock:
            self._state["new_trades_blocked"] = False
            self._state["block_reason"] = None
            self._state["ready"] = True
            self._state["recovering"] = False

    def register_client_order_id(self, client_order_id: str) -> dict[str, Any]:
        """Duplicate order prevention — reject reused client order ids."""
        cid = str(client_order_id or "").strip()
        if not cid:
            return {"ok": False, "error": "empty_client_order_id"}
        with self._lock:
            seen: set = self._state["seen_client_order_ids"]
            if cid in seen:
                return {
                    "ok": False,
                    "error": "duplicate_client_order_id",
                    "client_order_id": cid,
                    "rule": "duplicate_order_prevention",
                }
            seen.add(cid)
            return {"ok": True, "client_order_id": cid}

    def on_websocket_disconnect(self) -> dict[str, Any]:
        with self._lock:
            self._state["ws_connected"] = False
            self._state["new_trades_blocked"] = True
            self._state["ready"] = False
            self._state["block_reason"] = "websocket_disconnect"
            self._state["recovering"] = True
        return {
            "ok": True,
            "step": "6.6",
            "event": "websocket_disconnect",
            "new_trades_blocked": True,
            "note": "New trades blocked until position recovery completes",
        }

    def on_websocket_reconnect(self) -> None:
        with self._lock:
            self._state["ws_connected"] = True

    # ---- recovery core --------------------------------------------------

    def recover(
        self,
        *,
        trigger: str,
        exchange_positions: list[dict[str, Any]],
        exchange_orders: list[dict[str, Any]],
        local_positions: list[dict[str, Any]] | None = None,
        local_orders: list[dict[str, Any]] | None = None,
        apply_positions: Callable[[list[dict[str, Any]]], None] | None = None,
        apply_orders: Callable[[list[dict[str, Any]]], None] | None = None,
        ensure_protective: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Run full recovery pipeline. Blocks new trades while running."""
        with self._lock:
            self._state["recovering"] = True
            self._state["ready"] = False
            if self.block_new_trades_until_ready:
                self._state["new_trades_blocked"] = True
                self._state["block_reason"] = f"recovery_in_progress:{trigger}"

        local_positions = list(local_positions or [])
        local_orders = list(local_orders or [])
        ex_pos = [deepcopy(p) for p in exchange_positions]
        ex_ord = [deepcopy(o) for o in exchange_orders]

        # 1) Reload open positions from exchange (source of truth)
        reloaded = self._normalize_positions(ex_pos)

        # 2) Sync existing orders
        synced_orders = self._normalize_orders(ex_ord)
        order_dedupe = self._dedupe_orders(synced_orders)

        # Apply to local runtime if callbacks provided
        if apply_positions is not None:
            apply_positions(reloaded)
        if apply_orders is not None:
            apply_orders(order_dedupe["orders"])

        # 3) Missing protective orders
        missing_protective = self._find_missing_protective(
            reloaded, order_dedupe["orders"]
        )
        protective_actions: list[dict[str, Any]] = []
        if ensure_protective is not None:
            for miss in missing_protective:
                try:
                    protective_actions.append(ensure_protective(miss))
                except Exception as exc:  # noqa: BLE001
                    protective_actions.append(
                        {
                            "ok": False,
                            "position_id": miss.get("position_id"),
                            "error": str(exc),
                        }
                    )
        elif missing_protective and not self.auto_place_missing_protective:
            # Paper / default: mark for operator — do not invent fills
            for miss in missing_protective:
                protective_actions.append(
                    {
                        "ok": False,
                        "action": "flag_missing_protective",
                        "position_id": miss.get("position_id"),
                        "symbol": miss.get("symbol"),
                        "note": "missing_protective_order_detected_no_auto_place",
                    }
                )

        # Re-evaluate missing after restore attempts (merge restored protective orders)
        post_orders = list(order_dedupe["orders"])
        restored = [
            a.get("order")
            for a in protective_actions
            if a.get("ok") and isinstance(a.get("order"), dict)
        ]
        if restored:
            merged = {
                str(o.get("order_id") or o.get("client_order_id")): o
                for o in post_orders
                if (o.get("order_id") or o.get("client_order_id"))
            }
            for o in restored:
                key = str(o.get("order_id") or o.get("client_order_id") or id(o))
                merged[key] = o
            post_orders = list(merged.values())
            order_dedupe["orders"] = post_orders

        still_missing = self._find_missing_protective(reloaded, post_orders)

        # 4) Duplicate order prevention — ingest exchange client ids
        dup_report = []
        with self._lock:
            seen: set = self._state["seen_client_order_ids"]
            for o in post_orders:
                cid = str(o.get("client_order_id") or o.get("clientOrderId") or "")
                if not cid:
                    continue
                if cid in seen:
                    dup_report.append({"client_order_id": cid, "status": "already_tracked"})
                else:
                    seen.add(cid)

        # 5) State recovery summary vs prior local
        orphan_local = self._orphans(local_positions, reloaded)
        newly_found = self._orphans(reloaded, local_positions)

        # Keep trade block only if protective still missing after restore attempts
        still_block = bool(still_missing) and self.block_new_trades_until_ready
        ready = not still_block

        report = {
            "ok": True,
            "step": "6.6",
            "engine": self.name,
            "trigger": trigger,
            "ts": time.time(),
            "actions": list(RECOVERY_ACTIONS),
            "reload_open_positions": {
                "count": len(reloaded),
                "positions": reloaded,
            },
            "sync_existing_orders": {
                "raw_count": len(synced_orders),
                "deduped_count": len(order_dedupe["orders"]),
                "duplicates_removed": order_dedupe["duplicates_removed"],
                "orders": order_dedupe["orders"],
            },
            "missing_protective_orders": still_missing,
            "missing_protective_before_restore": missing_protective,
            "protective_actions": protective_actions,
            "duplicate_order_prevention": {
                "tracked_new": len(post_orders) - len(dup_report),
                "already_tracked": dup_report,
            },
            "state_recovery": {
                "orphan_local_positions": orphan_local,
                "newly_found_on_exchange": newly_found,
                "local_before": len(local_positions),
                "exchange_after": len(reloaded),
            },
            "temporary_new_trade_block": {
                "blocked": still_block or (self.block_new_trades_until_ready and not ready),
                "reason": (
                    "missing_protective_orders"
                    if still_missing
                    else (None if ready else "recovery_incomplete")
                ),
            },
            "ready": ready,
            "note": (
                "Bot বন্ধ থাকলেও Exchange-এ Position খোলা থাকতে পারে — "
                "recovery exchange-কে source of truth ধরে।"
            ),
            "rule": "exchange_positions_orders_are_source_of_truth",
        }

        with self._lock:
            self._state["last_recovery"] = {
                k: v
                for k, v in report.items()
                if k
                not in {
                    "reload_open_positions",
                    "sync_existing_orders",
                }
            }
            self._state["last_recovery"]["position_count"] = len(reloaded)
            self._state["last_recovery"]["order_count"] = len(order_dedupe["orders"])
            self._state["recovering"] = False
            if ready:
                self._state["ready"] = True
                self._state["new_trades_blocked"] = False
                self._state["block_reason"] = None
            else:
                self._state["ready"] = False
                self._state["new_trades_blocked"] = True
                self._state["block_reason"] = report["temporary_new_trade_block"]["reason"]

        report["trade_gate"] = self.trade_block_status()
        return report

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            last = self._state.get("last_recovery")
            return {
                "step": "6.6",
                "engine": self.name,
                "ready": self._state["ready"],
                "recovering": self._state["recovering"],
                "new_trades_blocked": self._state["new_trades_blocked"],
                "block_reason": self._state["block_reason"],
                "ws_connected": self._state["ws_connected"],
                "seen_client_order_ids": len(self._state["seen_client_order_ids"]),
                "last_recovery": last,
                "actions": list(RECOVERY_ACTIONS),
                "rule": "exchange_positions_orders_are_source_of_truth",
            }

    # ---- helpers --------------------------------------------------------

    def _normalize_positions(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for p in rows:
            qty = _f(p.get("qty") or p.get("positionAmt") or p.get("quantity"))
            if abs(qty) <= 0:
                continue
            side = str(p.get("side") or "").upper()
            if not side:
                side = "LONG" if qty > 0 else "SHORT"
            out.append(
                {
                    "id": str(p.get("id") or p.get("position_id") or f"ex-{p.get('symbol')}-{side}"),
                    "symbol": str(p.get("symbol") or "").upper(),
                    "side": side,
                    "qty": abs(qty),
                    "entry": _f(p.get("entry") or p.get("entryPrice")),
                    "stop": _f(p.get("stop") or p.get("stop_loss") or p.get("stopPrice")),
                    "status": "open",
                    "tps": list(p.get("tps") or []),
                    "multi_tp": p.get("multi_tp"),
                    "stop_mgmt": p.get("stop_mgmt"),
                    "realized_pnl": _f(p.get("realized_pnl")),
                    "opened_at": _f(p.get("opened_at"), time.time()),
                    "source": "exchange_reload",
                }
            )
        return out

    def _normalize_orders(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for o in rows:
            status = str(o.get("status") or "NEW").upper()
            if status in {"CANCELED", "CANCELLED", "FILLED", "EXPIRED", "REJECTED"}:
                continue
            out.append(
                {
                    "order_id": str(o.get("order_id") or o.get("orderId") or ""),
                    "client_order_id": str(
                        o.get("client_order_id") or o.get("clientOrderId") or ""
                    ),
                    "symbol": str(o.get("symbol") or "").upper(),
                    "side": str(o.get("side") or "").upper(),
                    "type": str(o.get("type") or o.get("order_type") or "").upper(),
                    "status": status,
                    "price": _f(o.get("price") or o.get("stopPrice")),
                    "qty": _f(o.get("qty") or o.get("origQty") or o.get("quantity")),
                    "reduce_only": bool(o.get("reduce_only") or o.get("reduceOnly")),
                    "protective": bool(
                        o.get("protective")
                        or str(o.get("type") or "").upper()
                        in {"STOP", "STOP_MARKET", "STOP_LOSS", "STOP_LOSS_LIMIT"}
                    ),
                }
            )
        return out

    def _dedupe_orders(self, orders: list[dict[str, Any]]) -> dict[str, Any]:
        by_key: dict[str, dict[str, Any]] = {}
        duplicates_removed = 0
        for o in orders:
            key = o.get("order_id") or o.get("client_order_id") or (
                f"{o.get('symbol')}:{o.get('type')}:{o.get('price')}:{o.get('qty')}"
            )
            key = str(key)
            if key in by_key:
                duplicates_removed += 1
                continue
            by_key[key] = o
        return {
            "orders": list(by_key.values()),
            "duplicates_removed": duplicates_removed,
        }

    def _find_missing_protective(
        self,
        positions: list[dict[str, Any]],
        orders: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        missing = []
        for p in positions:
            sym = p.get("symbol")
            stop = _f(p.get("stop"))
            # Protective present if any reduce-only stop order on symbol
            has = False
            for o in orders:
                if o.get("symbol") != sym:
                    continue
                if o.get("protective") or o.get("reduce_only"):
                    has = True
                    break
                # stop_mgmt protective_order working
            sm = p.get("stop_mgmt") or {}
            prot = sm.get("protective_order") or {}
            if prot.get("order_id") and str(prot.get("status") or "working").lower() in {
                "working",
                "new",
                "pending",
            }:
                has = True
            if not has:
                missing.append(
                    {
                        "position_id": p.get("id"),
                        "symbol": sym,
                        "side": p.get("side"),
                        "qty": p.get("qty"),
                        "expected_stop": stop or None,
                        "reason": "no_protective_stop_order",
                    }
                )
        return missing

    def _orphans(
        self, left: list[dict[str, Any]], right: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        right_ids = {str(p.get("id")) for p in right}
        right_syms = {
            (str(p.get("symbol")), str(p.get("side"))) for p in right
        }
        out = []
        for p in left:
            pid = str(p.get("id"))
            key = (str(p.get("symbol")), str(p.get("side")))
            if pid not in right_ids and key not in right_syms:
                out.append(
                    {
                        "id": pid,
                        "symbol": p.get("symbol"),
                        "side": p.get("side"),
                        "qty": p.get("qty"),
                    }
                )
        return out
