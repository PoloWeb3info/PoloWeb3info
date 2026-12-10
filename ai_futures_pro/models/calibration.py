"""Calibrated probability — empirical hit-rate by model-score bucket.

AI raw score / model probability is NOT win probability.
Calibrated P = historical successes / N in the same score bucket
(once enough outcomes exist). Until then: uncalibrated.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any


DEFAULT_BUCKETS = [
    (0.00, 0.50),
    (0.50, 0.60),
    (0.60, 0.70),
    (0.70, 0.75),
    (0.75, 0.80),
    (0.80, 0.85),
    (0.85, 0.90),
    (0.90, 0.95),
    (0.95, 1.01),
]

MIN_SAMPLES_FOR_CALIBRATION = 30  # need enough history before claiming calibrated P


def _bucket_key(p: float) -> str:
    x = max(0.0, min(1.0, float(p)))
    for lo, hi in DEFAULT_BUCKETS:
        if lo <= x < hi:
            return f"{lo:.2f}-{hi:.2f}"
    return "0.95-1.01"


class CalibrationStore:
    """Persist per-model reliability tables (bucket → {n, wins})."""

    def __init__(self, path: Path | None = None):
        self.path = path
        self._lock = threading.Lock()
        self._data: dict[str, Any] = {"models": {}, "version": 1}
        if path and path.exists():
            try:
                self._data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass

    def _ensure_model(self, model_id: str) -> dict[str, Any]:
        models = self._data.setdefault("models", {})
        if model_id not in models:
            models[model_id] = {"buckets": {}, "pending": []}
        return models[model_id]

    def record_prediction(
        self,
        model_id: str,
        *,
        raw_probability: float,
        symbol: str | None = None,
        meta: dict[str, Any] | None = None,
    ) -> str:
        """Queue a prediction awaiting outcome; returns prediction_id."""
        with self._lock:
            m = self._ensure_model(model_id)
            pid = f"{model_id}:{int(time.time() * 1000)}:{len(m['pending'])}"
            m["pending"].append(
                {
                    "id": pid,
                    "raw_probability": float(raw_probability),
                    "bucket": _bucket_key(raw_probability),
                    "symbol": symbol,
                    "ts": time.time(),
                    "meta": meta or {},
                }
            )
            # keep pending bounded
            if len(m["pending"]) > 5000:
                m["pending"] = m["pending"][-5000:]
            self._save()
            return pid

    def resolve_outcome(self, model_id: str, prediction_id: str, success: bool) -> bool:
        """Apply trade outcome to calibration bucket."""
        with self._lock:
            m = self._ensure_model(model_id)
            pending = m.get("pending") or []
            hit = None
            for i, row in enumerate(pending):
                if row.get("id") == prediction_id:
                    hit = pending.pop(i)
                    break
            if not hit:
                return False
            bkey = hit.get("bucket") or _bucket_key(hit.get("raw_probability") or 0)
            buckets = m.setdefault("buckets", {})
            cell = buckets.setdefault(bkey, {"n": 0, "wins": 0})
            cell["n"] = int(cell["n"]) + 1
            if success:
                cell["wins"] = int(cell["wins"]) + 1
            self._save()
            return True

    def seed_bucket(
        self, model_id: str, raw_probability: float, *, n: int, wins: int
    ) -> None:
        """Test / bootstrap helper — does not invent live outcomes."""
        with self._lock:
            m = self._ensure_model(model_id)
            bkey = _bucket_key(raw_probability)
            cell = m.setdefault("buckets", {}).setdefault(bkey, {"n": 0, "wins": 0})
            cell["n"] = int(n)
            cell["wins"] = int(wins)
            self._save()

    def calibrate(self, model_id: str, raw_probability: float) -> dict[str, Any]:
        """Map raw model P → empirical calibrated P for that bucket."""
        raw = max(0.0, min(1.0, float(raw_probability)))
        bkey = _bucket_key(raw)
        with self._lock:
            m = self._ensure_model(model_id)
            cell = (m.get("buckets") or {}).get(bkey) or {"n": 0, "wins": 0}
            n = int(cell.get("n") or 0)
            wins = int(cell.get("wins") or 0)

        if n < MIN_SAMPLES_FOR_CALIBRATION:
            return {
                "raw_probability": round(raw, 4),
                "calibrated_probability": None,
                "calibrated": False,
                "bucket": bkey,
                "samples": n,
                "wins": wins,
                "min_samples": MIN_SAMPLES_FOR_CALIBRATION,
                "rule": "score_is_not_win_probability",
                "note": (
                    "Calibrated probability unavailable — insufficient historical "
                    f"outcomes in bucket {bkey} (n={n}<{MIN_SAMPLES_FOR_CALIBRATION}). "
                    "AI score/model P ≠ win probability."
                ),
            }

        emp = wins / n if n else 0.0
        return {
            "raw_probability": round(raw, 4),
            "calibrated_probability": round(emp, 4),
            "calibrated": True,
            "bucket": bkey,
            "samples": n,
            "wins": wins,
            "min_samples": MIN_SAMPLES_FOR_CALIBRATION,
            "empirical_hit_rate": round(emp, 4),
            "rule": "score_is_not_win_probability",
            "note": (
                f"Bucket {bkey}: {wins}/{n} historical successes "
                f"(empirical hit-rate). Raw model P={raw:.2f} is not win probability."
            ),
        }

    def snapshot(self, model_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            if model_id:
                return dict(self._ensure_model(model_id))
            return json.loads(json.dumps(self._data))

    def _save(self) -> None:
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self._data, indent=2, sort_keys=True), encoding="utf-8"
            )
        except OSError:
            pass


def default_store(data_dir: Path | str | None = None) -> CalibrationStore:
    if data_dir is None:
        return CalibrationStore(None)
    return CalibrationStore(Path(data_dir) / "calibration" / "reliability.json")
