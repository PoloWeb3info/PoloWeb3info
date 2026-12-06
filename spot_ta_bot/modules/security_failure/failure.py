"""Critical failure rules evaluation (PRD §20)."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from spot_ta_bot.modules.security_failure.catalog import CRITICAL_FAILURE_RULES
from spot_ta_bot.security import security_state

_LOCK = threading.RLock()
_STATE: dict[str, Any] = {
    "restart_reconcile_complete": False,
    "restart_at": time.time(),
    "last_balance_verified_at": None,
    "last_balance_ok": False,
    "last_protection_verified_at": None,
    "last_protection_ok": True,
    "emergency_alerts": [],
    "api_errors": [],
    "order_timeouts_pending_reconcile": [],
    "duplicate_client_order_ids": set(),
}


def mark_restart() -> None:
    with _LOCK:
        _STATE["restart_at"] = time.time()
        _STATE["restart_reconcile_complete"] = False


def mark_reconcile_complete(*, balances_ok: bool = False, orders_ok: bool = True) -> dict[str, Any]:
    with _LOCK:
        _STATE["restart_reconcile_complete"] = True
        _STATE["last_balance_ok"] = bool(balances_ok)
        _STATE["last_balance_verified_at"] = time.time() if balances_ok else _STATE.get("last_balance_verified_at")
        return {
            "ok": True,
            "restart_reconcile_complete": True,
            "balances_ok": balances_ok,
            "orders_ok": orders_ok,
        }


def note_balance_verification(ok: bool, *, detail: dict[str, Any] | None = None) -> None:
    with _LOCK:
        _STATE["last_balance_ok"] = bool(ok)
        _STATE["last_balance_verified_at"] = time.time()
        if detail:
            _STATE["last_balance_detail"] = detail


def note_protection_verification(ok: bool, *, detail: dict[str, Any] | None = None) -> None:
    with _LOCK:
        _STATE["last_protection_ok"] = bool(ok)
        _STATE["last_protection_verified_at"] = time.time()
        if not ok:
            alert = {
                "ts": time.time(),
                "type": "protection_unverified_emergency",
                "detail": detail or {},
            }
            alerts = list(_STATE.get("emergency_alerts") or [])
            alerts.append(alert)
            _STATE["emergency_alerts"] = alerts[-50:]


def note_api_error(source: str, error: str) -> None:
    with _LOCK:
        errs = list(_STATE.get("api_errors") or [])
        errs.append({"ts": time.time(), "source": source, "error": str(error)[:400]})
        _STATE["api_errors"] = errs[-100:]


def note_order_timeout(order_id: str) -> None:
    with _LOCK:
        pending = list(_STATE.get("order_timeouts_pending_reconcile") or [])
        if order_id not in pending:
            pending.append(order_id)
        _STATE["order_timeouts_pending_reconcile"] = pending[-50:]


def clear_order_timeout(order_id: str) -> None:
    with _LOCK:
        pending = [x for x in (_STATE.get("order_timeouts_pending_reconcile") or []) if x != order_id]
        _STATE["order_timeouts_pending_reconcile"] = pending


def register_client_order_id(client_order_id: str) -> dict[str, Any]:
    """Duplicate order protection — reject reuse of client order ids."""
    cid = str(client_order_id or "").strip()
    if not cid:
        return {"ok": False, "allowed": False, "reason": "client_order_id_required"}
    with _LOCK:
        seen: set = _STATE.get("duplicate_client_order_ids") or set()
        if not isinstance(seen, set):
            seen = set(seen)
        if cid in seen:
            return {"ok": False, "allowed": False, "reason": "duplicate_client_order_id", "client_order_id": cid}
        seen.add(cid)
        # bound memory
        if len(seen) > 5000:
            seen = set(list(seen)[-2500:])
        _STATE["duplicate_client_order_ids"] = seen
    return {"ok": True, "allowed": True, "client_order_id": cid}


@dataclass
class FailureGates:
    ok: bool
    allow_new_signals: bool
    allow_new_entries: bool
    reject_trade: bool
    reconcile_before_retry: bool
    emergency_alert: bool
    block_until_reconciled: bool
    live_auto_enable_forbidden: bool
    reasons: list[str] = field(default_factory=list)
    rules_triggered: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "allow_new_signals": self.allow_new_signals,
            "allow_new_entries": self.allow_new_entries,
            "reject_trade": self.reject_trade,
            "reconcile_before_retry": self.reconcile_before_retry,
            "emergency_alert": self.emergency_alert,
            "block_until_reconciled": self.block_until_reconciled,
            "live_auto_enable_forbidden": self.live_auto_enable_forbidden,
            "reasons": list(self.reasons),
            "rules_triggered": list(self.rules_triggered),
            "details": self.details,
            "section": "20_security_and_failure_management",
        }


def _stale_threshold_sec() -> float:
    return float(os.getenv("MARKET_DATA_STALE_SEC") or 30)


def evaluate_failure_gates(
    *,
    api_monitor: dict[str, Any] | None = None,
    websocket: dict[str, Any] | None = None,
    last_price_ts: float | None = None,
    risk_ok: bool | None = None,
    protection_verified: bool | None = None,
    now: float | None = None,
) -> FailureGates:
    """Apply PRD §20 critical failure rules 1–8."""
    now_ts = float(now if now is not None else time.time())
    api = api_monitor or {}
    ws = websocket or {}
    reasons: list[str] = []
    triggered: list[str] = []
    details: dict[str, Any] = {}

    allow_signals = True
    allow_entries = True
    reject_trade = False
    reconcile_before_retry = False
    emergency_alert = False
    block_until_reconciled = False

    # Rule 1 — stale market data disables new signals
    last_data = None
    for cand in (last_price_ts, api.get("last_ok_ts"), ws.get("last_message_ts")):
        if cand:
            last_data = float(cand) if last_data is None else max(last_data, float(cand))
    stale_sec = _stale_threshold_sec()
    data_age = (now_ts - last_data) if last_data else None
    details["data_age_sec"] = data_age
    details["stale_threshold_sec"] = stale_sec
    if data_age is None or data_age > stale_sec:
        allow_signals = False
        triggered.append("stale_market_data_disables_signals")
        reasons.append("market_data_stale")

    # Rule 2 — Binance disconnect disables new entries
    api_ok = api.get("ok")
    ws_connected = bool(ws.get("connected"))
    disconnected = api_ok is False or (ws.get("running") and not ws_connected and api_ok is not True)
    # If API explicitly failed, disconnect
    if api_ok is False:
        allow_entries = False
        triggered.append("binance_disconnect_disables_entries")
        reasons.append("binance_api_disconnected")
        details["binance_disconnect"] = True
    elif data_age is not None and data_age > stale_sec * 2:
        # prolonged stale treated as disconnect for entries
        allow_entries = False
        if "binance_disconnect_disables_entries" not in triggered:
            triggered.append("binance_disconnect_disables_entries")
            reasons.append("binance_data_path_disconnected_or_stale")

    # Rule 3 — order timeout → reconcile before retry
    with _LOCK:
        pending_timeouts = list(_STATE.get("order_timeouts_pending_reconcile") or [])
        restart_done = bool(_STATE.get("restart_reconcile_complete"))
        balance_ok = bool(_STATE.get("last_balance_ok"))
        balance_ts = _STATE.get("last_balance_verified_at")
        protection_ok_state = bool(_STATE.get("last_protection_ok", True))
        emergency_alerts = list(_STATE.get("emergency_alerts") or [])
        api_errors = list(_STATE.get("api_errors") or [])

    if pending_timeouts:
        reconcile_before_retry = True
        allow_entries = False
        triggered.append("order_timeout_reconcile_before_retry")
        reasons.append("order_timeout_pending_reconcile")
        details["pending_timeout_orders"] = pending_timeouts

    # Rule 4 — unverified balance disables entries
    # For simulation/paper without credentials, treat simulated equity as verified.
    # Live path requires recent successful verification.
    sec = security_state()
    if sec.live_orders_allowed or (os.getenv("REQUIRE_BALANCE_VERIFY") or "").strip() in {"1", "true", "yes"}:
        if not balance_ok or not balance_ts or (now_ts - float(balance_ts)) > 300:
            allow_entries = False
            triggered.append("unverified_balance_disables_entries")
            reasons.append("account_balance_unverified")
    details["balance_verified"] = balance_ok
    details["balance_verified_at"] = balance_ts

    # Rule 5 — risk calc failure rejects trade
    if risk_ok is False:
        reject_trade = True
        allow_entries = False
        triggered.append("risk_calc_failure_rejects_trade")
        reasons.append("risk_calculation_failed")

    # Rule 6 — protection unverified → emergency alert
    prot_ok = protection_ok_state if protection_verified is None else bool(protection_verified)
    if protection_verified is False or (protection_verified is None and protection_ok_state is False):
        emergency_alert = True
        allow_entries = False
        triggered.append("unverified_protection_emergency_alert")
        reasons.append("protection_orders_unverified")
        note_protection_verification(False, detail={"source": "evaluate_failure_gates"})

    # Rule 7 — after restart, reconcile before resume
    if not restart_done:
        block_until_reconciled = True
        allow_entries = False
        triggered.append("restart_reconcile_before_resume")
        reasons.append("restart_reconciliation_incomplete")

    # Rule 8 — never auto-enable live after restart
    live_auto_enable_forbidden = True
    if not sec.live_orders_allowed:
        triggered.append("never_auto_enable_live_after_restart")
        details["live_block_reason"] = sec.reason
    else:
        # Even if env gates pass, document that enablement is explicit env — not auto
        triggered.append("never_auto_enable_live_after_restart")
        details["live_note"] = "live_only_via_explicit_env_gates_not_auto_on_restart"

    details["emergency_alerts"] = emergency_alerts[-5:]
    details["recent_api_errors"] = api_errors[-5:]
    details["restart_reconcile_complete"] = restart_done
    details["websocket_connected"] = ws_connected

    ok = allow_signals and allow_entries and not reject_trade and not block_until_reconciled and not emergency_alert
    return FailureGates(
        ok=ok,
        allow_new_signals=allow_signals,
        allow_new_entries=allow_entries and not block_until_reconciled,
        reject_trade=reject_trade,
        reconcile_before_retry=reconcile_before_retry,
        emergency_alert=emergency_alert,
        block_until_reconciled=block_until_reconciled,
        live_auto_enable_forbidden=live_auto_enable_forbidden,
        reasons=reasons,
        rules_triggered=triggered,
        details=details,
    )


def failure_state_snapshot() -> dict[str, Any]:
    with _LOCK:
        return {
            "restart_reconcile_complete": _STATE.get("restart_reconcile_complete"),
            "restart_at": _STATE.get("restart_at"),
            "last_balance_ok": _STATE.get("last_balance_ok"),
            "last_balance_verified_at": _STATE.get("last_balance_verified_at"),
            "last_protection_ok": _STATE.get("last_protection_ok"),
            "pending_timeouts": list(_STATE.get("order_timeouts_pending_reconcile") or []),
            "emergency_alert_count": len(_STATE.get("emergency_alerts") or []),
            "api_error_count": len(_STATE.get("api_errors") or []),
            "critical_failure_rules": list(CRITICAL_FAILURE_RULES),
        }
