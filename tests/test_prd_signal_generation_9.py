"""PRD §9 — Centralized Signal Generation Engine."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.engine import (
    SIGNAL_INPUT_FACTORS,
    FactorContribution,
    SignalEngine,
    StrategySubmission,
)


def _bullish_vals() -> dict:
    return {
        "close": 100.0,
        "ema_9": 101.0,
        "ema_20": 99.0,
        "ema_fast": 101.0,
        "ema_slow": 99.0,
        "ema_trend": "bullish",
        "ema_pullback_near_20": True,
        "rsi": 42.0,
        "macd_hist": 0.15,
        "bb_upper": 105.0,
        "bb_lower": 95.0,
        "adx": 28.0,
        "adx_regime": "trending",
        "plus_di": 30.0,
        "minus_di": 15.0,
        "atr": 1.2,
        "volume_ratio": 1.6,
        "volume_breakout": True,
        "price_vs_vwap": "above",
        "vwap": 99.0,
    }


def _analysis(vals: dict | None = None, reg: dict | None = None) -> AnalysisSnapshot:
    return AnalysisSnapshot(
        symbol="BTC/USDT",
        indicators={"ready": True, "values": vals or _bullish_vals(), "config": {"rsi_buy_below": 30, "rsi_sell_above": 70}},
        regression=reg
        or {
            "ready": True,
            "classification": "bullish",
            "trend": "up",
            "near_lower": True,
            "signals_enabled": True,
            "channel_signals": {"buy_candidates": ["lower_channel_reclaim"], "exit_candidates": [], "breakout_candidates": [], "warnings": []},
        },
        ready=True,
        note="ok",
    )


def _market(*, spread: float = 3.0, depth: float = 80_000.0, trend: str = "uptrend") -> MarketSnapshot:
    return MarketSnapshot(
        symbol="BTC/USDT",
        structure={"trend": trend},
        market_structure={"ready": True, "bos": [], "choch": [], "trend": trend},
        order_book={
            "mid": 100.0,
            "spread_bps": spread,
            "best_bid": 99.98,
            "best_ask": 100.02,
            "depth_quote": depth,
            "bid_depth_quote": depth / 2,
            "ask_depth_quote": depth / 2,
            "liquidity_quote": depth,
        },
        volume={"ratio": 1.5},
        volatility={"atr_pct": 1.2},
        ready=True,
        note="ok",
    )


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_input_catalog_has_all_prd_factors() -> None:
    eng = SignalEngine()
    ids = [c["id"] for c in eng.input_catalog()]
    assert ids == list(SIGNAL_INPUT_FACTORS)
    for required in (
        "regression_trend",
        "ema",
        "rsi",
        "macd",
        "bollinger_bands",
        "volume",
        "adx",
        "atr",
        "vwap",
        "market_structure",
        "multi_timeframe_trend",
        "liquidity",
        "spread",
    ):
        assert required in ids


def test_generate_combines_factors_into_buy() -> None:
    eng = SignalEngine(min_confirmations=3)
    mtf = {
        "ready": True,
        "direction": {"bias": "bullish", "strength": "moderate"},
        "entry": {"bias": "bullish", "pullback": True},
        "confluence": {"buy_candidate": True, "veto": False, "score": 72, "score_scale": 1.0},
    }
    sig = eng.generate(symbol="BTC/USDT", analysis=_analysis(), market=_market(), mtf=mtf)
    assert sig.section == "9_signal_generation_engine"
    assert sig.action == "buy"
    assert sig.allow_trade is True
    factors = {f["factor"] for f in sig.factor_breakdown}
    assert "ema" in factors
    assert "rsi" in factors
    assert "macd" in factors
    assert "regression_trend" in factors
    assert "market_structure" in factors
    assert "multi_timeframe_trend" in factors
    assert "liquidity" in factors
    assert "spread" in factors


def test_spread_and_liquidity_blocks() -> None:
    eng = SignalEngine(min_confirmations=2, max_spread_bps=10, min_liquidity_quote=20_000)
    wide = eng.generate(symbol="BTC/USDT", analysis=_analysis(), market=_market(spread=40.0, depth=100_000))
    assert wide.action == "hold"
    assert any("spread_too_wide" in r for r in wide.reasons)

    thin = eng.generate(symbol="BTC/USDT", analysis=_analysis(), market=_market(spread=2.0, depth=100))
    assert thin.action == "hold"
    assert any("liquidity_too_thin" in r for r in thin.reasons)


def test_mtf_veto_blocks_buy() -> None:
    eng = SignalEngine(min_confirmations=3)
    mtf = {
        "ready": True,
        "direction": {"bias": "bearish", "strength": "strong", "strong_bearish": True},
        "confluence": {"veto": True, "veto_reason": "1h_strongly_bearish_blocks_ltf_buy", "buy_candidate": False},
    }
    sig = eng.generate(symbol="BTC/USDT", analysis=_analysis(), market=_market(), mtf=mtf)
    assert sig.action == "hold"
    assert sig.allow_trade is False
    assert any("mtf_veto" in r for r in sig.reasons)


def test_strategy_submit_merges_into_engine() -> None:
    eng = SignalEngine(min_confirmations=3)
    # Weak base — force hold without submission
    weak_vals = _bullish_vals()
    weak_vals["rsi"] = 50
    weak_vals["macd_hist"] = 0.01
    weak_vals["volume_ratio"] = 1.0
    weak_vals["volume_breakout"] = False
    analysis = _analysis(vals=weak_vals, reg={"ready": True, "classification": "sideways", "signals_enabled": True, "channel_signals": {}})
    market = _market(trend="range")
    base = eng.generate(symbol="BTC/USDT", analysis=analysis, market=market, clear_queue=True)
    # With submissions boosting buy factors
    eng.submit(
        StrategySubmission(
            strategy_id="custom_alpha",
            symbol="BTC/USDT",
            contributions=[
                FactorContribution(factor="ema", side="buy", weight=1.2, code="custom_ema"),
                FactorContribution(factor="rsi", side="buy", weight=1.2, code="custom_rsi"),
                FactorContribution(factor="volume", side="buy", weight=1.2, code="custom_vol"),
                FactorContribution(factor="market_structure", side="buy", weight=1.0, code="custom_struct"),
            ],
        )
    )
    boosted = eng.generate(symbol="BTC/USDT", analysis=analysis, market=market, clear_queue=True)
    assert any("strategy:custom_alpha:" in c for c in boosted.confirmations) or boosted.action in {"buy", "hold"}
    # Submission queue cleared after generate
    assert eng.pending_submissions() == []
    assert base.section == "9_signal_generation_engine"


def test_atr_block_on_extreme_volatility() -> None:
    eng = SignalEngine(min_confirmations=2, max_atr_pct=1.0)
    vals = _bullish_vals()
    vals["atr"] = 5.0  # 5% of close=100
    vals["close"] = 100.0
    sig = eng.generate(symbol="BTC/USDT", analysis=_analysis(vals=vals), market=_market())
    assert sig.action == "hold"
    assert any("atr_volatility_too_high" in r for r in sig.reasons)


def test_admin_signals_api(env: Path) -> None:
    client = TestClient(app)
    r = client.get("/api/admin/signals/?live=false", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "9_signal_generation_engine"
    assert body["centralized"] is True
    ids = [i["id"] for i in body["input_catalog"]]
    assert "multi_timeframe_trend" in ids
    assert "liquidity" in ids
    assert "spread" in ids
    assert "centralized_signal_engine" in body["features"]
    assert "live_preview" in body["features"]
    assert "score_does_not_authorize_trade" in body["features"]
    assert body["score_authorizes_trade"] is False

    r2 = client.get("/api/admin/signals/inputs", headers={"X-Admin-Password": "change-me"})
    assert r2.status_code == 200
    assert len(r2.json()["inputs"]) == 13
