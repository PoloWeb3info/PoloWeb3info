"""PRD §24 — Final Acceptance Criteria engine."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.acceptance_criteria.catalog import (
    ACCEPTANCE_CRITERIA,
    HARD_RULES,
    full_catalog,
)
from spot_ta_bot.modules.acceptance_criteria.evaluate import evaluate_acceptance
from spot_ta_bot.security import security_state


class AcceptanceCriteriaEngine:
    name = "Final Acceptance Criteria"
    engine_id = "acceptance_criteria_engine"
    section = "24_final_acceptance_criteria"

    def evaluate(self) -> dict[str, Any]:
        cov = evaluate_acceptance()
        sec = security_state()
        return {
            "ok": True,
            "section": self.section,
            "engine": self.engine_id,
            "criterion_count": len(ACCEPTANCE_CRITERIA),
            "satisfied_count": cov.get("satisfied_count"),
            "completion_pct": cov.get("completion_pct"),
            "project_complete": cov.get("project_complete"),
            "coverage": cov,
            "live_orders_allowed": sec.live_orders_allowed,
            "live_block_reason": sec.reason,
            "live_trading_disabled_until_legal_and_independent_approval": True,
            "hard_rules": list(HARD_RULES),
            "note": cov.get("note"),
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
            "module": "acceptance_criteria",
            "section": self.section,
            "title": "Final Acceptance Criteria",
            "criteria": cat["criteria"],
            "criterion_count": cat["criterion_count"],
            "hard_rules": cat["hard_rules"],
            "coverage": ev.get("coverage"),
            "satisfied_count": ev.get("satisfied_count"),
            "completion_pct": ev.get("completion_pct"),
            "project_complete": ev.get("project_complete"),
            "features": [c["id"] for c in ACCEPTANCE_CRITERIA],
            "hard_rule": "live_trading_disabled_until_legal_and_independent_approval",
            "live_trading_disabled_until_legal_and_independent_approval": True,
            "note": cat["note"],
        }
