"""PRD §25 — Important Development Instructions engine."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.development_instructions.catalog import (
    FINAL_OBJECTIVE,
    HARD_RULES,
    PRIORITIES,
    full_catalog,
)
from spot_ta_bot.modules.development_instructions.evaluate import evaluate_instructions
from spot_ta_bot.security import security_state


class DevelopmentInstructionsEngine:
    name = "Important Development Instructions"
    engine_id = "development_instructions_engine"
    section = "25_important_development_instructions"

    def evaluate(self) -> dict[str, Any]:
        cov = evaluate_instructions()
        sec = security_state()
        return {
            "ok": True,
            "section": self.section,
            "engine": self.engine_id,
            "not_a_simple_rsi_buy_sell_bot": True,
            "never_promise_profitability": True,
            "priority_count": len(PRIORITIES),
            "final_objective": FINAL_OBJECTIVE,
            "coverage": cov,
            "completion_pct": cov.get("completion_pct"),
            "instructions_aligned": cov.get("instructions_aligned"),
            "live_orders_allowed": sec.live_orders_allowed,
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
            "module": "development_instructions",
            "section": self.section,
            "title": "Important Development Instructions",
            "forbidden_approaches": cat["forbidden_approaches"],
            "platform_requirements": cat["platform_requirements"],
            "priorities": cat["priorities"],
            "priority_count": cat["priority_count"],
            "evaluation_metrics": cat["evaluation_metrics"],
            "final_objective": cat["final_objective"],
            "hard_rules": cat["hard_rules"],
            "coverage": ev.get("coverage"),
            "completion_pct": ev.get("completion_pct"),
            "instructions_aligned": ev.get("instructions_aligned"),
            "features": [p["id"] for p in PRIORITIES] + ["final_objective"],
            "hard_rule": "not_a_simple_rsi_buy_sell_bot",
            "not_a_simple_rsi_buy_sell_bot": True,
            "never_promise_profitability": True,
            "note": cat["note"],
        }
