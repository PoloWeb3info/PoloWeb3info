"""Step 7.4 — Strategy Management (enable/disable + backtest slots)."""

from pathlib import Path

from ai_futures_pro import __version__
from ai_futures_pro.strategy.registry import DEFAULT_STRATEGIES, StrategyManager


def test_version_at_least_073():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 7, 3]


def test_default_catalog_matches_admin_example():
    names = {c["name"]: c["enabled"] for c in DEFAULT_STRATEGIES}
    assert names["Trend Following"] is True
    assert names["Liquidity Sweep"] is True
    assert names["Breakout"] is True
    assert names["Mean Reversion"] is False
    assert names["Momentum"] is True
    # Counter-trend places at reduced size — enabled by default (admin can disable)
    assert names["Counter-Trend"] is True


def test_manager_persist_toggle_and_backtest(tmp_path: Path):
    mgr = StrategyManager(data_dir=tmp_path)
    snap = mgr.snapshot()
    assert snap["step"] == "7.4"
    assert snap["engine"] == "strategy_management_v1"
    assert snap["enabled_count"] == 5
    assert snap["disabled_count"] == 1
    table = {r["strategy"]: r["status"] for r in snap["table"]}
    assert table["Trend Following"] == "enabled"
    assert table["Mean Reversion"] == "disabled"
    assert table["Counter-Trend"] == "enabled"

    for s in snap["strategies"]:
        bp = s["backtest_performance"]
        assert "trades" in bp
        assert bp["live_validated"] is False
        assert bp["profitability_promised"] is False
        assert bp["status"] == "pending_real_backtest"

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
    # Force counter_trend disabled (default), and strip other match paths
    mgr.set_enabled("counter_trend", False)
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

    # Enable counter-trend → unblocked
    mgr.set_enabled("counter_trend", True)
    m2 = mgr.match_report(report)
    assert m2["blocked_by_disabled_strategies"] is False
