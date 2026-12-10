"""Machine Learning setup classifier from historical features.

Pure-Python logistic model with JSON-loadable weights so the 2GB droplet
does not require sklearn. Train offline → drop weights file → load here.

Raw model probability is NOT win probability — use CalibrationStore.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from ai_futures_pro.models.features import FEATURE_NAMES, extract_features


# Initial engineering weights (not profitability-proven). Replace via train export.
DEFAULT_WEIGHTS: dict[str, float] = {
    "bias": -0.8,
    "setup_score_norm": 2.2,
    "confirm_ok_ratio": 1.1,
    "structure_bull": 0.7,
    "structure_bear": 0.7,
    "structure_range": -0.1,
    "tech_bull": 0.55,
    "tech_bear": 0.55,
    "mtf_aligned": 0.9,
    "mtf_partial": 0.35,
    "mtf_counter": -1.2,
    "liq_eligible": 0.45,
    "liq_sweep_aligned": 0.7,
    "buy_pressure": 0.25,
    "rel_volume": 0.4,
    "funding_sign": -0.15,
    "oi_increasing": 0.2,
    "entry_confirmation": 0.8,
    "risk_reward_cap": 0.5,
    "side_long": 0.15,
    "side_short": 0.15,
}


def _sigmoid(x: float) -> float:
    if x >= 20:
        return 1.0
    if x <= -20:
        return 0.0
    return 1.0 / (1.0 + math.exp(-x))


class MLSetupClassifier:
    """Logistic setup classifier over extract_features()."""

    name = "ml_setup_classifier_v1"
    kind = "machine_learning"

    def __init__(self, weights: dict[str, float] | None = None, *, weights_path: Path | None = None):
        self.weights = dict(DEFAULT_WEIGHTS)
        self.trained = False
        self.weights_source = "engineering_default"
        if weights_path and weights_path.exists():
            try:
                payload = json.loads(weights_path.read_text(encoding="utf-8"))
                w = payload.get("weights") or payload
                self.weights.update({k: float(v) for k, v in w.items()})
                self.trained = bool(payload.get("trained", True))
                self.weights_source = str(weights_path)
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                pass
        if weights:
            self.weights.update({k: float(v) for k, v in weights.items()})
            self.weights_source = "runtime_override"

    def predict(self, report: dict[str, Any] | None = None) -> dict[str, Any]:
        report = report or {}
        feats = extract_features(report)
        m = feats["map"]
        decision = feats["decision"]
        z = float(self.weights.get("bias", 0.0))
        contrib: dict[str, float] = {}
        for name in FEATURE_NAMES:
            # Side-aware: structure/tech bull features only help LONG, etc.
            val = float(m.get(name, 0.0))
            if name in {"structure_bull", "tech_bull"} and decision != "LONG":
                val = 0.0
            if name in {"structure_bear", "tech_bear"} and decision != "SHORT":
                val = 0.0
            if name == "buy_pressure" and decision == "SHORT":
                val = 1.0 - val
            w = float(self.weights.get(name, 0.0))
            c = w * val
            contrib[name] = round(c, 4)
            z += c

        raw_p = _sigmoid(z)
        if decision == "WAIT":
            raw_p = min(raw_p, 0.55)

        return {
            "model": self.name,
            "kind": self.kind,
            "decision": decision if decision in {"LONG", "SHORT"} else "WAIT",
            "raw_probability": round(raw_p, 4),
            "logit": round(z, 4),
            "label": _label(raw_p, decision),
            "feature_contributions_top": sorted(
                contrib.items(), key=lambda kv: abs(kv[1]), reverse=True
            )[:8],
            "trained": self.trained,
            "weights_source": self.weights_source,
            "weight_type": "engineering_default" if not self.trained else "historical_trained",
            "note": (
                "ML raw probability from features — not win probability; "
                "calibrate against historical outcomes"
            ),
        }


def _label(p: float, decision: str) -> str:
    if decision not in {"LONG", "SHORT"} or p < 0.60:
        return "no_trade"
    if p >= 0.85:
        return "strong_setup_candidate"
    if p >= 0.75:
        return "qualified_setup"
    return "watch_wait"
