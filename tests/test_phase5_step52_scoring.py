"""Step 5.2 — AI Scoring Model (engineering weights)."""

from ai_futures_pro.decision.scoring import (
    ENGINEERING_WEIGHTS,
    compute_ai_score,
)
from ai_futures_pro.decision.engine import AIDecisionEngine
from ai_futures_pro.candles.engine import CandleEngine


def test_engineering_weights_sum_100():
    assert abs(sum(ENGINEERING_WEIGHTS.values()) - 100.0) < 1e-9
    assert ENGINEERING_WEIGHTS["market_structure"] == 20
    assert ENGINEERING_WEIGHTS["price_action_candle"] == 15
    assert ENGINEERING_WEIGHTS["trend_momentum"] == 15
    assert ENGINEERING_WEIGHTS["liquidity_analysis"] == 15
    assert ENGINEERING_WEIGHTS["futures_intelligence"] == 15
    assert ENGINEERING_WEIGHTS["volume_order_flow"] == 10
    assert ENGINEERING_WEIGHTS["volatility_risk"] == 10


def test_compute_ai_score_breakdown_and_flags():
    report = {
        "decision": "LONG",
        "last_close": 100.0,
        "market_structure": {"bias": "bullish", "flags": {"bos": True}},
        "pattern_context": {"usable": True, "bias": "bull", "score": 80},
        "technical": {
            "tech_score": {"bias": "bull", "bull_families": 3},
            "indicators": {"atr14": 1.0},
            "volatility_regime": "normal",
        },
        "multi_timeframe": {
            "classification": {
                "alignment": "aligned_trend",
                "opportunity": "LONG",
                "risk_class": "standard",
            }
        },
        "liquidity": {
            "entry_eligible": True,
            "sweeps": [{"side": "bullish_sweep"}],
            "structure_confirmation": {"ok": True},
            "premium_discount": {"zone": "discount"},
        },
        "order_flow": {"buy_pressure": True, "cvd_slope": 1.0},
        "volume": {"rel_volume": 1.6},
        "futures_intel": {
            "taker_buy_sell": {"aggressor": "buyers"},
            "cvd": {"bias": "buy"},
            "order_book": {"side": "bid_heavy"},
            "oi": {"direction": "increasing"},
            "funding": {"last_funding_rate": 0.0001},
            "data_quality": {"cancel_signal": False},
        },
        "special_signals": {"primary": {"id": "price_up_oi_up"}, "crowding_risks": []},
        "risk_class": "standard",
    }
    scored = compute_ai_score(report, decision="LONG")
    assert scored["step"] == "5.2"
    assert scored["weight_type"] == "engineering_initial"
    assert scored["not_profitability_proven"] is True
    assert scored["trainable"] is True
    assert 0 <= scored["total"] <= 100
    assert scored["total"] >= 70  # strong aligned long setup
    assert len(scored["categories"]) == 7
    contrib = sum(c["contribution"] for c in scored["categories"].values())
    assert abs(contrib - scored["total"]) < 0.02
    assert scored["categories"]["market_structure"]["weight"] == 20


def test_counter_trend_and_missing_futures_dampen_score():
    weak = compute_ai_score(
        {
            "decision": "LONG",
            "last_close": 50.0,
            "market_structure": {"bias": "bearish"},
            "technical": {
                "tech_score": {"bias": "bear"},
                "indicators": {"atr14": 5.0},
            },
            "multi_timeframe": {
                "classification": {
                    "alignment": "counter_trend",
                    "risk_class": "counter_trend_elevated",
                }
            },
            "futures_intel": {"data_quality": {"cancel_signal": True}, "cancel_signal": True},
            "risk_class": "counter_trend_elevated",
        },
        decision="LONG",
    )
    assert weak["total"] < 55


def test_decision_engine_attaches_ai_score():
    rows = []
    px = 100.0
    t = 1_700_000_000_000
    for i in range(80):
        c = px + 0.25
        rows.append([t + i * 900_000, str(px), str(c + 0.2), str(px - 0.2), str(c), "40"])
        px = c
    series = CandleEngine().parse("SOLUSDT", "15m", rows)
    rep = AIDecisionEngine(min_confirmations=3).evaluate(series)
    assert rep["step"] in {"5.2", "5.3", "5.4"}
    assert "ai_score" in rep
    assert rep["ai_score"]["engine"] == "ai_scoring_model_v1"
    assert rep["score"] == rep["ai_score"]["total"]
    assert "confirm_score" in rep
    assert "engineering_weights_pending_oos_training" in rep["rules"]
