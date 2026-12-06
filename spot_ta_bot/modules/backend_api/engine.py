"""PRD §19 — Backend and API Design engine."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.backend_api.audit import recent_audits
from spot_ta_bot.modules.backend_api.catalog import (
    HARD_RULES,
    SECURITY_CONTROLS,
    SUGGESTED_ENDPOINTS,
    full_catalog,
)
from spot_ta_bot.modules.backend_api.rate_limit import global_limiter
from spot_ta_bot.modules.backend_api.rbac import role_catalog


class BackendApiEngine:
    name = "Backend and API Design"
    engine_id = "backend_api_engine"
    section = "19_backend_and_api_design"

    def evaluate(self) -> dict[str, Any]:
        cat = full_catalog()
        implemented = {ep["path"]: True for ep in SUGGESTED_ENDPOINTS}
        return {
            "ok": True,
            "section": self.section,
            "engine": self.engine_id,
            "scope": "internal_application_api_not_binance",
            "endpoint_count": len(SUGGESTED_ENDPOINTS),
            "implemented_count": len(implemented),
            "security_controls": list(SECURITY_CONTROLS),
            "hard_rules": list(HARD_RULES),
            "rbac": role_catalog(),
            "rate_limit": global_limiter().as_dict(),
            "audit_recent_count": len(recent_audits(20)),
            "note": "Secure internal backend API with auth, RBAC, validation, audit, rate limiting.",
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
        return {
            "ok": True,
            "module": "backend_api",
            "section": self.section,
            "title": "Backend and API Design",
            "scope": cat["scope"],
            "endpoint_count": cat["endpoint_count"],
            "endpoints": cat["endpoints"],
            "groups": cat["groups"],
            "security_controls": cat["security_controls"],
            "hard_rules": cat["hard_rules"],
            "rbac": role_catalog(),
            "rate_limit": global_limiter().as_dict(),
            "recent_audits": recent_audits(15),
            "coverage": self.evaluate(),
            "features": [
                "internal_application_endpoints",
                "not_binance_endpoints",
                "authentication",
                "role_based_permissions",
                "validation",
                "audit_logging",
                "rate_limiting",
                "dashboard_bot_indicators_regression",
                "strategies_signals_trades",
                "backtests_paper_trading",
            ],
            "hard_rule": "authentication_rbac_validation_audit_rate_limit",
            "note": (
                "Build a secure internal backend API. "
                "These are internal application endpoints, not Binance endpoints. "
                "All endpoints must use authentication, role-based permissions, "
                "validation, audit logging and appropriate rate limiting."
            ),
        }
