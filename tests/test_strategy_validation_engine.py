"""Upgrade 7 — Strategy Validation Engine proof pack before Live."""

from pathlib import Path

from ai_futures_pro.decision.entry_decision_engine import run_entry_decision_engine
from ai_futures_pro.strategy.registry import StrategyManager
from ai_futures_pro.strategy.validation import (
    BASELINE_OLD_LOGIC,
    MIN_SAMPLE_TRADES,
    can_authorize_live,
    compare_to_baseline,
    default_validation,
    promote_from_metrics,
    proof_pack_status,
)
from ai_futures_pro.strategy.validation_engine import (
    apply_evidence_pack,
    evaluate_strategy_validation,
    normalize_metrics,
    refuse_live_without_proof,
)


def _good_metrics(*, trades: int = 25, costs: bool = True, real: bool = True):
    return {
        "ok": True,
        "net_profit": 12.5,
        "profit_factor": 1.9,
        "expectancy": 0.45,
        "maximum_drawdown_pct": 1.0,
        "trades": trades,
        "costs_included": costs,
        "real": real,
        "status": "real" if real else "illustrative",
        "fills_invented": False,
        "profitability_promised": False,
    }


def test_min_sample_constant():
    assert MIN_SAMPLE_TRADES == 20


def test_paper_alone_cannot_grant_live():
    row = default_validation("trend_pullback")
    promoted = promote_from_metrics(
        row,
        paper_metrics=_good_metrics(),
        baseline=BASELINE_OLD_LOGIC,
    )
    # Paper may advance stage, but live requires full pack
    assert promoted.get("live_eligible") is False
    assert can_authorize_live(promoted) is False
    assert proof_pack_status(promoted)["complete"] is False


def test_full_proof_pack_grants_live():
    row = default_validation("trend_pullback")
    out = apply_evidence_pack(
        row,
        historical_backtest=_good_metrics(),
        out_of_sample=_good_metrics(trades=22),
        walk_forward={
            "real": True,
            "costs_included": True,
            "folds": [
                {"test_metrics": _good_metrics(trades=12)},
                {"test_metrics": _good_metrics(trades=13)},
            ],
            "summary": _good_metrics(trades=25),
        },
        paper=_good_metrics(trades=30),
    )
    assert out["evidence_historical_ok"] is True
    assert out["evidence_oos_ok"] is True
    assert out["evidence_walk_forward_ok"] is True
    assert out["evidence_paper_ok"] is True
    assert out["beats_baseline"] is True
    assert out["proof_pack_complete"] is True
    assert out["live_eligible"] is True
    assert out["validation_stage"] == "live_eligible"
    assert can_authorize_live(out) is True
    report = evaluate_strategy_validation(out)
    assert report["can_authorize_live"] is True
    assert report["missing"] == []
    assert report["block_code_if_live"] is None


def test_refuse_live_without_proof():
    row = default_validation("liquidity_reversal")
    refused = refuse_live_without_proof(row, strategy_id="liquidity_reversal")
    assert refused["ok"] is False
    assert refused["error"] == "strategy_not_proven_vs_baseline"
    assert "historical_backtest" in refused["required_path"]


def test_registry_rejects_manual_live_without_pack(tmp_path: Path):
    mgr = StrategyManager(data_dir=tmp_path)
    result = mgr.set_validation("trend_pullback", stage="live_eligible")
    assert result["ok"] is False
    assert result["error"] in {
        "cannot_mark_live_without_proof_pack",
        "strategy_not_proven_vs_baseline",
    }


def test_registry_accepts_full_evidence_pack(tmp_path: Path):
    mgr = StrategyManager(data_dir=tmp_path)
    result = mgr.set_validation(
        "trend_pullback",
        evidence_pack={
            "historical_backtest": _good_metrics(),
            "out_of_sample": _good_metrics(trades=21),
            "walk_forward": {
                "real": True,
                "costs_included": True,
                "folds": [
                    {"test_metrics": _good_metrics(trades=11)},
                    {"test_metrics": _good_metrics(trades=12)},
                ],
                "summary": _good_metrics(trades=23),
            },
            "paper": _good_metrics(trades=28),
        },
    )
    assert result["ok"] is True
    val = result["validation"]
    assert val["live_eligible"] is True
    assert val["validation_stage"] == "live_eligible"
    snap = mgr.snapshot()
    assert snap["rule"] == "live_only_if_full_proof_pack_beats_baseline"
    row = next(s for s in snap["strategies"] if s["id"] == "trend_pullback")
    assert row["live_eligible"] is True
    assert row["proof_pack_complete"] is True


def test_live_ede_still_blocks_unproven():
    report = {
        "decision": "LONG",
        "advanced_entry": {
            "ok": True,
            "gates": {
                "pullback": True,
                "candle_closes": True,
                "liquidity_sweep": True,
                "regime": True,
                "entry_quality": True,
            },
            "steps": {"1_market_regime": {"regime": "trending"}},
        },
        "candle_entry": {
            "ok": True,
            "gates": {
                "pullback_zone": True,
                "pressure_fade": True,
                "candle_confirm": True,
            },
        },
    }
    ede = run_entry_decision_engine(
        report,
        decision="LONG",
        paper_mode=False,
        live_mode=True,
        strategy_validation={
            "trend_pullback": {
                **default_validation("trend_pullback"),
                "id": "trend_pullback",
            }
        },
    )
    assert ede["ok"] is False
    assert ede["primary"] == "strategy_not_proven_vs_baseline"


def test_normalize_metrics_from_trades_marks_costs():
    trades = [
        {
            "status": "closed",
            "realized_pnl": 1.0,
            "fees": 0.05,
            "funding": 0.01,
            "trade_outcome": "win",
        },
        {
            "status": "closed",
            "realized_pnl": -0.4,
            "fees": 0.04,
            "funding": 0.0,
            "trade_outcome": "loss",
        },
    ] * 12  # 24 trades
    m = normalize_metrics(trades=trades, source="paper", real=True)
    assert m["ok"] is True
    assert m["trades"] == 24
    assert m["costs_included"] is True
    assert m["fills_invented"] is False
    assert compare_to_baseline(m, require_costs=True)["checks"]["min_sample"] is True
