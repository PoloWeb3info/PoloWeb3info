"""Step 7.4 — Strategy Management (Adaptive Entry families + validation)."""

from pathlib import Path

from ai_futures_pro import __version__
from ai_futures_pro.strategy.registry import DEFAULT_STRATEGIES, StrategyManager


def test_version_at_least_073():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 7, 3]


def test_default_catalog_adaptive_families():
    names = {c["name"]: c["enabled"] for c in DEFAULT_STRATEGIES}
    assert names["Trend Pullback"] is True
    assert names["Liquidity Reversal"] is True
    assert names["Range Trading"] is False
    assert names["Trend Following (legacy)"] is False
    assert names["Momentum (legacy)"] is False


def test_manager_persist_toggle_and_backtest(tmp_path: Path):
    mgr = StrategyManager(data_dir=tmp_path)
    snap = mgr.snapshot()
    assert snap["step"] == "7.4"
    assert snap["engine"] == "strategy_management_v1"
    # trend_pullback + liquidity_reversal enabled by default
    assert snap["enabled_count"] == 2
    assert snap["rule"] == "live_only_if_full_proof_pack_beats_baseline"
    table = {r["strategy"]: r["status"] for r in snap["table"]}
    assert table["Trend Pullback"] == "enabled"
    assert table["Liquidity Reversal"] == "enabled"
    assert table["Range Trading"] == "disabled"

    for s in snap["strategies"]:
        bp = s["backtest_performance"]
        assert "trades" in bp
        assert bp["live_validated"] is False
        assert bp["profitability_promised"] is False
        assert bp["status"] == "pending_real_backtest"
        assert s.get("validation", {}).get("live_eligible") is False

    r = mgr.set_enabled("range_trading", True)
    assert r["ok"] is True
    assert r["enabled"] is True
    assert "range_trading" in mgr.enabled_ids()

    mgr2 = StrategyManager(data_dir=tmp_path)
    assert mgr2.get("range_trading")["enabled"] is True

    bp = mgr2.set_backtest_performance(
        "trend_pullback",
        {"trades": 99, "win_rate_pct": 55.0, "status": "updated_seed"},
    )
    assert bp["ok"] is True
    assert bp["backtest_performance"]["trades"] == 99
    assert bp["backtest_performance"]["profitability_promised"] is False


def test_match_report_blocks_disabled_only(tmp_path: Path):
    mgr = StrategyManager(data_dir=tmp_path)
    mgr.set_enabled("range_trading", False)
    report = {
        "decision": "LONG",
        "risk_class": "",
        "multi_timeframe": {"classification": {"alignment": "aligned", "opportunity": "RANGE"}},
        "market_structure": {"bias": "ranging", "event": ""},
        "volume": {},
        "liquidity": {},
        "order_flow": {},
    }
    m = mgr.match_report(report)
    assert "range_trading" in m["matched"]
    assert m["blocked_by_disabled_strategies"] is True

    mgr.set_enabled("range_trading", True)
    m2 = mgr.match_report(report)
    assert m2["blocked_by_disabled_strategies"] is False
