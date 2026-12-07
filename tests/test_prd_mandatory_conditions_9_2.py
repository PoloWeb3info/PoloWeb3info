"""PRD §9.2 — Mandatory Signal Conditions for executable BUY candidates."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.engines.strategy_engine import StrategyEngine
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.execution.engine import OpenPosition, PendingOrder, Portfolio
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.mandatory_conditions import (
    MANDATORY_CONDITIONS,
    MandatoryConditionsConfig,
    apply_mandatory_gate_to_scored,
    evaluate_mandatory_buy_conditions,
    load_signal_snapshots,
    new_signal_id,
    persist_signal_snapshot,
)
from spot_ta_bot.modules.signals.engine import TradeSignal


def _bull_analysis() -> AnalysisSnapshot:
    return AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {"close": 100.0, "ema_trend": "bullish", "rsi": 40.0},
        },
        regression={
            "ready": True,
            "classification": "bullish",
            "trend": "up",
            "near_lower": True,
            "reason": "ok",
            "channel_signals": {"buy_candidates": ["lower_channel_reclaim"]},
        },
    )


def _bull_market() -> MarketSnapshot:
    return MarketSnapshot(
        symbol="BTC/USDT",
        ready=True,
        structure={"trend": "uptrend"},
        order_book={
            "mid": 100.0,
            "spread_bps": 2.0,
            "depth_quote": 100_000.0,
            "liquidity_quote": 100_000.0,
        },
    )


def _bull_mtf() -> dict:
    return {
        "ready": True,
        "direction": {"bias": "bullish"},
        "confirmation": {"bias": "bullish"},
        "confluence": {"buy_candidate": True, "veto": False},
    }


def _portfolio(**kwargs) -> Portfolio:
    pos = kwargs.pop("position", None)
    base = dict(
        quote_usdt=100.0,
        starting_capital_usdt=100.0,
        fills=[],
        pending_orders=[],
    )
    base.update(kwargs)
    portfolio = Portfolio(**base)
    if pos is not None:
        portfolio.position = pos
    return portfolio


def _scored_buy() -> dict:
    return {
        "action": "buy",
        "allow_trade": True,
        "classification": "qualified_candidate",
        "score": 80,
        "score_authorizes_trade": False,
        "reasons": ["engine_buy"],
        "signal": TradeSignal(
            action="buy",
            symbol="BTC/USDT",
            confidence=0.8,
            reasons=("engine_buy",),
            allow_trade=True,
            confirmations=3,
            required_confirmations=3,
        ),
    }


def test_ten_mandatory_conditions_listed() -> None:
    assert len(MANDATORY_CONDITIONS) == 10
    cfg = MandatoryConditionsConfig().as_dict()
    assert cfg["section"] == "9.2_mandatory_signal_conditions"
    assert cfg["conditions"] == list(MANDATORY_CONDITIONS)


def test_all_gates_pass_yields_executable_buy() -> None:
    mandatory = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=_bull_analysis(),
        market=_bull_market(),
        mtf=_bull_mtf(),
        scored=_scored_buy(),
        portfolio=_portfolio(),
        requested_mode="simulation",
        cfg=MandatoryConditionsConfig(stop_loss_pct=1.0, take_profit_pct=1.5, min_rr=1.5),
        price=100.0,
    )
    assert mandatory["executable_buy_candidate"] is True
    assert mandatory["all_passed"] is True
    assert mandatory["failed"] == []
    assert mandatory["signal_id"].startswith("sig_")
    assert mandatory["analysis_snapshot"]["signal_id"] == mandatory["signal_id"]
    assert mandatory["analysis_snapshot"]["regression"]["ready"] is True
    assert len(mandatory["conditions"]) == 10
    assert all(c["passed"] for c in mandatory["conditions"])


def test_htf_veto_blocks_executable_buy() -> None:
    mtf = _bull_mtf()
    mtf["confluence"] = {"buy_candidate": True, "veto": True, "veto_reason": "1h_bearish"}
    mandatory = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=_bull_analysis(),
        market=_bull_market(),
        mtf=mtf,
        scored=_scored_buy(),
        portfolio=_portfolio(),
        requested_mode="simulation",
    )
    assert mandatory["executable_buy_candidate"] is False
    assert "higher_timeframe_confirmation" in mandatory["failed"]


def test_live_soft_htf_allows_neutral_1h_with_bullish_15m(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_SOFT_HTF", "1")
    monkeypatch.setenv("MARKET_TYPE", "spot")  # spot-era soft HTF path (not futures gate)
    monkeypatch.setattr(
        "spot_ta_bot.modules.signals.mandatory_conditions.live_execution_authorized",
        lambda: (True, "authorized"),
    )
    monkeypatch.setattr(
        "spot_ta_bot.modules.signals.mandatory_conditions.security_state",
        lambda: type(
            "S",
            (),
            {
                "live_orders_allowed": True,
                "reason": "authorized",
                "legal_requirements_verified": True,
            },
        )(),
    )
    mtf = {
        "ready": True,
        "direction": {"bias": "neutral", "ema_alignment_bullish": True},
        "confirmation": {"bias": "bullish"},
        "confluence": {"buy_candidate": False, "veto": False},
    }
    mandatory = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=_bull_analysis(),
        market=_bull_market(),
        mtf=mtf,
        scored=_scored_buy(),
        portfolio=_portfolio(),
        requested_mode="live",
        strategy_eval={
            "soft_live_winner": True,
            "any_primary_setup": True,
            "winner": {"strategy_id": "strategy_a_ema_rsi_pullback", "soft_live": True},
        },
    )
    assert "higher_timeframe_confirmation" not in mandatory["failed"]
    assert mandatory["executable_buy_candidate"] is True


def test_insufficient_regression_blocks() -> None:
    analysis = _bull_analysis()
    analysis.regression = {"ready": False, "reason": "insufficient_candles", "channel_signals": {}}
    mtf = _bull_mtf()
    mtf["confluence"] = {"buy_candidate": False, "veto": False}
    mandatory = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=analysis,
        market=_bull_market(),
        mtf=mtf,
        scored=_scored_buy(),
        portfolio=_portfolio(),
        requested_mode="simulation",
    )
    assert "regression_valid" in mandatory["failed"]
    assert "primary_strategy_setup" in mandatory["failed"]


def test_regression_ready_without_buy_signal_blocks() -> None:
    """Ready engine alone is not enough — need Regression Trend buy/setup signal."""
    analysis = _bull_analysis()
    analysis.regression = {
        "ready": True,
        "reason": "ok",
        "classification": "sideways",
        "trend": "flat",
        "near_lower": False,
        "channel_signals": {"buy_candidates": [], "active_codes": []},
    }
    mandatory = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=analysis,
        market=_bull_market(),
        mtf=_bull_mtf(),
        scored=_scored_buy(),
        portfolio=_portfolio(),
        requested_mode="simulation",
        strategy_eval={"any_primary_setup": True, "winner": {"strategy_id": "strategy_a_ema_rsi_pullback"}},
        market_detection={"opportunity_detected": True},
        cfg=MandatoryConditionsConfig(
            stop_loss_pct=1.0,
            take_profit_pct=1.5,
            min_rr=1.5,
            require_regression_trend_signal=True,
        ),
    )
    assert "regression_valid" in mandatory["failed"]
    assert mandatory["executable_buy_candidate"] is False


def test_regression_buy_code_passes_signal_gate() -> None:
    analysis = _bull_analysis()
    # Explicit reclaim code — must pass even if we strip near_lower
    analysis.regression = {
        "ready": True,
        "reason": "ok",
        "classification": "sideways",
        "trend": "flat",
        "near_lower": False,
        "channel_signals": {"buy_candidates": ["lower_channel_reclaim"], "active_codes": []},
    }
    mandatory = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=analysis,
        market=_bull_market(),
        mtf=_bull_mtf(),
        scored=_scored_buy(),
        portfolio=_portfolio(),
        requested_mode="simulation",
        strategy_eval={"any_primary_setup": True, "winner": {"strategy_id": "strategy_b_regression_channel_reclaim"}},
        market_detection={"opportunity_detected": True},
        cfg=MandatoryConditionsConfig(
            stop_loss_pct=1.0,
            take_profit_pct=1.5,
            min_rr=1.5,
            require_regression_trend_signal=True,
        ),
    )
    assert "regression_valid" not in mandatory["failed"]


def test_spread_and_daily_loss_and_conflict_and_live() -> None:
    # Wide spread
    mkt = _bull_market()
    mkt.order_book = {"mid": 100.0, "spread_bps": 80.0, "depth_quote": 100_000.0}
    wide = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=_bull_analysis(),
        market=mkt,
        mtf=_bull_mtf(),
        scored=_scored_buy(),
        portfolio=_portfolio(),
        requested_mode="simulation",
    )
    assert "spread_and_liquidity" in wide["failed"]

    # Conflicting position
    pos = OpenPosition(
        symbol="BTC/USDT",
        qty=0.001,
        entry_px=100.0,
        stop_px=99.0,
        take_px=101.5,
        opened_at=1.0,
        size_usdt=10.0,
    )
    conflict = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=_bull_analysis(),
        market=_bull_market(),
        mtf=_bull_mtf(),
        scored=_scored_buy(),
        portfolio=_portfolio(position=pos),
        requested_mode="simulation",
    )
    assert "no_conflicting_position_or_entry" in conflict["failed"]

    # Pending buy entry
    pending = PendingOrder(
        order_id="o1",
        symbol="BTC/USDT",
        side="buy",
        order_type="limit",
        qty=0.001,
        price=99.0,
        status="open",
    )
    pend = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=_bull_analysis(),
        market=_bull_market(),
        mtf=_bull_mtf(),
        scored=_scored_buy(),
        portfolio=_portfolio(pending_orders=[pending]),
        requested_mode="simulation",
    )
    assert "no_conflicting_position_or_entry" in pend["failed"]

    # Daily loss hit
    import time

    fills = [{"ts": time.time(), "pnl": -10.0}]
    loss = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=_bull_analysis(),
        market=_bull_market(),
        mtf=_bull_mtf(),
        scored=_scored_buy(),
        portfolio=_portfolio(fills=fills),
        requested_mode="simulation",
        cfg=MandatoryConditionsConfig(max_daily_loss_pct=5.0),  # 5 USDT on 100 capital
    )
    assert "daily_loss_limit" in loss["failed"]

    # Live mode blocked without legal unlock
    live = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=_bull_analysis(),
        market=_bull_market(),
        mtf=_bull_mtf(),
        scored=_scored_buy(),
        portfolio=_portfolio(),
        requested_mode="live",
    )
    assert "execution_mode_and_legal" in live["failed"]


def test_gate_demotes_buy_when_mandatory_fails() -> None:
    mandatory = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=_bull_analysis(),
        market=_bull_market(),
        mtf={"ready": False},
        scored=_scored_buy(),
        portfolio=_portfolio(),
        requested_mode="simulation",
        signal_id="sig_testfixed",
    )
    gated = apply_mandatory_gate_to_scored(_scored_buy(), mandatory)
    assert gated["action"] == "hold"
    assert gated["allow_trade"] is False
    assert gated["executable_buy_candidate"] is False
    assert gated["signal_id"] == "sig_testfixed"
    assert "mandatory_conditions_failed" in gated["reasons"]
    assert isinstance(gated["signal"], TradeSignal)
    assert gated["signal"].action == "hold"
    assert gated["signal"].signal_id == "sig_testfixed"


def test_strategy_requires_executable_buy_candidate() -> None:
    strat = StrategyEngine()
    blocked = strat.decide(
        {
            "allow_trade": True,
            "action": "buy",
            "classification": "qualified_candidate",
            "score": 80,
            "score_authorizes_trade": False,
            "executable_buy_candidate": False,
            "market_detection": {"opportunity_detected": True},
            "strategy_id": "strategy_a_ema_rsi_pullback",
        }
    )
    assert blocked["execute"] is False
    assert blocked["reason"] == "mandatory_conditions_not_met"

    ok = strat.decide(
        {
            "allow_trade": True,
            "action": "buy",
            "classification": "qualified_candidate",
            "score": 80,
            "score_authorizes_trade": False,
            "executable_buy_candidate": True,
            "signal_id": "sig_ok",
            "market_detection": {"opportunity_detected": True},
            "strategy_id": "strategy_a_ema_rsi_pullback",
            "risk_validation": {"passed": True, "rejected": False, "failed": []},
            "position_sizing": {"ok": True, "quantity": 0.01, "position_size_usdt": 25.0},
            "order_placement": {"ok": True, "style": "limit", "chase_price": False},
        }
    )
    assert ok["execute"] is True
    assert ok["executable_buy_candidate"] is True
    assert ok["signal_id"] == "sig_ok"


def test_unique_ids_and_snapshot_persist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    a = new_signal_id()
    b = new_signal_id()
    assert a != b
    assert a.startswith("sig_")

    mandatory = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=_bull_analysis(),
        market=_bull_market(),
        mtf=_bull_mtf(),
        scored=_scored_buy(),
        portfolio=_portfolio(),
        requested_mode="simulation",
        signal_id=a,
    )
    saved = persist_signal_snapshot(mandatory)
    assert saved["ok"] is True
    assert saved["signal_id"] == a
    loaded = load_signal_snapshots(limit=10)
    assert loaded["ok"] is True
    assert any(s.get("signal_id") == a for s in loaded["snapshots"])
    snap = next(s for s in loaded["snapshots"] if s["signal_id"] == a)
    assert snap["analysis_snapshot"]["symbol"] == "BTC/USDT"
    assert "indicators" in snap["analysis_snapshot"]
    assert "regression" in snap["analysis_snapshot"]


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_admin_mandatory_endpoints(env: Path) -> None:
    client = TestClient(app)
    r = client.get("/api/admin/signals/mandatory", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "9.2_mandatory_signal_conditions"
    assert len(body["conditions"]) == 10

    r2 = client.get("/api/admin/signals/snapshots", headers={"X-Admin-Password": "change-me"})
    assert r2.status_code == 200
    assert r2.json()["ok"] is True

    r3 = client.get("/api/admin/signals/?live=false", headers={"X-Admin-Password": "change-me"})
    assert r3.status_code == 200
    j = r3.json()
    assert "9.2_mandatory_signal_conditions" in j["sections"]
    assert "mandatory_signal_conditions_9_2" in j["features"]
    assert "unique_signal_ids" in j["features"]
