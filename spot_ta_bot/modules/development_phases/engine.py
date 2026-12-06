"""PRD §23 — Development Phases engine."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.development_phases.catalog import (
    DEVELOPMENT_PHASES,
    HARD_RULES,
    full_catalog,
)
from spot_ta_bot.modules.development_phases.coverage import evaluate_phase_coverage
from spot_ta_bot.security import security_state


class DevelopmentPhasesEngine:
    name = "Development Phases"
    engine_id = "development_phases_engine"
    section = "23_development_phases"

    def evaluate(self) -> dict[str, Any]:
        cov = evaluate_phase_coverage()
        sec = security_state()
        return {
            "ok": True,
            "section": self.section,
            "engine": self.engine_id,
            "phase_count": len(DEVELOPMENT_PHASES),
            "phases": [p["id"] for p in DEVELOPMENT_PHASES],
            "coverage": cov,
            "completion_pct": cov.get("completion_pct"),
            "phases_complete": cov.get("phases_complete"),
            "live_orders_allowed": sec.live_orders_allowed,
            "live_block_reason": sec.reason,
            "live_mode_locked_unless_independently_approved": True,
            "hard_rules": list(HARD_RULES),
            "note": (
                "Eight development phases. Live mode remains locked unless independently approved."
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
            "module": "development_phases",
            "section": self.section,
            "title": "Development Phases",
            "phases": cat["phases"],
            "phase_count": cat["phase_count"],
            "deliverable_count": cat["deliverable_count"],
            "hard_rules": cat["hard_rules"],
            "coverage": ev.get("coverage"),
            "completion_pct": ev.get("completion_pct"),
            "features": [p["id"] for p in DEVELOPMENT_PHASES],
            "hard_rule": "live_mode_remains_locked_unless_independently_approved",
            "live_mode_locked_unless_independently_approved": True,
            "note": cat["note"],
        }
