"""PRD §11 — How the Bot Should Place a Trade (Step 1 Market Detection)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.engines.strategy_engine import StrategyEngine
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.engine import SignalEngine
from spot_ta_bot.modules.trade_placement import TRADE_PLACEMENT_STEPS, evaluate_market_detection
from spot_ta_bot.modules.trade_placement.market_detection import MARKET_DETECTION_CHECKS
from spot_ta_bot.workflow import WORKFLOW_STAGES


def test_workflow_includes_market_detection_stage() -> None:
    assert "market_detection" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("market_detection") > WORKFLOW_STAGES.index("multi_timeframe_analysis")
    assert WORKFLOW_STAGES.index("market_detection") < WORKFLOW_STAGES.index("signal_generation")


def test_trade_placement_steps_scaffold() -> None:
    assert TRADE_PLACEMENT_STEPS[0]["id"] == "market_detection"
    assert TRADE_PLACEMENT_STEPS[0]["status"] == "implemented"
    assert len(MARKET_DETECTION_CHECKS) == 6


def _full_opportunity_analysis() -> AnalysisSnapshot:
    return AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {
                "close": 100.0,
                "rsi": 42.0,
                "rsi_rising": True,
                "macd_hist": 0.1,
                "ema_pullback_near_20": True,
                "volume_ratio": 1.5,
                "volume_breakout": True,
            },
            "config": {"rsi_buy_below": 30},
        },
        regression={
            "ready": True,
            "classification": "bullish",
            "near_lower": True,
            "channel_signals": {"buy_candidates": ["lower_channel_reclaim"]},
        },
    )


def _mtf() -> dict:
    return {
        "ready": True,
        "direction": {"bias": "bullish"},
        "confirmation": {"bias": "bullish"},
        "entry": {"bias": "bullish", "pullback": True},
        "confluence": {
            "buy_candidate": True,
            "veto": False,
            "checks": [
                {"code": "h1_bullish", "ok": True},
                {"code": "m15_bullish", "ok": True},
                {"code": "m5_pullback", "ok": True},
                {"code": "rsi_bullish_recovery", "ok": True},
                {"code": "regression_lower_reclaim", "ok": True},
                {"code": "volume_confirmation", "ok": True},
            ],
        },
    }


def test_market_detection_full_checklist() -> None:
    det = evaluate_market_detection(
        symbol="BTC/USDT",
        analysis=_full_opportunity_analysis(),
        market=MarketSnapshot(symbol="BTC/USDT", ready=True, volume={"ratio": 1.5}),
        mtf=_mtf(),
    )
    assert det.places_order is False
    assert det.opportunity_detected is True
    assert det.failed == []
    assert len(det.checks) == 6
    d = det.as_dict()
    assert d["hard_rule"] == "no_immediate_buy_on_single_indicator"
    assert d["places_order"] is False


def test_rsi_oversold_alone_is_not_opportunity() -> None:
    analysis = AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {"rsi": 28.0, "close": 100.0},
            "config": {"rsi_buy_below": 30},
        },
        regression={"ready": True},
    )
    det = evaluate_market_detection(
        symbol="BTC/USDT",
        analysis=analysis,
        market=MarketSnapshot(symbol="BTC/USDT", ready=True),
        mtf={"ready": True, "direction": {"bias": "bearish"}, "confirmation": {"bias": "neutral"}},
    )
    assert det.opportunity_detected is False
    assert "rsi_recovery" in det.failed
    assert "positive_1h_trend" in det.failed


def test_rsi_oversold_not_a_buy_vote() -> None:
    eng = SignalEngine()
    analysis = AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {"rsi": 25.0, "close": 100.0, "ema_9": 99.0, "ema_20": 100.0},
            "config": {"rsi_buy_below": 30, "rsi_sell_above": 70},
        },
        regression={"ready": True, "classification": "sideways"},
    )
    market = MarketSnapshot(symbol="BTC/USDT", ready=True, order_book={"spread_bps": 2, "depth_quote": 10_000})
    contribs = eng.collect_core_contributions(analysis=analysis, market=market)
    rsi_buys = [c for c in contribs if c.factor == "rsi" and c.side == "buy"]
    rsi_oversold_buy = [c for c in contribs if c.code == "rsi_oversold"]
    assert rsi_oversold_buy == []
    context = [c for c in contribs if c.code == "rsi_oversold_context_only"]
    assert context and context[0].side == "neutral"
    assert rsi_buys == [] or all(c.code != "rsi_oversold" for c in rsi_buys)


def test_strategy_blocks_buy_without_section_11() -> None:
    strat = StrategyEngine()
    blocked = strat.decide(
        {
            "allow_trade": True,
            "action": "buy",
            "classification": "qualified_candidate",
            "score_authorizes_trade": False,
            "executable_buy_candidate": True,
            "market_detection": {"opportunity_detected": False},
        }
    )
    assert blocked["execute"] is False
    assert blocked["reason"] == "section_11_market_detection_required"


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_admin_trade_placement(env: Path) -> None:
    client = TestClient(app)
    r = client.get("/api/admin/trade-placement/", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "11_how_the_bot_should_place_a_trade"
    assert body["hard_rule"] == "no_immediate_buy_on_single_indicator"
    assert len(body["step_1_checks"]) == 6
    assert body["steps"][0]["id"] == "market_detection"

    r2 = client.get("/api/admin/trade-placement/market-detection", headers={"X-Admin-Password": "change-me"})
    assert r2.status_code == 200
    assert r2.json()["places_order"] is False
    assert r2.json()["step"] == "1_market_detection"
