"""Step 7.4 — Strategy Management (Entry Decision families + validation)."""

from pathlib import Path

from ai_futures_pro import __version__
from ai_futures_pro.strategy.registry import DEFAULT_STRATEGIES, StrategyManager


def test_version_at_least_073():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 7, 3]


def test_default_catalog_entry_decision_engine():
    names = {c["name"]: c["enabled"] for c in DEFAULT_STRATEGIES}
    assert names["Pullback Continuation"] is True
    assert names["Liquidity Sweep"] is True
    # Legacy trend-following / momentum / breakout CLOSED
    assert names["Trend Following (legacy)"] is False
    assert names["Breakout (legacy)"] is False
    assert names["Momentum (legacy)"] is False
    # Reversal + ranging require separate validation — disabled until proven
    assert names["Mean Reversion"] is False
    assert names["Counter-Trend / Reversal"] is False


def test_manager_persist_toggle_and_backtest(tmp_path: Path):
    mgr = StrategyManager(data_dir=tmp_path)
    snap = mgr.snapshot()
    assert snap["step"] == "7.4"
    assert snap["engine"] == "strategy_management_v1"
    assert snap["enabled_count"] == 2  # pullback_continuation + liquidity_sweep
    assert snap["disabled_count"] == 5
    assert snap["rule"] == "live_only_if_proven_better_than_old"
    table = {r["strategy"]: r["status"] for r in snap["table"]}
    assert table["Pullback Continuation"] == "enabled"
    assert table["Trend Following (legacy)"] == "disabled"
    assert table["Mean Reversion"] == "disabled"

    for s in snap["strategies"]:
        bp = s["backtest_performance"]
        assert "trades" in bp
        assert bp["live_validated"] is False
        assert bp["profitability_promised"] is False
        assert bp["status"] == "pending_real_backtest"
        assert s.get("validation", {}).get("live_eligible") is False

    r = mgr.set_enabled("mean_reversion", True)
    assert r["ok"] is True
    assert r["enabled"] is True
    assert "mean_reversion" in mgr.enabled_ids()

    # Reload from disk
    mgr2 = StrategyManager(data_dir=tmp_path)
    assert mgr2.get("mean_reversion")["enabled"] is True

    bp = mgr2.set_backtest_performance(
        "momentum",
        {"trades": 99, "win_rate_pct": 55.0, "status": "updated_seed"},
    )
    assert bp["ok"] is True
    assert bp["backtest_performance"]["trades"] == 99
    assert bp["backtest_performance"]["profitability_promised"] is False


def test_match_report_blocks_disabled_only(tmp_path: Path):
    mgr = StrategyManager(data_dir=tmp_path)
    # counter_trend disabled by default
    report = {
        "decision": "LONG",
        "risk_class": "counter_trend_elevated",
        "multi_timeframe": {"classification": {"alignment": "counter_trend"}},
        "market_structure": {"bias": "bearish", "event": ""},
        "volume": {},
        "liquidity": {},
        "order_flow": {},
    }
    m = mgr.match_report(report)
    assert "counter_trend" in m["matched"]
    assert m["blocked_by_disabled_strategies"] is True
    assert m["tradeable_by_strategy"] is False

    # Enable counter-trend → match unblocked at registry level
    # (Entry Decision Engine still requires separate validation for live/paper)
    mgr.set_enabled("counter_trend", True)
    m2 = mgr.match_report(report)
    assert m2["blocked_by_disabled_strategies"] is False
