"""Step 7.6 — Trade History & Performance."""

from pathlib import Path

from ai_futures_pro import __version__
from ai_futures_pro.performance.history import TRADE_HISTORY_FIELDS, TradeHistoryStore
from ai_futures_pro.performance.metrics import (
    PERFORMANCE_METRIC_FIELDS,
    compute_performance,
    consecutive_streaks,
)


def test_version_at_least_075():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 7, 5]


def test_trade_and_metric_fields():
    assert set(TRADE_HISTORY_FIELDS) == {
        "signal_generation_time",
        "analysis_snapshot",
        "entry_reason",
        "entry_price",
        "sl_tp_levels",
        "exit_price",
        "fees",
        "funding",
        "slippage",
        "realized_pnl",
        "strategy_name",
        "ai_model_version",
        "trade_outcome",
        "loss_analysis",
        "outcome_learning",
    }
    assert len(PERFORMANCE_METRIC_FIELDS) == 10
    assert "strategy_wise_performance" in PERFORMANCE_METRIC_FIELDS


def test_open_close_persist_and_snapshot(tmp_path: Path):
    store = TradeHistoryStore(data_dir=tmp_path, start_equity=300.0)
    report = {
        "symbol": "BTCUSDT",
        "decision": "LONG",
        "setup_score": 82,
        "ts": 1_700_000_000.0,
        "trade_decision": {"classification": "qualified_setup", "should_trade": True},
        "strategy_match": {"matched": ["trend_following"], "matched_enabled": ["trend_following"]},
        "ai_models": {"engine": "ai_model_stack_v1"},
        "multi_timeframe": {"classification": {"alignment": "aligned"}},
    }
    opened = store.open_trade(
        position_id="p1",
        symbol="BTCUSDT",
        side="LONG",
        entry_price=100.0,
        stop=98.0,
        take_profits=[{"price": 102}, {"price": 104}],
        qty=1.0,
        report=report,
        strategy_name="Trend Following",
        notional=100.0,
    )
    assert opened["status"] == "open"
    assert opened["strategy_name"] == "Trend Following"
    assert opened["ai_model_version"] == "ai_model_stack_v1"
    assert opened["analysis_snapshot"]["decision"] == "LONG"
    assert opened["fees"] > 0
    assert opened["fills_invented"] is False
    assert opened["funding"] == 0.0

    # Partial then final close
    store.record_partial(
        position_id="p1",
        exit_price=101.0,
        closed_qty=0.3,
        realized_pnl_delta=0.3,
        remaining_qty=0.7,
    )
    closed = store.close_trade(
        position_id="p1",
        exit_price=103.0,
        realized_pnl_delta=2.1,
        closed_qty=0.7,
        reason="manual_close",
    )
    assert closed["status"] == "closed"
    assert closed["trade_outcome"] in {"win", "loss", "breakeven"}
    assert closed["exit_price"] == 103.0
    assert abs(
        closed["realized_pnl"]
        - (closed["gross_pnl"] - closed["fees"] - closed["funding"])
    ) < 1e-9
    assert all(f in closed for f in TRADE_HISTORY_FIELDS)

    # Persist reload
    store2 = TradeHistoryStore(data_dir=tmp_path, start_equity=300.0)
    snap = store2.snapshot()
    assert snap["step"] == "7.6"
    assert snap["closed_count"] == 1
    assert snap["profitability_promised"] is False
    assert snap["rule"] == "history_supports_strategy_review_proposals_only"
    assert snap["auto_mutation_allowed"] is False
    assert "trade_outcome_learning" in snap
    assert len(snap["metrics_table"]) >= 10
    assert snap["metrics_table"][0]["key"] == "net_profit"
    assert "loss_analysis_engine" in snap
    assert "strategy_performance_analysis" in snap
    assert snap["performance"]["win_rate"]["wins"] >= 1


def test_performance_metrics_and_strategy_signal():
    trades = [
        {
            "status": "closed",
            "realized_pnl": 2.0,
            "trade_outcome": "win",
            "strategy_name": "Trend Following",
        },
        {
            "status": "closed",
            "realized_pnl": 1.5,
            "trade_outcome": "win",
            "strategy_name": "Trend Following",
        },
        {
            "status": "closed",
            "realized_pnl": -1.0,
            "trade_outcome": "loss",
            "strategy_name": "Trend Following",
        },
        {
            "status": "closed",
            "realized_pnl": -2.0,
            "trade_outcome": "loss",
            "strategy_name": "Mean Reversion",
        },
        {
            "status": "closed",
            "realized_pnl": -1.5,
            "trade_outcome": "loss",
            "strategy_name": "Mean Reversion",
        },
        {
            "status": "closed",
            "realized_pnl": -1.0,
            "trade_outcome": "loss",
            "strategy_name": "Mean Reversion",
        },
        {
            "status": "closed",
            "realized_pnl": -0.5,
            "trade_outcome": "loss",
            "strategy_name": "Mean Reversion",
        },
        {
            "status": "closed",
            "realized_pnl": -0.5,
            "trade_outcome": "loss",
            "strategy_name": "Mean Reversion",
        },
    ]
    # pad mean reversion to 5 losses already; trend has 3 trades
    perf = compute_performance(trades, start_equity=300.0)
    assert perf["trade_count"] == 8
    assert perf["win_rate"]["wins"] == 2
    assert perf["profit_factor"]["value"] is not None
    assert perf["average_win"]["value"] > 0
    assert perf["average_loss"]["value"] < 0
    assert "maximum_drawdown_pct" in perf["maximum_drawdown"]
    assert perf["profitability_promised"] is False
    rows = {r["strategy_name"]: r for r in perf["strategy_wise_performance"]["rows"]}
    assert "Trend Following" in rows
    assert "Mean Reversion" in rows
    assert rows["Mean Reversion"]["recommendation"] == "consider_disable"
    streaks = consecutive_streaks([t["trade_outcome"] for t in trades])
    assert streaks["max_consecutive_losses"] >= 3
