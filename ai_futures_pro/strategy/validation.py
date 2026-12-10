"""Strategy validation & promotion gates.

Path (mandatory before Live):
  Historical Backtest → Out-of-sample → Walk-forward → Paper Trading
  → prove better than baseline (Net Profit after fees/funding, PF, Expectancy,
    Max DD, min sample) → Live.

Illustrative seeds are never live_eligible.
"""

from __future__ import annotations

from typing import Any


VALIDATION_STAGES = (
    "pending_backtest",
    "backtested",
    "paper_proven",
    "live_eligible",
)

MIN_SAMPLE_TRADES = 20

# Which catalog ids map to which Entry Decision family
STRATEGY_FAMILIES: dict[str, str] = {
    "trend_pullback": "trend_pullback",
    "liquidity_reversal": "liquidity_reversal",
    "range_trading": "range_trading",
    "pullback_continuation": "trend_pullback",
    "liquidity_sweep": "liquidity_reversal",
    "trend_following": "legacy_trend",
    "momentum": "legacy_trend",
    "breakout": "legacy_trend",
    "counter_trend": "liquidity_reversal",
    "reversal_validated": "liquidity_reversal",
    "mean_reversion": "range_trading",
    "range_fade": "range_trading",
    "volatility_breakout_validated": "high_volatility",
}

# Old-logic baseline for "prove better" — from loss-era pilot stats.
# Marked illustrative / sample-limited; never a profitability promise.
BASELINE_OLD_LOGIC: dict[str, Any] = {
    "id": "old_logic_baseline_v1",
    "label": "Pre–Entry-Decision-Engine baseline",
    "net_profit": -1.08,
    "profit_factor": 0.55,
    "expectancy": -0.27,
    "maximum_drawdown_pct": 1.5,
    "win_rate_pct": 40.0,
    "sample_trades": 4,
    "sample_limited": True,
    "status": "historical_pilot_losses",
    "note": (
        "Baseline from prior trend-chase / counter-trend pilot losses — "
        "sample-limited; not a profitability promise. New strategy must beat "
        "Net Profit, Profit Factor and Expectancy without worse Max DD."
    ),
    "profitability_promised": False,
}


def _f(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def default_validation(strategy_id: str) -> dict[str, Any]:
    family = STRATEGY_FAMILIES.get(strategy_id, "unknown")
    # Trend Pullback + Liquidity Reversal may paper immediately; range needs backtest first
    if family == "trend_pullback":
        stage = "pending_backtest"
        paper_ok = True
        live_ok = False
        requires_sep = False
    elif family == "liquidity_reversal":
        stage = "pending_backtest"
        paper_ok = True  # sweep-based family can paper
        live_ok = False
        requires_sep = False
    elif family == "range_trading":
        stage = "pending_backtest"
        paper_ok = False  # ranging needs backtest before paper trades
        live_ok = False
        requires_sep = True
    elif family == "legacy_trend":
        stage = "pending_backtest"
        paper_ok = False
        live_ok = False
        requires_sep = False
    else:
        stage = "pending_backtest"
        paper_ok = False
        live_ok = False
        requires_sep = True
    return {
        "id": strategy_id,
        "validation_stage": stage,
        "family": family,
        "paper_authorized": paper_ok,
        "live_eligible": live_ok,
        "beats_baseline": False,
        "requires_separate_validation": requires_sep,
        "legacy_trend_entry_closed": family == "legacy_trend",
        "sweep_required": family == "liquidity_reversal",
        "paper_performance": {
            "net_profit": None,
            "profit_factor": None,
            "expectancy": None,
            "maximum_drawdown_pct": None,
            "trades": 0,
            "costs_included": False,
            "status": "awaiting_paper_sample",
        },
        "backtest_performance": {
            "net_profit": None,
            "profit_factor": None,
            "expectancy": None,
            "maximum_drawdown_pct": None,
            "trades": 0,
            "costs_included": False,
            "status": "pending_real_backtest",
        },
        "historical_backtest": None,
        "out_of_sample": None,
        "walk_forward": None,
        "evidence_historical_ok": False,
        "evidence_oos_ok": False,
        "evidence_walk_forward_ok": False,
        "evidence_paper_ok": False,
        "proof_pack_complete": False,
        "backtest_status": "pending_real_backtest",
        "live_validated": False,
        "profitability_promised": False,
        "note": (
            "Upgrade 7: Live requires Historical Backtest + OOS + Walk-forward + Paper "
            "with fee/funding-aware Net Profit, PF, Expectancy, Max DD, min sample, "
            "and baseline win. Illustrative seeds never grant live_eligible."
        ),
    }


def compare_to_baseline(
    metrics: dict[str, Any] | None,
    baseline: dict[str, Any] | None = None,
    *,
    require_costs: bool = False,
) -> dict[str, Any]:
    """Return whether metrics beat old-logic baseline on priority KPIs."""
    m = metrics or {}
    b = baseline or BASELINE_OLD_LOGIC
    net = _f(m.get("net_profit") if m.get("net_profit") is not None else m.get("net_pnl"))
    pf = _f(m.get("profit_factor"))
    exp = _f(m.get("expectancy"))
    dd = _f(
        m.get("maximum_drawdown_pct")
        if m.get("maximum_drawdown_pct") is not None
        else m.get("max_drawdown_pct")
    )
    trades = int(
        _f(m.get("trades") if m.get("trades") is not None else m.get("trade_count"), 0)
        or 0
    )
    costs = bool(m.get("costs_included"))

    b_net = _f(b.get("net_profit"), 0.0) or 0.0
    b_pf = _f(b.get("profit_factor"), 0.0) or 0.0
    b_exp = _f(b.get("expectancy"), 0.0) or 0.0
    b_dd = _f(b.get("maximum_drawdown_pct"), 100.0) or 100.0

    checks = {
        "net_profit_better": net is not None and net > b_net,
        "profit_factor_better": pf is not None and pf > b_pf,
        "expectancy_better": exp is not None and exp > b_exp,
        "drawdown_not_worse": dd is None or dd <= b_dd * 1.25,
        "min_sample": trades >= MIN_SAMPLE_TRADES,
        "costs_included": (not require_costs) or costs,
    }
    # Must beat Net Profit + (PF or Expectancy) + sample + DD guard (+ costs when required)
    beats = bool(
        checks["net_profit_better"]
        and (checks["profit_factor_better"] or checks["expectancy_better"])
        and checks["drawdown_not_worse"]
        and checks["min_sample"]
        and checks["costs_included"]
    )
    return {
        "ok": True,
        "beats_baseline": beats,
        "checks": checks,
        "metrics": {
            "net_profit": net,
            "profit_factor": pf,
            "expectancy": exp,
            "maximum_drawdown_pct": dd,
            "trades": trades,
            "costs_included": costs,
        },
        "baseline_id": b.get("id"),
        "min_sample_trades": MIN_SAMPLE_TRADES,
        "rule": "live_only_if_proven_better_than_old",
        "profitability_promised": False,
    }


def _metrics_sample_ok(metrics: dict[str, Any] | None) -> bool:
    m = metrics or {}
    trades = int(
        _f(m.get("trades") if m.get("trades") is not None else m.get("trade_count"), 0)
        or 0
    )
    return trades >= MIN_SAMPLE_TRADES


def _metrics_real(metrics: dict[str, Any] | None) -> bool:
    m = metrics or {}
    if m.get("fills_invented") is True:
        return False
    if m.get("real") is True:
        return True
    return str(m.get("status") or "") in {
        "real",
        "real_backtest",
        "real_paper",
        "backtested",
    }


def proof_pack_status(row: dict[str, Any] | None) -> dict[str, bool]:
    """Booleans for the Upgrade 7 mandatory evidence pack."""
    r = row or {}
    hist = r.get("historical_backtest") or r.get("backtest_performance") or {}
    oos = r.get("out_of_sample") or {}
    wf = r.get("walk_forward") or {}
    paper = r.get("paper_performance") or {}

    historical_ok = bool(r.get("evidence_historical_ok")) or (
        _metrics_sample_ok(hist)
        and _metrics_real(hist)
        and str(hist.get("status") or "") not in {"pending_real_backtest", "illustrative", "seed"}
        and hist.get("net_profit") is not None
    )
    oos_ok = bool(r.get("evidence_oos_ok")) or (
        _metrics_sample_ok(oos) and _metrics_real(oos) and oos.get("net_profit") is not None
    )
    wf_ok = bool(r.get("evidence_walk_forward_ok")) or (
        bool(wf.get("ok"))
        and (
            _metrics_sample_ok(wf.get("metrics") if isinstance(wf.get("metrics"), dict) else wf)
            or int(_f(wf.get("folds"), 0) or 0) >= 2
        )
        and bool(wf.get("real") or _metrics_real(wf.get("metrics") if isinstance(wf.get("metrics"), dict) else wf))
    )
    paper_ok = bool(r.get("evidence_paper_ok")) or (
        _metrics_sample_ok(paper)
        and paper.get("net_profit") is not None
        and bool(paper.get("costs_included") or paper.get("fees_present"))
    )
    costs_ok = bool(
        paper.get("costs_included")
        or hist.get("costs_included")
        or (isinstance(oos, dict) and oos.get("costs_included"))
    )
    beats = bool(r.get("beats_baseline"))
    min_samples = historical_ok and oos_ok and paper_ok
    complete = bool(
        historical_ok and oos_ok and wf_ok and paper_ok and costs_ok and beats and min_samples
    )
    return {
        "historical_backtest": historical_ok,
        "out_of_sample": oos_ok,
        "walk_forward": wf_ok,
        "paper_trading": paper_ok,
        "costs_included": costs_ok,
        "beats_baseline": beats,
        "min_samples": min_samples,
        "complete": complete,
    }


def can_authorize_paper(row: dict[str, Any] | None) -> bool:
    """Paper path: trend_pullback + liquidity_reversal OK; range needs backtested+."""
    r = row or {}
    family = str(
        r.get("family") or STRATEGY_FAMILIES.get(str(r.get("id") or ""), "")
    )
    if family == "legacy_trend" or r.get("legacy_trend_entry_closed"):
        return False
    stage = str(r.get("validation_stage") or r.get("stage") or "pending_backtest")
    if family in {"trend_pullback", "liquidity_reversal", "pullback"}:
        return True
    if family in {"range_trading", "ranging", "high_volatility", "reversal"}:
        return stage in {"backtested", "paper_proven", "live_eligible"}
    return bool(r.get("paper_authorized"))


def can_authorize_live(row: dict[str, Any] | None) -> bool:
    """Live only with full proof pack + beats_baseline + live_eligible stage."""
    r = row or {}
    stage = str(r.get("validation_stage") or "")
    if stage != "live_eligible":
        return False
    if not bool(r.get("live_eligible")):
        return False
    if not bool(r.get("beats_baseline")):
        return False
    pack = proof_pack_status(r)
    return bool(pack.get("complete"))


def promote_from_metrics(
    row: dict[str, Any],
    *,
    backtest_metrics: dict[str, Any] | None = None,
    paper_metrics: dict[str, Any] | None = None,
    baseline: dict[str, Any] | None = None,
    oos_metrics: dict[str, Any] | None = None,
    walk_forward: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Advance validation_stage from evidence (never invents fills).

    Hard rule: paper alone cannot grant live_eligible — Historical + OOS +
    Walk-forward + Paper + baseline win are all required.
    """
    out = dict(row)
    family = str(out.get("family") or STRATEGY_FAMILIES.get(str(out.get("id") or ""), "unknown"))
    out["family"] = family
    stage = str(out.get("validation_stage") or "pending_backtest")

    if backtest_metrics:
        bt = dict(backtest_metrics)
        bt["status"] = bt.get("status") or "real_backtest"
        bt["profitability_promised"] = False
        bt["fills_invented"] = False
        out["backtest_performance"] = {**(out.get("backtest_performance") or {}), **bt}
        out["historical_backtest"] = {**(out.get("historical_backtest") or {}), **bt}
        out["backtest_status"] = "backtested"
        out["evidence_historical_ok"] = _metrics_sample_ok(bt) and _metrics_real(bt)
        if stage == "pending_backtest" and out["evidence_historical_ok"]:
            stage = "backtested"
            if family in {"range_trading", "reversal", "ranging"}:
                out["paper_authorized"] = True

    if oos_metrics:
        oos = dict(oos_metrics)
        oos["profitability_promised"] = False
        oos["fills_invented"] = False
        out["out_of_sample"] = oos
        out["evidence_oos_ok"] = _metrics_sample_ok(oos) and _metrics_real(oos)

    if walk_forward:
        wf = dict(walk_forward)
        out["walk_forward"] = wf
        out["evidence_walk_forward_ok"] = bool(wf.get("ok")) and (
            bool(wf.get("real"))
            or _metrics_real(wf.get("metrics") if isinstance(wf.get("metrics"), dict) else wf)
        )

    if paper_metrics:
        pm = dict(paper_metrics)
        pm["profitability_promised"] = False
        pm["fills_invented"] = False
        out["paper_performance"] = pm
        out["evidence_paper_ok"] = _metrics_sample_ok(pm) and (
            bool(pm.get("costs_included")) or bool(pm.get("fees_present"))
        )
        cmp = compare_to_baseline(pm, baseline, require_costs=True)
        out["beats_baseline"] = bool(cmp.get("beats_baseline"))
        out["baseline_comparison"] = cmp
        if stage in {"pending_backtest", "backtested"} and _metrics_sample_ok(pm):
            stage = "paper_proven"

    pack = proof_pack_status(out)
    out["proof_pack_complete"] = bool(pack.get("complete"))

    # Live eligibility — ONLY with full proof pack (never paper-alone jump)
    if pack.get("complete") and out.get("beats_baseline"):
        stage = "live_eligible"
        out["live_eligible"] = True
        out["live_validated"] = True
    else:
        out["live_eligible"] = False
        out["live_validated"] = False
        if stage == "live_eligible":
            # Demote if evidence incomplete
            stage = "paper_proven" if pack.get("paper_trading") else (
                "backtested" if pack.get("historical_backtest") else "pending_backtest"
            )

    out["validation_stage"] = stage
    out["profitability_promised"] = False
    return out
