"""Loss Analysis Engine + Strategy Performance Analysis."""

from pathlib import Path

from ai_futures_pro.performance.history import TRADE_HISTORY_FIELDS, TradeHistoryStore
from ai_futures_pro.performance.loss_analysis import (
    LOSS_FACTOR_IDS,
    aggregate_loss_analysis,
    analyze_losing_trade,
    strategy_performance_analysis,
)


def test_loss_factor_ids_cover_user_questions():
    assert set(LOSS_FACTOR_IDS) == {
        "late_entry",
        "trend_reversal",
        "wrong_liquidity_sweep",
        "stop_too_tight",
        "htf_conflict",
        "futures_contrary",
        "correlated_overexposure",
    }
    assert "loss_analysis" in TRADE_HISTORY_FIELDS


def test_analyze_losing_trade_flags_htf_and_tight_sl():
    trade = {
        "position_id": "p_loss",
        "symbol": "ETHUSDT",
        "side": "LONG",
        "status": "closed",
        "trade_outcome": "loss",
        "realized_pnl": -1.25,
        "entry_price": 100.0,
        "exit_price": 99.7,
        "opened_at": 1_700_000_100.0,
        "closed_at": 1_700_000_200.0,
        "signal_generation_time": 1_700_000_000.0,
        "close_reason": "exchange_side_protective_stop",
        "sl_tp_levels": {"stop_loss": 99.85},  # 0.15% — tight
        "strategy_name": "Trend Following",
        "analysis_snapshot": {
            "decision": "LONG",
            "atr": 1.0,  # stop << 0.55 ATR
            "multi_timeframe": {
                "alignment": "counter_trend",
                "bias_1d": "bearish",
                "bias_4h": "bearish",
            },
            "futures": {
                "funding": {"last_funding_rate": 0.0005, "imbalance": "longs_pay_shorts"},
                "open_interest": {"direction": "decreasing", "oi_change_pct": -2.0},
                "cvd": {"bias": "sell"},
                "volume": {"confirm": False, "trend": "falling"},
            },
            "structure": {"zone": "supply", "event": "bos_up"},
            "candle_entry_quality": {
                "ok": False,
                "gates": {"pullback_zone": False, "pressure_fade": True, "candle_confirm": True},
            },
            "advanced_entry": {
                "ok": True,
                "gates": {"pullback": False, "liquidity_sweep": True},
                "regime": "trending",
                "steps": {
                    "2_liquidity_sweep": {
                        "ok": True,
                        "soft": True,
                        "sweep": {"side": "bullish_sweep", "proxy": "choch_up_after_liquidity"},
                    },
                    "5_entry_quality": {"stop_atr_mult": 0.15},
                },
            },
            "entry_reason": "momentum_chase_hh_supply",
        },
    }
    review = analyze_losing_trade(trade, all_trades=[trade])
    assert review["applicable"] is True
    assert review["engine"] == "loss_analysis_engine_v1"
    flagged = set(review["flagged_ids"])
    assert "htf_conflict" in flagged
    assert "stop_too_tight" in flagged
    assert "futures_contrary" in flagged
    assert "late_entry" in flagged
    assert "wrong_liquidity_sweep" in flagged
    assert review["primary_cause"] in LOSS_FACTOR_IDS
    assert review["fills_invented"] is False


def test_correlated_overexposure_with_peer():
    t1 = {
        "position_id": "a",
        "symbol": "AAVEUSDT",
        "side": "LONG",
        "status": "closed",
        "trade_outcome": "loss",
        "realized_pnl": -0.5,
        "entry_price": 100,
        "exit_price": 99,
        "opened_at": 1000.0,
        "closed_at": 2000.0,
        "signal_generation_time": 990.0,
        "sl_tp_levels": {"stop_loss": 98},
        "analysis_snapshot": {},
        "close_reason": "stop",
    }
    peer = {
        "position_id": "b",
        "symbol": "UNIUSDT",
        "side": "LONG",
        "status": "closed",
        "trade_outcome": "win",
        "realized_pnl": 0.4,
        "entry_price": 10,
        "exit_price": 11,
        "opened_at": 900.0,
        "closed_at": 2500.0,
        "sl_tp_levels": {"stop_loss": 9},
        "analysis_snapshot": {},
    }
    review = analyze_losing_trade(t1, all_trades=[t1, peer])
    assert "correlated_overexposure" in review["flagged_ids"]


def test_strategy_performance_prioritises_core_metrics():
    trades = [
        {
            "status": "closed",
            "trade_outcome": "win",
            "realized_pnl": 2.0,
            "strategy_name": "A",
        },
        {
            "status": "closed",
            "trade_outcome": "loss",
            "realized_pnl": -1.0,
            "strategy_name": "A",
        },
        {
            "status": "closed",
            "trade_outcome": "win",
            "realized_pnl": 1.5,
            "strategy_name": "B",
        },
    ]
    spa = strategy_performance_analysis(trades, start_equity=300.0)
    assert spa["priority_metrics"] == [
        "net_profit",
        "profit_factor",
        "expectancy",
        "maximum_drawdown",
    ]
    assert spa["win_rate_is_secondary"] is True
    assert spa["headline"]["net_profit"]["value"] == 2.5
    assert spa["headline"]["profit_factor"]["value"] == 3.5
    assert spa["headline"]["expectancy"]["value"] is not None
    assert "maximum_drawdown" in spa["headline"]
    assert len(spa["strategy_rows"]) == 2
    for row in spa["strategy_rows"]:
        assert "expectancy" in row
        assert "maximum_drawdown_pct" in row
        assert "net_profit" in row


def test_history_close_attaches_loss_analysis(tmp_path: Path):
    store = TradeHistoryStore(data_dir=tmp_path, start_equity=300.0)
    report = {
        "symbol": "BTCUSDT",
        "decision": "LONG",
        "setup_score": 80,
        "ts": 1_700_000_000.0,
        "trade_decision": {
            "classification": "qualified_setup",
            "should_trade": True,
            "candle_entry_quality": {
                "ok": True,
                "gates": {
                    "pullback_zone": True,
                    "pressure_fade": True,
                    "candle_confirm": True,
                },
            },
            "advanced_entry": {
                "ok": True,
                "gates": {
                    "regime": True,
                    "liquidity_sweep": True,
                    "pullback": True,
                    "candle_closes": True,
                    "entry_quality": True,
                },
                "steps": {
                    "1_market_regime": {"regime": "trending"},
                    "2_liquidity_sweep": {
                        "ok": True,
                        "sweep": {"side": "bullish_sweep"},
                    },
                    "5_entry_quality": {"stop_atr_mult": 1.2},
                },
            },
        },
        "multi_timeframe": {
            "classification": {"alignment": "aligned"},
            "biases": {"1d": "bullish", "4h": "bullish"},
        },
        "futures_data": {
            "funding": {"last_funding_rate": 0.00005, "imbalance": "balanced"},
            "open_interest": {"direction": "increasing", "oi_change_pct": 1.2},
        },
        "technical": {"atr": 500.0},
        "strategy_match": {"matched": ["trend_following"]},
        "ai_models": {"engine": "ai_model_stack_v1"},
    }
    store.open_trade(
        position_id="loss1",
        symbol="BTCUSDT",
        side="LONG",
        entry_price=50_000.0,
        stop=49_900.0,
        take_profits=[{"price": 51_000}],
        qty=0.01,
        report=report,
        strategy_name="Trend Following",
        notional=500.0,
        signal_generation_time=1_700_000_000.0,
    )
    closed = store.close_trade(
        position_id="loss1",
        exit_price=49_900.0,
        realized_pnl_delta=-1.0,
        closed_qty=0.01,
        reason="exchange_side_protective_stop",
    )
    assert closed["trade_outcome"] == "loss"
    assert closed["loss_analysis"]["applicable"] is True
    assert closed["analysis_snapshot"].get("futures")
    assert closed["analysis_snapshot"].get("multi_timeframe")

    snap = store.snapshot()
    assert snap["loss_analysis_engine"]["loss_count"] >= 1
    assert snap["strategy_performance_analysis"]["priority_metrics"][0] == "net_profit"
    assert snap["metrics_table"][0]["key"] == "net_profit"
    assert snap["metrics_table"][1]["key"] == "profit_factor"
    assert snap["metrics_table"][2]["key"] == "expectancy"
    assert snap["metrics_table"][3]["key"] == "maximum_drawdown"
    row = next(t for t in snap["table"] if t["position_id"] == "loss1")
    assert row.get("loss_primary_cause") is not None or row.get("loss_flagged_ids") is not None

    agg = aggregate_loss_analysis(store.trades)
    assert agg["reviewed"] >= 1
    assert len(agg["cause_frequency"]) == 7
