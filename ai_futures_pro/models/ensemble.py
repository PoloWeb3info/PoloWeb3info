"""Ensemble engine — combine rule-based + ML (+ optional extras)."""

from __future__ import annotations

from typing import Any


DEFAULT_WEIGHTS = {
    "rule_based": 0.45,
    "machine_learning": 0.55,
}


class EnsembleEngine:
    """Weighted blend of model raw probabilities + vote on decision."""

    name = "ensemble_engine_v1"
    kind = "ensemble"

    def __init__(self, model_weights: dict[str, float] | None = None):
        self.model_weights = dict(DEFAULT_WEIGHTS)
        if model_weights:
            self.model_weights.update(model_weights)

    def combine(self, predictions: list[dict[str, Any]]) -> dict[str, Any]:
        if not predictions:
            return {
                "model": self.name,
                "kind": self.kind,
                "decision": "WAIT",
                "raw_probability": 0.5,
                "label": "no_trade",
                "members": [],
                "note": "empty_ensemble",
            }

        # Decision vote: among LONG/SHORT members weighted by raw_p * model_weight
        long_w = 0.0
        short_w = 0.0
        wait_w = 0.0
        num = 0.0
        den = 0.0
        members = []
        for pred in predictions:
            kind = pred.get("kind") or pred.get("model") or "unknown"
            w = float(self.model_weights.get(kind, 1.0 / max(1, len(predictions))))
            p = float(pred.get("raw_probability") or 0.5)
            d = (pred.get("decision") or "WAIT").upper()
            members.append(
                {
                    "model": pred.get("model"),
                    "kind": kind,
                    "decision": d,
                    "raw_probability": p,
                    "weight": w,
                    "label": pred.get("label"),
                }
            )
            num += w * p
            den += w
            if d == "LONG":
                long_w += w * p
            elif d == "SHORT":
                short_w += w * p
            else:
                wait_w += w * (1.0 - p)

        raw_p = num / den if den else 0.5
        if long_w >= short_w and long_w >= wait_w and long_w > 0:
            decision = "LONG"
        elif short_w > long_w and short_w >= wait_w:
            decision = "SHORT"
        else:
            decision = "WAIT"
            raw_p = min(raw_p, 0.55)

        return {
            "model": self.name,
            "kind": self.kind,
            "decision": decision,
            "raw_probability": round(max(0.01, min(0.99, raw_p)), 4),
            "label": _label(raw_p, decision),
            "members": members,
            "votes": {
                "long": round(long_w, 4),
                "short": round(short_w, 4),
                "wait": round(wait_w, 4),
            },
            "blend_weights": dict(self.model_weights),
            "note": "Ensemble raw probability — still not win probability until calibrated",
        }


def _label(p: float, decision: str) -> str:
    if decision not in {"LONG", "SHORT"} or p < 0.60:
        return "no_trade"
    if p >= 0.85:
        return "strong_setup_candidate"
    if p >= 0.75:
        return "qualified_setup"
    return "watch_wait"
