"""Strategy Validation Engine — mandatory proof before Live.

Upgrade 7 required path for every strategy:

1. Historical Backtest
2. Out-of-sample testing
3. Walk-forward validation
4. Paper Trading
5. Net Profit after fees/funding
6. Profit Factor
7. Expectancy
8. Maximum Drawdown
9. Minimum trade sample
10. Baseline comparison

Live eligibility is refused unless the full proof pack beats baseline.
`strategy_not_proven_vs_baseline` remains the live place block code.
Never invents fills — evidence must be caller-supplied closed trades or
precomputed metrics with provenance flags.
"""

from __future__ import annotations

from typing import Any

from ai_futures_pro.performance.metrics import compute_performance
from ai_futures_pro.strategy.validation import (
    BASELINE_OLD_LOGIC,
    MIN_SAMPLE_TRADES,
    VALIDATION_STAGES,
    can_authorize_live,
    compare_to_baseline,
    default_validation,
    promote_from_metrics,
    proof_pack_status,
)

VALIDATION_ENGINE = "strategy_validation_engine_v1"
REQUIRED_EVIDENCE = (
    "historical_backtest",
    "out_of_sample",
    "walk_forward",
    "paper_trading",
    "baseline_comparison",
)


def _f(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def normalize_metrics(
    *,
    trades: list[dict[str, Any]] | None = None,
    metrics: dict[str, Any] | None = None,
    start_equity: float = 300.0,
    source: str = "caller_supplied",
    costs_included: bool | None = None,
    real: bool = False,
) -> dict[str, Any]:
    """Build KPI dict from closed trades or precomputed metrics — no invented fills."""
    if trades:
        closed = [t for t in trades if str(t.get("status") or "closed") == "closed"]
        if not closed:
            return {
                "ok": False,
                "error": "no_closed_trades",
                "trades": 0,
                "costs_included": False,
                "real": False,
                "source": source,
                "fills_invented": False,
            }
        # Detect fee/funding provenance from trade rows
        has_fees = any(t.get("fees") is not None for t in closed)
        has_funding = any(t.get("funding") is not None for t in closed)
        perf = compute_performance(closed, start_equity=start_equity)
        costs = bool(costs_included) if costs_included is not None else (has_fees and has_funding)
        return {
            "ok": True,
            "net_profit": perf.get("net_pnl"),
            "profit_factor": (perf.get("profit_factor") or {}).get("value"),
            "expectancy": (perf.get("expectancy") or {}).get("value"),
            "maximum_drawdown_pct": (perf.get("maximum_drawdown") or {}).get(
                "maximum_drawdown_pct"
            ),
            "win_rate_pct": (perf.get("win_rate") or {}).get("value_pct"),
            "trades": int(perf.get("trade_count") or 0),
            "costs_included": costs,
            "fees_present": has_fees,
            "funding_present": has_funding,
            "real": bool(real),
            "source": source,
            "status": "real" if real else "caller_supplied",
            "profitability_promised": False,
            "fills_invented": False,
        }

    m = dict(metrics or {})
    if not m:
        return {
            "ok": False,
            "error": "metrics_or_trades_required",
            "trades": 0,
            "costs_included": False,
            "real": False,
            "source": source,
            "fills_invented": False,
        }
    trades_n = int(
        _f(m.get("trades") if m.get("trades") is not None else m.get("trade_count"), 0)
        or 0
    )
    return {
        "ok": True,
        "net_profit": _f(m.get("net_profit") if m.get("net_profit") is not None else m.get("net_pnl")),
        "profit_factor": _f(m.get("profit_factor")),
        "expectancy": _f(m.get("expectancy")),
        "maximum_drawdown_pct": _f(
            m.get("maximum_drawdown_pct")
            if m.get("maximum_drawdown_pct") is not None
            else m.get("max_drawdown_pct")
        ),
        "win_rate_pct": _f(m.get("win_rate_pct") if m.get("win_rate_pct") is not None else m.get("win_rate")),
        "trades": trades_n,
        "costs_included": bool(
            costs_included if costs_included is not None else m.get("costs_included")
        ),
        "real": bool(real if real else m.get("real") or m.get("status") in {"real", "real_backtest", "real_paper"}),
        "source": str(m.get("source") or source),
        "status": str(m.get("status") or ("real" if real else "caller_supplied")),
        "profitability_promised": False,
        "fills_invented": False,
        "note": m.get("note"),
    }


def _evidence_ok(metrics: dict[str, Any] | None, *, require_real: bool = True) -> dict[str, Any]:
    m = metrics or {}
    trades = int(_f(m.get("trades"), 0) or 0)
    real = bool(m.get("real") or m.get("status") in {"real", "real_backtest", "real_paper"})
    costs = bool(m.get("costs_included"))
    checks = {
        "present": bool(m) and m.get("ok") is not False,
        "min_sample": trades >= MIN_SAMPLE_TRADES,
        "has_net_profit": m.get("net_profit") is not None,
        "has_profit_factor": m.get("profit_factor") is not None,
        "has_expectancy": m.get("expectancy") is not None,
        "has_max_drawdown": m.get("maximum_drawdown_pct") is not None,
        "costs_included": costs,
        "real_provenance": real if require_real else True,
        "not_invented": m.get("fills_invented") is not True,
    }
    ok = all(checks.values()) and checks["present"]
    missing = [k for k, v in checks.items() if not v]
    return {"ok": ok, "checks": checks, "missing": missing, "trades": trades}


def evaluate_walk_forward(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Validate walk-forward evidence summary (caller-supplied folds only)."""
    wf = dict(payload or {})
    folds = list(wf.get("folds") or [])
    summary = dict(wf.get("summary") or wf.get("metrics") or {})
    if summary and not summary.get("trades"):
        # Allow summary-only metrics
        pass
    metrics = normalize_metrics(
        metrics=summary if summary else None,
        source=str(wf.get("source") or "walk_forward"),
        costs_included=wf.get("costs_included"),
        real=bool(wf.get("real")),
    )
    if folds and not summary:
        # Aggregate fold test metrics if provided
        nets = []
        trades = 0
        for fold in folds:
            tm = fold.get("test_metrics") or fold.get("metrics") or {}
            if tm.get("net_profit") is not None:
                nets.append(_f(tm.get("net_profit"), 0.0) or 0.0)
            trades += int(_f(tm.get("trades"), 0) or 0)
        if nets:
            metrics = normalize_metrics(
                metrics={
                    "net_profit": sum(nets),
                    "profit_factor": (_f((folds[-1].get("test_metrics") or {}).get("profit_factor"))),
                    "expectancy": (_f((folds[-1].get("test_metrics") or {}).get("expectancy"))),
                    "maximum_drawdown_pct": max(
                        (
                            _f((f.get("test_metrics") or {}).get("maximum_drawdown_pct"), 0.0) or 0.0
                            for f in folds
                        ),
                        default=0.0,
                    ),
                    "trades": trades,
                    "costs_included": bool(wf.get("costs_included")),
                    "status": "real" if wf.get("real") else "caller_supplied",
                },
                source="walk_forward_folds",
                costs_included=bool(wf.get("costs_included")),
                real=bool(wf.get("real")),
            )
    ev = _evidence_ok(metrics, require_real=True)
    fold_ok = len(folds) >= 2 or bool(summary)
    return {
        "ok": bool(ev["ok"] and fold_ok),
        "metrics": metrics,
        "folds": len(folds),
        "fold_ok": fold_ok,
        "evidence": ev,
        "rule": "walk_forward_required_before_live",
    }


def evaluate_strategy_validation(row: dict[str, Any] | None) -> dict[str, Any]:
    """Checklist view for dashboard + live gate."""
    r = dict(row or default_validation(str((row or {}).get("id") or "unknown")))
    pack = proof_pack_status(r)
    baseline = compare_to_baseline(
        r.get("paper_performance") or r.get("baseline_candidate_metrics") or {},
        BASELINE_OLD_LOGIC,
    )
    checklist = [
        {
            "id": "historical_backtest",
            "label": "Historical Backtest",
            "ok": pack["historical_backtest"],
            "required": True,
        },
        {
            "id": "out_of_sample",
            "label": "Out-of-sample testing",
            "ok": pack["out_of_sample"],
            "required": True,
        },
        {
            "id": "walk_forward",
            "label": "Walk-forward validation",
            "ok": pack["walk_forward"],
            "required": True,
        },
        {
            "id": "paper_trading",
            "label": "Paper Trading",
            "ok": pack["paper_trading"],
            "required": True,
        },
        {
            "id": "net_profit_after_costs",
            "label": "Net Profit after fees/funding",
            "ok": pack["costs_included"],
            "required": True,
        },
        {
            "id": "profit_factor",
            "label": "Profit Factor",
            "ok": (r.get("paper_performance") or {}).get("profit_factor") is not None
            or (r.get("backtest_performance") or {}).get("profit_factor") is not None,
            "required": True,
        },
        {
            "id": "expectancy",
            "label": "Expectancy",
            "ok": (r.get("paper_performance") or {}).get("expectancy") is not None
            or (r.get("backtest_performance") or {}).get("expectancy") is not None,
            "required": True,
        },
        {
            "id": "maximum_drawdown",
            "label": "Maximum Drawdown",
            "ok": (r.get("paper_performance") or {}).get("maximum_drawdown_pct") is not None
            or (r.get("backtest_performance") or {}).get("maximum_drawdown_pct") is not None,
            "required": True,
        },
        {
            "id": "minimum_trade_sample",
            "label": f"Minimum trade sample (≥{MIN_SAMPLE_TRADES})",
            "ok": pack["min_samples"],
            "required": True,
        },
        {
            "id": "baseline_comparison",
            "label": "Baseline comparison",
            "ok": pack["beats_baseline"],
            "required": True,
        },
    ]
    missing = [c["id"] for c in checklist if c["required"] and not c["ok"]]
    live_ok = can_authorize_live(r)
    return {
        "ok": True,
        "engine": VALIDATION_ENGINE,
        "strategy_id": r.get("id"),
        "family": r.get("family"),
        "validation_stage": r.get("validation_stage"),
        "live_eligible": bool(r.get("live_eligible")) and live_ok,
        "beats_baseline": bool(r.get("beats_baseline")),
        "proof_pack_complete": bool(pack.get("complete")),
        "checklist": checklist,
        "missing": missing,
        "baseline_comparison": baseline,
        "can_authorize_live": live_ok,
        "block_code_if_live": None if live_ok else "strategy_not_proven_vs_baseline",
        "required_evidence": list(REQUIRED_EVIDENCE),
        "stages": list(VALIDATION_STAGES),
        "min_sample_trades": MIN_SAMPLE_TRADES,
        "rule": "live_only_if_full_proof_pack_beats_baseline",
        "auto_mutation_allowed": False,
        "fills_invented": False,
        "profitability_promised": False,
        "note": (
            "Live Trading requires Historical Backtest + OOS + Walk-forward + Paper "
            "with Net Profit after fees/funding, PF, Expectancy, Max DD, min sample, "
            "and baseline win. No strategy is live-eligible without proof."
        ),
    }


def apply_evidence_pack(
    row: dict[str, Any],
    *,
    historical_backtest: dict[str, Any] | None = None,
    historical_trades: list[dict[str, Any]] | None = None,
    out_of_sample: dict[str, Any] | None = None,
    oos_trades: list[dict[str, Any]] | None = None,
    walk_forward: dict[str, Any] | None = None,
    paper: dict[str, Any] | None = None,
    paper_trades: list[dict[str, Any]] | None = None,
    baseline: dict[str, Any] | None = None,
    start_equity: float = 300.0,
) -> dict[str, Any]:
    """Merge caller-supplied evidence and promote stages safely (no invented fills)."""
    out = dict(row or {})
    out.setdefault("id", out.get("strategy_id"))

    bt_metrics = None
    if historical_backtest or historical_trades:
        bt_metrics = normalize_metrics(
            trades=historical_trades,
            metrics=historical_backtest,
            start_equity=start_equity,
            source="historical_backtest",
            costs_included=(historical_backtest or {}).get("costs_included")
            if historical_backtest
            else None,
            real=bool((historical_backtest or {}).get("real", True) if historical_backtest else True),
        )
        if bt_metrics.get("ok"):
            out["historical_backtest"] = bt_metrics
            out["evidence_historical_ok"] = _evidence_ok(bt_metrics)["ok"]

    if out_of_sample or oos_trades:
        oos_metrics = normalize_metrics(
            trades=oos_trades,
            metrics=out_of_sample,
            start_equity=start_equity,
            source="out_of_sample",
            costs_included=(out_of_sample or {}).get("costs_included")
            if out_of_sample
            else None,
            real=bool((out_of_sample or {}).get("real", True) if out_of_sample else True),
        )
        if oos_metrics.get("ok"):
            out["out_of_sample"] = oos_metrics
            out["evidence_oos_ok"] = _evidence_ok(oos_metrics)["ok"]

    if walk_forward:
        wf = evaluate_walk_forward(walk_forward)
        out["walk_forward"] = {
            "ok": wf.get("ok"),
            "folds": wf.get("folds"),
            "metrics": wf.get("metrics"),
            "evidence": wf.get("evidence"),
            "real": bool(walk_forward.get("real")),
            "costs_included": bool(
                (wf.get("metrics") or {}).get("costs_included")
                or walk_forward.get("costs_included")
            ),
        }
        out["evidence_walk_forward_ok"] = bool(wf.get("ok"))

    paper_metrics = None
    if paper or paper_trades:
        paper_metrics = normalize_metrics(
            trades=paper_trades,
            metrics=paper,
            start_equity=start_equity,
            source="paper_trading",
            costs_included=True if paper_trades else (paper or {}).get("costs_included"),
            real=bool((paper or {}).get("real", True) if paper else True),
        )

    out = promote_from_metrics(
        out,
        backtest_metrics=bt_metrics,
        paper_metrics=paper_metrics,
        baseline=baseline or BASELINE_OLD_LOGIC,
        oos_metrics=out.get("out_of_sample") if out.get("evidence_oos_ok") else None,
        walk_forward=out.get("walk_forward") if out.get("evidence_walk_forward_ok") else None,
    )
    out["validation_report"] = evaluate_strategy_validation(out)
    out["engine"] = VALIDATION_ENGINE
    return out


def refuse_live_without_proof(
    row: dict[str, Any] | None = None,
    *,
    strategy_id: str | None = None,
) -> dict[str, Any]:
    """Explicit refusal payload for Live attempts without proof."""
    report = evaluate_strategy_validation(row)
    return {
        "ok": False,
        "applied": False,
        "error": "strategy_not_proven_vs_baseline",
        "strategy_id": strategy_id or report.get("strategy_id"),
        "missing": report.get("missing"),
        "validation": report,
        "rule": "no_strategy_live_eligible_without_proof",
        "required_path": [
            "historical_backtest",
            "out_of_sample",
            "walk_forward",
            "paper_trading",
            "baseline_comparison",
        ],
        "note": (
            "Live Trading blocked. Submit Historical Backtest, OOS, Walk-forward, "
            "and Paper evidence with fee/funding-aware Net Profit, PF, Expectancy, "
            "Max DD, and min sample that beats baseline."
        ),
        "fills_invented": False,
        "profitability_promised": False,
    }
