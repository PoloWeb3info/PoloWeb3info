"""Rule-based engine — technical + market structure rules."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.models.features import extract_features


class RuleBasedEngine:
    """Deterministic TA + structure rules → raw setup probability."""

    name = "rule_based_engine_v1"
    kind = "rule_based"

    def predict(self, report: dict[str, Any] | None = None) -> dict[str, Any]:
        report = report or {}
        feats = extract_features(report)
        m = feats["map"]
        decision = feats["decision"]
        fired: list[str] = []
        score = 0.35  # base prior for WAIT-ish

        # Market structure rules
        if decision == "LONG" and m["structure_bull"]:
            score += 0.18
            fired.append("structure_bull_long")
        elif decision == "SHORT" and m["structure_bear"]:
            score += 0.18
            fired.append("structure_bear_short")
        elif decision in {"LONG", "SHORT"} and m["structure_range"]:
            score += 0.04
            fired.append("structure_range")
        elif decision in {"LONG", "SHORT"}:
            score -= 0.12
            fired.append("structure_against")

        # Technical rules
        if decision == "LONG" and m["tech_bull"]:
            score += 0.12
            fired.append("tech_bull")
        elif decision == "SHORT" and m["tech_bear"]:
            score += 0.12
            fired.append("tech_bear")
        elif decision in {"LONG", "SHORT"} and (m["tech_bull"] or m["tech_bear"]):
            score -= 0.08
            fired.append("tech_against")

        # MTF
        if m["mtf_aligned"]:
            score += 0.14
            fired.append("mtf_aligned")
        elif m["mtf_partial"]:
            score += 0.06
            fired.append("mtf_partial")
        elif m["mtf_counter"]:
            score -= 0.15
            fired.append("mtf_counter")

        # Liquidity / volume rules
        if m["liq_eligible"]:
            score += 0.08
            fired.append("liq_eligible")
        if m["liq_sweep_aligned"]:
            score += 0.10
            fired.append("liq_sweep_aligned")
        if decision == "LONG" and m["buy_pressure"]:
            score += 0.06
            fired.append("buy_pressure")
        if decision == "SHORT" and not m["buy_pressure"] and m["side_short"]:
            score += 0.04
            fired.append("sell_pressure_proxy")
        if m["rel_volume"] >= 0.4:
            score += 0.05
            fired.append("elevated_volume")

        if m["entry_confirmation"]:
            score += 0.08
            fired.append("entry_confirmation")
        if m["risk_reward_cap"] >= 0.4:
            score += 0.05
            fired.append("rr_ok")

        # Blend setup_score lightly (still not win P)
        score = 0.7 * score + 0.3 * m["setup_score_norm"]

        if decision == "WAIT":
            score = min(score, 0.55)
            fired.append("wait_cap")

        raw_p = max(0.01, min(0.99, score))
        label = _label_from_p(raw_p, decision)
        return {
            "model": self.name,
            "kind": self.kind,
            "decision": decision if decision in {"LONG", "SHORT"} else "WAIT",
            "raw_probability": round(raw_p, 4),
            "label": label,
            "rules_fired": fired,
            "features_used": ["technical", "market_structure", "mtf", "liquidity", "volume"],
            "note": "Rule-based raw probability — not calibrated win probability",
        }


def _label_from_p(p: float, decision: str) -> str:
    if decision not in {"LONG", "SHORT"} or p < 0.60:
        return "no_trade"
    if p >= 0.85:
        return "strong_setup_candidate"
    if p >= 0.75:
        return "qualified_setup"
    return "watch_wait"
