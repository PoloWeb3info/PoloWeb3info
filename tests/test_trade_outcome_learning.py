"""Trade Outcome Learning — per-close lessons + anti auto-mutation."""

from pathlib import Path

from ai_futures_pro.performance.history import TRADE_HISTORY_FIELDS, TradeHistoryStore
from ai_futures_pro.performance.trade_outcome_learning import (
    OUTCOME_QUESTION_IDS,
    aggregate_outcome_learning,
    analyze_trade_outcome,
    apply_outcome_learning_mutations,
    refuse_auto_mutation,
    strategy_loss_ranking,
)
from ai_futures_pro.strategy.registry import StrategyManager


def _base_trade(**extra):
    t = {
        "position_id": "p1",
        "symbol": "BTCUSDT",
        "side": "LONG",
        "status": "closed",
        "trade_outcome": "loss",
        "realized_pnl": -1.5,
        "entry_price": 100.0,
        "exit_price": 99.0,
        "opened_at": 1_700_000_100.0,
        "closed_at": 1_700_000_500.0,
        "signal_generation_time": 1_700_000_000.0,
        "close_reason": "exchange_side_protective_stop",
        "sl_tp_levels": {
            "stop_loss": 99.8,
            "take_profits": [{"label": "TP1", "price": 102.0, "close_pct": 50}],
        },
        "strategy_name": "Trend Pullback",
        "analysis_snapshot": {
            "atr": 1.0,
            "entry_reason": "weak_pullback_momentum",
            "multi_timeframe": {
                "alignment": "counter_trend",
                "bias_1d": "bearish",
                "bias_4h": "bearish",
            },
            "futures": {
                "funding": {"last_funding_rate": 0.0005, "imbalance": "longs_pay_shorts"},
                "open_interest": {"direction": "decreasing", "oi_change_pct": -2.0},
            },
            "candle_entry_quality": {
                "gates": {"pullback_zone": False, "candle_confirm": False},
            },
            "advanced_entry": {
                "gates": {"pullback": False, "liquidity_sweep": True},
                "steps": {
                    "1_pullback": {"ok": False, "weak": True, "confirmation": "weak"},
                    "2_liquidity_sweep": {
                        "ok": True,
                        "soft": True,
                        "sweep": {"proxy": "choch_up_after_liquidity"},
                    },
                },
            },
            "adaptive_entry": {"family": "trend_pullback"},
            "late_entry": {"late": True, "primary": "atr_extension"},
            "structure": {"zone": "supply"},
        },
        "partials": [],
    }
    t.update(extra)
    return t


def test_outcome_question_ids_match_upgrade5():
    assert OUTCOME_QUESTION_IDS == (
        "late_entry",
        "wrong_liquidity_sweep",
        "weak_pullback_confirmation",
        "stop_too_tight",
        "htf_conflict",
        "futures_contrary",
        "early_tp_missed",
    )
    assert "outcome_learning" in TRADE_HISTORY_FIELDS


def test_analyze_trade_outcome_flags_weak_pullback_and_late():
    review = analyze_trade_outcome(_base_trade())
    assert review["applicable"] is True
    assert review["engine"] == "trade_outcome_learning_v1"
    assert review["auto_mutation_allowed"] is False
    flagged = set(review["flagged_ids"])
    assert "weak_pullback_confirmation" in flagged
    assert "late_entry" in flagged
    assert "htf_conflict" in flagged
    assert "stop_too_tight" in flagged
    assert "futures_contrary" in flagged
    assert "wrong_liquidity_sweep" in flagged
    assert review["fills_invented"] is False
    assert review["mutation_rule"] == "new_versions_require_backtest_and_paper_first"


def test_early_tp_missed_when_mfe_reached_tp_then_loss():
    trade = _base_trade(
        realized_pnl=-0.8,
        trade_outcome="loss",
        exit_price=99.2,
        close_reason="score_exit_giveback",
    )
    review = analyze_trade_outcome(
        trade,
        exit_context={"max_favorable_price": 102.1, "mfe_r": 2.0},
    )
    assert "early_tp_missed" in set(review["flagged_ids"])
    early = next(q for q in review["questions"] if q["id"] == "early_tp_missed")
    assert early["flagged"] is True


def test_wins_also_get_outcome_learning():
    trade = _base_trade(
        trade_outcome="win",
        realized_pnl=2.0,
        exit_price=102.0,
        close_reason="take_profit",
        analysis_snapshot={
            "atr": 1.0,
            "entry_reason": "pullback_confirm",
            "multi_timeframe": {"alignment": "aligned", "bias_1d": "bullish"},
            "futures": {"funding": {"last_funding_rate": 0.00001}},
            "candle_entry_quality": {"gates": {"pullback_zone": True, "candle_confirm": True}},
            "advanced_entry": {"gates": {"pullback": True}},
            "adaptive_entry": {"family": "trend_pullback"},
            "structure": {"zone": "demand"},
        },
        sl_tp_levels={"stop_loss": 98.5, "take_profits": [{"price": 102.0}]},
    )
    review = analyze_trade_outcome(trade)
    assert review["applicable"] is True
    assert review["trade_outcome"] == "win"
    assert review["loss_analysis"] is None or review["loss_analysis"] is None
    # Clean-ish win should not invent early-TP miss
    assert "early_tp_missed" not in set(review["flagged_ids"])


def test_strategy_loss_ranking_picks_worst():
    trades = [
        _base_trade(position_id="a", strategy_name="A", realized_pnl=-5.0),
        _base_trade(position_id="b", strategy_name="A", realized_pnl=-3.0),
        _base_trade(
            position_id="c",
            strategy_name="B",
            realized_pnl=1.0,
            trade_outcome="win",
            exit_price=101.0,
        ),
        _base_trade(position_id="d", strategy_name="B", realized_pnl=-1.0),
    ]
    ranking = strategy_loss_ranking(trades)
    assert ranking["auto_mutation_allowed"] is False
    assert ranking["worst_strategy"]["strategy_name"] == "A"
    assert ranking["worst_strategy"]["gross_loss"] == 8.0
    assert all(r.get("proposal_only") for r in ranking["ranked"])


def test_refuse_auto_mutation_always():
    out = refuse_auto_mutation(
        action="lower_threshold",
        threshold_key="min_score",
        proposed={"min_score": 60},
    )
    assert out["ok"] is False
    assert out["applied"] is False
    assert out["error"] == "auto_mutation_forbidden"
    assert out["required_path"] == ["backtest", "paper", "manual_promote"]
    blocked = apply_outcome_learning_mutations(
        strategy_id="trend_pullback", proposed={"enabled": False}
    )
    assert blocked["applied"] is False


def test_registry_blocks_outcome_learning_disable(tmp_path: Path):
    reg = StrategyManager(data_dir=tmp_path)
    ids = reg.enabled_ids() or list(reg._strategies.keys())
    assert ids
    sid = ids[0]
    before = reg._strategies[sid]["enabled"]
    result = reg.set_enabled(sid, False, source="outcome_learning")
    assert result["ok"] is False
    assert result["error"] == "auto_mutation_forbidden"
    assert reg._strategies[sid]["enabled"] is before
    ok = reg.set_enabled(sid, before, source="admin")
    assert ok["ok"] is True


def test_history_close_persists_outcome_learning(tmp_path: Path):
    store = TradeHistoryStore(data_dir=tmp_path, start_equity=300.0)
    report = {
        "symbol": "ETHUSDT",
        "decision": "LONG",
        "setup_score": 78,
        "ts": 1_700_000_000.0,
        "entry_reason": "weak_pullback_zone",
        "trade_decision": {
            "classification": "qualified_setup",
            "should_trade": True,
            "entry_reason": "weak_pullback_zone",
            "candle_entry_quality": {
                "ok": False,
                "gates": {"pullback_zone": False, "candle_confirm": False},
            },
            "advanced_entry": {
                "ok": False,
                "gates": {"pullback": False, "liquidity_sweep": True},
                "steps": {
                    "1_pullback": {"ok": False, "weak": True, "confirmation": "weak"},
                },
            },
            "adaptive_entry": {"family": "trend_pullback"},
            "late_entry": {"late": True, "primary": "atr_extension"},
        },
        "multi_timeframe": {
            "classification": {"alignment": "mixed"},
            "biases": {"1d": "bearish", "4h": "bearish"},
        },
        "futures_data": {
            "funding": {"last_funding_rate": 0.0004, "imbalance": "longs_pay_shorts"},
            "open_interest": {"direction": "decreasing", "oi_change_pct": -1.5},
        },
        "technical": {"atr": 1.2},
        "strategy_match": {"matched": ["trend_pullback"]},
        "ai_models": {"engine": "ai_model_stack_v1"},
    }
    store.open_trade(
        position_id="learn1",
        symbol="ETHUSDT",
        side="LONG",
        entry_price=100.0,
        stop=99.7,
        take_profits=[{"price": 102.0}],
        qty=1.0,
        report=report,
        strategy_name="Trend Pullback",
        notional=100.0,
        signal_generation_time=1_700_000_000.0,
    )
    closed = store.close_trade(
        position_id="learn1",
        exit_price=99.5,
        realized_pnl_delta=-0.5,
        closed_qty=1.0,
        reason="stop",
        exit_context={"max_favorable_price": 101.5, "mfe_r": 1.5},
    )
    assert closed["trade_outcome"] == "loss"
    ol = closed["outcome_learning"]
    assert ol["applicable"] is True
    assert ol["engine"] == "trade_outcome_learning_v1"
    assert ol["auto_mutation_allowed"] is False
    assert "weak_pullback_confirmation" in set(ol["flagged_ids"])
    assert closed["loss_analysis"]["applicable"] is True

    snap = store.snapshot(limit=10)
    assert snap["trade_outcome_learning"]["engine"] == "trade_outcome_learning_v1"
    assert snap["auto_mutation_allowed"] is False
    assert snap["strategy_loss_ranking"]["auto_mutation_allowed"] is False
    row = next(t for t in snap["table"] if t["position_id"] == "learn1")
    assert row.get("outcome_primary_lesson") or row.get("outcome_flagged_ids")
    agg = aggregate_outcome_learning(store.trades)
    assert agg["closed_count"] == 1
    assert any(r["id"] == "weak_pullback_confirmation" for r in agg["lesson_frequency"])
