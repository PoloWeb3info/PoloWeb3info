"""Step 5.4 — Rule / ML / Ensemble + calibrated probability."""

from ai_futures_pro.models.calibration import CalibrationStore, MIN_SAMPLES_FOR_CALIBRATION
from ai_futures_pro.models.engine import AIModelEngine
from ai_futures_pro.models.ensemble import EnsembleEngine
from ai_futures_pro.models.ml_classifier import MLSetupClassifier
from ai_futures_pro.models.rule_based import RuleBasedEngine
from ai_futures_pro.decision.engine import AIDecisionEngine
from ai_futures_pro.candles.engine import CandleEngine


def _strong_long_report():
    return {
        "symbol": "BTCUSDT",
        "decision": "LONG",
        "score": 88,
        "setup_score": 88,
        "ai_score": {"total": 88},
        "last_close": 100000.0,
        "confirmations": [{"ok": True}] * 4,
        "market_structure": {"bias": "bullish"},
        "technical": {
            "tech_score": {"bias": "bull", "bull_families": 3},
            "indicators": {"atr14": 500},
        },
        "multi_timeframe": {
            "classification": {"alignment": "aligned_trend", "opportunity": "LONG"}
        },
        "liquidity": {
            "entry_eligible": True,
            "sweeps": [{"side": "bullish_sweep"}],
        },
        "order_flow": {"buy_pressure": True},
        "volume": {"rel_volume": 1.6},
        "entry_confirmation": True,
        "risk_reward": 2.5,
        "risk_class": "standard",
        "futures_intel": {
            "funding": {"last_funding_rate": 0.0001},
            "oi": {"direction": "increasing"},
        },
    }


def test_rule_ml_ensemble_produce_raw_probability():
    report = _strong_long_report()
    rule = RuleBasedEngine().predict(report)
    ml = MLSetupClassifier().predict(report)
    ens = EnsembleEngine().combine([rule, ml])
    assert 0 < rule["raw_probability"] < 1
    assert 0 < ml["raw_probability"] < 1
    assert ens["kind"] == "ensemble"
    assert ens["decision"] in {"LONG", "SHORT", "WAIT"}
    assert "note" in rule and "not calibrated" in rule["note"].lower().replace("—", "-")


def test_score_is_not_automatically_calibrated_win_probability():
    store = CalibrationStore(None)
    cal = store.calibrate("ensemble_engine_v1", 0.80)
    assert cal["calibrated"] is False
    assert cal["calibrated_probability"] is None
    assert cal["rule"] == "score_is_not_win_probability"
    assert "win probability" in cal["note"].lower()


def test_calibration_uses_historical_bucket_hit_rate():
    store = CalibrationStore(None)
    # Seed 100 outcomes in 0.80–0.85 bucket with 62 wins → empirical 0.62
    store.seed_bucket("ensemble_engine_v1", 0.82, n=100, wins=62)
    cal = store.calibrate("ensemble_engine_v1", 0.80)
    assert cal["samples"] >= MIN_SAMPLES_FOR_CALIBRATION
    assert cal["calibrated"] is True
    assert cal["calibrated_probability"] == 0.62
    # Raw 80% ≠ calibrated 62%
    assert cal["raw_probability"] == 0.8
    assert cal["calibrated_probability"] != cal["raw_probability"]


def test_ai_model_engine_stack():
    engine = AIModelEngine(calibration=CalibrationStore(None))
    out = engine.predict(_strong_long_report())
    assert out["step"] == "5.4"
    assert set(out["models"].keys()) == {
        "rule_based",
        "machine_learning",
        "ensemble",
    }
    primary = out["primary"]
    assert primary["source"] == "ensemble"
    assert primary["raw_probability"] is not None
    assert primary["calibrated"] is False  # no history yet
    assert primary["calibrated_probability"] is None
    assert "score_is_not_win_probability" in out["rules"]
    assert primary["prediction_id"]


def test_decision_engine_attaches_ai_models():
    rows = []
    px = 100.0
    t = 1_700_000_000_000
    for i in range(80):
        c = px + 0.25
        rows.append([t + i * 900_000, str(px), str(c + 0.2), str(px - 0.2), str(c), "40"])
        px = c
    series = CandleEngine().parse("ETHUSDT", "15m", rows)
    models = AIModelEngine(calibration=CalibrationStore(None))
    rep = AIDecisionEngine(min_confirmations=3, ai_models=models).evaluate(series)
    assert rep["step"] == "5.4"
    assert "ai_models" in rep
    assert "raw_probability" in rep
    assert rep.get("probability_calibrated") is False
    assert "score_is_not_win_probability" in rep["rules"]
