"""PRD §9.1 — Signal Scoring (weighted 100 + Strong/Qualified/Reject)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.engines.strategy_engine import StrategyEngine
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.scoring import (
    CLASSIFICATION_QUALIFIED,
    CLASSIFICATION_REJECT,
    CLASSIFICATION_STRONG,
    SCORE_WEIGHTS,
    SignalScoringConfig,
    apply_score_gate,
    classify_score,
    score_signal,
)


def test_weights_sum_to_100() -> None:
    assert sum(SCORE_WEIGHTS.values()) == 100
    cfg = SignalScoringConfig().normalized().as_dict()
    assert cfg["total"] == 100
    assert cfg["score_authorizes_trade"] is False
    assert cfg["weights"]["1h Trend"] == 15
    assert cfg["weights"]["15m Trend"] == 15
    assert cfg["weights"]["Regression Trend"] == 15
    assert cfg["weights"]["Regression Channel Setup"] == 10
    assert cfg["weights"]["EMA Confirmation"] == 10
    assert cfg["weights"]["RSI Confirmation"] == 10
    assert cfg["weights"]["Volume Confirmation"] == 10
    assert cfg["weights"]["Market Structure"] == 5
    assert cfg["weights"]["Liquidity and Spread"] == 5
    assert cfg["weights"]["Risk/Reward"] == 5


def test_classification_bands() -> None:
    assert classify_score(90) == CLASSIFICATION_STRONG
    assert classify_score(85) == CLASSIFICATION_STRONG
    assert classify_score(84) == CLASSIFICATION_QUALIFIED
    assert classify_score(80) == CLASSIFICATION_QUALIFIED
    assert classify_score(79) == CLASSIFICATION_REJECT
    assert classify_score(75) == CLASSIFICATION_REJECT
    assert classify_score(0) == CLASSIFICATION_REJECT


def _bull_analysis() -> AnalysisSnapshot:
    return AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {
                "close": 100.0,
                "ema_9": 101.0,
                "ema_20": 99.0,
                "ema_trend": "bullish",
                "ema_crossover_bullish": True,
                "ema_pullback_near_20": True,
                "rsi": 40.0,
                "macd_hist": 0.2,
                "atr": 1.0,
                "volume_ratio": 1.8,
                "volume_breakout": True,
                "price_vs_vwap": "above",
            },
            "config": {"rsi_buy_below": 30, "rsi_sell_above": 70},
        },
        regression={
            "ready": True,
            "classification": "bullish",
            "near_lower": True,
            "channel_signals": {"buy_candidates": ["lower_channel_reclaim"]},
        },
    )


def _bull_market() -> MarketSnapshot:
    return MarketSnapshot(
        symbol="BTC/USDT",
        ready=True,
        structure={"trend": "uptrend"},
        market_structure={"bos": [{"direction": "bullish"}], "choch": []},
        order_book={"spread_bps": 2.0, "depth_quote": 100_000.0, "liquidity_quote": 100_000.0},
        volume={"ratio": 1.8},
        volatility={"atr_pct": 1.0},
    )


def _bull_mtf() -> dict:
    return {
        "ready": True,
        "direction": {"bias": "bullish", "strength": "strong"},
        "confirmation": {"bias": "bullish", "strength": "moderate"},
        "entry": {"bias": "bullish", "pullback": True},
        "confluence": {"buy_candidate": True, "veto": False, "score": 80, "score_scale": 1.0},
    }


def test_high_confluence_scores_strong_or_qualified() -> None:
    out = score_signal(
        analysis=_bull_analysis(),
        market=_bull_market(),
        mtf=_bull_mtf(),
        cfg=SignalScoringConfig(stop_loss_pct=1.0, take_profit_pct=1.5),
        side="buy",
    )
    assert out["section"] == "9.1_signal_scoring"
    assert out["score_authorizes_trade"] is False
    assert out["engineering_parameters_only"] is True
    assert out["score"] >= 75
    assert out["classification"] in {CLASSIFICATION_STRONG, CLASSIFICATION_QUALIFIED}
    assert len(out["components"]) == 10
    assert sum(c["weight"] for c in out["components"]) == 100


def test_score_gate_never_authorizes_and_reject_demotes() -> None:
    # High score alone must not authorize
    scoring = {"classification": CLASSIFICATION_STRONG, "score": 92}
    gated = apply_score_gate(allow_trade=False, action="hold", scoring=scoring)
    assert gated["allow_trade"] is False
    assert gated["score_gate"]["would_authorize_from_score_alone"] is False
    assert gated["score_gate"]["score_authorizes_trade"] is False

    # Reject demotes an otherwise allowed BUY
    scoring_r = {"classification": CLASSIFICATION_REJECT, "score": 40}
    gated_r = apply_score_gate(allow_trade=True, action="buy", scoring=scoring_r)
    assert gated_r["allow_trade"] is False
    assert gated_r["action"] == "hold"
    assert "score_reject_blocks_allow_trade" in gated_r["score_gate"]["reasons"]


def test_strategy_refuses_reject_and_score_authorization() -> None:
    strat = StrategyEngine()
    rejected = strat.decide({"allow_trade": True, "action": "buy", "classification": "reject", "score": 40})
    assert rejected["execute"] is False
    assert rejected["reason"] == "score_classification_reject"

    # Even if a buggy caller sets score_authorizes_trade=True, strategy refuses
    banned = strat.decide(
        {"allow_trade": True, "action": "buy", "classification": "strong_candidate", "score_authorizes_trade": True}
    )
    assert banned["execute"] is False
    assert banned["reason"] == "score_must_not_authorize_trade"

    ok = strat.decide(
        {
            "allow_trade": True,
            "action": "buy",
            "classification": "qualified_candidate",
            "score": 78,
            "score_authorizes_trade": False,
            "executable_buy_candidate": True,
            "market_detection": {"opportunity_detected": True},
            "strategy_id": "strategy_a_ema_rsi_pullback",
            "risk_validation": {"passed": True, "rejected": False, "failed": []},
            "position_sizing": {"ok": True, "quantity": 0.01, "position_size_usdt": 25.0},
            "order_placement": {"ok": True, "style": "limit", "chase_price": False},
        }
    )
    assert ok["execute"] is True
    assert ok["score_authorizes_trade"] is False
    assert ok["executable_buy_candidate"] is True


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_admin_scoring_endpoint(env: Path) -> None:
    client = TestClient(app)
    r = client.get("/api/admin/signals/scoring", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "9.1_signal_scoring"
    assert body["score_authorizes_trade"] is False
    assert body["settings"]["total"] == 100
    assert "Strong Candidate" in body["settings"]["classification"]["strong_candidate"] or body["settings"][
        "strong_min"
    ] == 85

    r2 = client.get("/api/admin/signals/?live=false", headers={"X-Admin-Password": "change-me"})
    assert r2.status_code == 200
    j = r2.json()
    assert "9.1_signal_scoring" in j["sections"]
    assert "score_does_not_authorize_trade" in j["features"]
    assert j["score_authorizes_trade"] is False
