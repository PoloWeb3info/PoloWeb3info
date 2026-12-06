"""PRD §20 — Security and Failure Management engine."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.security_failure.auth import auth_capabilities
from spot_ta_bot.modules.security_failure.catalog import (
    CRITICAL_FAILURE_RULES,
    HARD_RULES,
    SECURITY_CONTROLS,
    full_catalog,
)
from spot_ta_bot.modules.security_failure.failure import (
    evaluate_failure_gates,
    failure_state_snapshot,
)
from spot_ta_bot.modules.security_failure.ops import (
    api_error_monitor_snapshot,
    check_clock_synchronization,
)
from spot_ta_bot.security import security_state


class SecurityFailureEngine:
    name = "Security and Failure Management"
    engine_id = "security_failure_engine"
    section = "20_security_and_failure_management"

    def evaluate(
        self,
        *,
        api_monitor: dict[str, Any] | None = None,
        websocket: dict[str, Any] | None = None,
        last_price_ts: float | None = None,
        risk_ok: bool | None = None,
        protection_verified: bool | None = None,
    ) -> dict[str, Any]:
        gates = evaluate_failure_gates(
            api_monitor=api_monitor,
            websocket=websocket,
            last_price_ts=last_price_ts,
            risk_ok=risk_ok,
            protection_verified=protection_verified,
        )
        sec = security_state()
        clock = check_clock_synchronization()
        return {
            "ok": True,
            "section": self.section,
            "engine": self.engine_id,
            "security_is_mandatory": True,
            "controls": [c["id"] for c in SECURITY_CONTROLS],
            "control_count": len(SECURITY_CONTROLS),
            "critical_failure_rules": list(CRITICAL_FAILURE_RULES),
            "gates": gates.as_dict(),
            "auth": auth_capabilities(),
            "clock_synchronization": clock,
            "failure_state": failure_state_snapshot(),
            "api_error_monitoring": api_error_monitor_snapshot(),
            "live_orders_allowed": sec.live_orders_allowed,
            "live_block_reason": sec.reason,
            "hard_rules": list(HARD_RULES),
            "note": (
                "Security is mandatory. Stale data disables signals; disconnect disables entries; "
                "timeouts require reconcile; unverified balance disables entries; risk failure "
                "rejects trades; unverified protection raises emergency; restart reconcile "
                "required; never auto-enable live after restart."
            ),
        }

    def status(self) -> dict[str, Any]:
        return {
            "engine": self.engine_id,
            "ok": True,
            "section": self.section,
            "catalog": full_catalog(),
            "evaluate": self.evaluate(),
        }

    def admin_overview(self) -> dict[str, Any]:
        cat = full_catalog()
        ev = self.evaluate()
        return {
            "ok": True,
            "module": "security_failure",
            "section": self.section,
            "title": "Security and Failure Management",
            "security_is_mandatory": True,
            "controls": cat["controls"],
            "control_count": cat["control_count"],
            "critical_failure_rules": cat["critical_failure_rules"],
            "rule_count": cat["rule_count"],
            "hard_rules": cat["hard_rules"],
            "coverage": ev,
            "features": [c["id"] for c in SECURITY_CONTROLS]
            + [r["id"] for r in CRITICAL_FAILURE_RULES],
            "hard_rule": "security_mandatory_plus_eight_critical_failure_rules",
            "note": (
                "Security is mandatory. Implement strong auth, 2FA, RBAC, encryption, "
                "IP restrictions, sessions, CSRF, validation, backups, audit logs, "
                "error monitoring, WS reconnect, rate limits, clock sync, duplicate "
                "order protection, reconciliation, and staleness detection."
            ),
        }
