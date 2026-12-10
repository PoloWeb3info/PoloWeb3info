"""Step 5.4 — AI Model stack: Rule + ML + Ensemble + Calibration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ai_futures_pro.models.calibration import CalibrationStore, default_store
from ai_futures_pro.models.ensemble import EnsembleEngine
from ai_futures_pro.models.features import extract_features
from ai_futures_pro.models.ml_classifier import MLSetupClassifier
from ai_futures_pro.models.rule_based import RuleBasedEngine


class AIModelEngine:
    """Run three model types and attach calibrated probabilities."""

    name = "ai_model_stack_v1"

    def __init__(
        self,
        *,
        data_dir: Path | str | None = None,
        calibration: CalibrationStore | None = None,
        ml_weights_path: Path | None = None,
        ensemble_weights: dict[str, float] | None = None,
    ):
        root = Path(data_dir) if data_dir else None
        self.rule = RuleBasedEngine()
        weights_path = ml_weights_path
        if weights_path is None and root is not None:
            cand = root / "models" / "ml_setup_weights.json"
            weights_path = cand if cand.exists() else None
        self.ml = MLSetupClassifier(weights_path=weights_path)
        self.ensemble = EnsembleEngine(ensemble_weights)
        self.calibration = calibration or default_store(root)

    def predict(self, report: dict[str, Any] | None = None) -> dict[str, Any]:
        report = report or {}
        features = extract_features(report)

        rule_pred = self.rule.predict(report)
        ml_pred = self.ml.predict(report)
        ens_pred = self.ensemble.combine([rule_pred, ml_pred])

        # Calibrate EACH model's raw probability separately
        calibrated = {
            "rule_based": self.calibration.calibrate(
                self.rule.name, rule_pred["raw_probability"]
            ),
            "machine_learning": self.calibration.calibrate(
                self.ml.name, ml_pred["raw_probability"]
            ),
            "ensemble": self.calibration.calibrate(
                self.ensemble.name, ens_pred["raw_probability"]
            ),
        }

        # Primary = ensemble; expose calibrated only when history exists
        primary_cal = calibrated["ensemble"]
        raw_p = ens_pred["raw_probability"]

        # Register prediction for future outcome resolution (paper trail)
        pred_id = self.calibration.record_prediction(
            self.ensemble.name,
            raw_probability=raw_p,
            symbol=report.get("symbol"),
            meta={
                "decision": ens_pred.get("decision"),
                "label": ens_pred.get("label"),
                "setup_score": features.get("setup_score"),
            },
        )

        return {
            "step": "5.4",
            "engine": self.name,
            "models": {
                "rule_based": rule_pred,
                "machine_learning": ml_pred,
                "ensemble": ens_pred,
            },
            "features": {
                "names": features["names"],
                "values": features["values"],
            },
            "primary": {
                "source": "ensemble",
                "decision": ens_pred.get("decision"),
                "label": ens_pred.get("label"),
                "raw_probability": raw_p,
                "calibrated_probability": primary_cal.get("calibrated_probability"),
                "calibrated": bool(primary_cal.get("calibrated")),
                "prediction_id": pred_id,
            },
            "calibration": calibrated,
            "rules": [
                "score_is_not_win_probability",
                "calibrated_probability_requires_historical_outcomes",
                "rule_ml_ensemble_stack",
            ],
            "note": (
                "তিন মডেল: Rule-based · ML · Ensemble। "
                "Raw/model probability ≠ win probability — "
                "calibrated P = historical hit-rate in the same score bucket."
            ),
        }

    def resolve(
        self, prediction_id: str, *, success: bool, model_id: str | None = None
    ) -> bool:
        """Feed trade outcome back for calibration learning."""
        mid = model_id or self.ensemble.name
        return self.calibration.resolve_outcome(mid, prediction_id, success)
