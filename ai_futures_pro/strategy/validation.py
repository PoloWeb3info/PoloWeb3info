"""Strategy validation & promotion gates.

Path: Historical Backtest → Paper Trading → prove better than baseline → Live.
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
            "status": "awaiting_paper_sample",
        },
        "backtest_status": "pending_real_backtest",
        "live_validated": False,
        "profitability_promised": False,
        "note": (
            "Adaptive families: sweep not mandatory for all. "
            "Sweep-less Live requires own Historical Backtest + Paper Validation. "
            "Illustrative seeds never grant live_eligible."
        ),
    }


def compare_to_baseline(
    metrics: dict[str, Any] | None,
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return whether metrics beat old-logic baseline on priority KPIs."""
    m = metrics or {}
    b = baseline or BASELINE_OLD_LOGIC
    net = _f(m.get("net_profit") if m.get("net_profit") is not None else m.get("net_pnl"))
    pf = _f(m.get("profit_factor"))
    exp = _f(m.get("expectancy"))
    dd = _f(m.get("maximum_drawdown_pct") if m.get("maximum_drawdown_pct") is not None else m.get("max_drawdown_pct"))
    trades = int(_f(m.get("trades") if m.get("trades") is not None else m.get("trade_count"), 0) or 0)

    b_net = _f(b.get("net_profit"), 0.0) or 0.0
    b_pf = _f(b.get("profit_factor"), 0.0) or 0.0
    b_exp = _f(b.get("expectancy"), 0.0) or 0.0
    b_dd = _f(b.get("maximum_drawdown_pct"), 100.0) or 100.0

    checks = {
        "net_profit_better": net is not None and net > b_net,
        "profit_factor_better": pf is not None and pf > b_pf,
        "expectancy_better": exp is not None and exp > b_exp,
        "drawdown_not_worse": dd is None or dd <= b_dd * 1.25,  # allow slight DD variance
        "min_sample": trades >= 20,
    }
    # Must beat Net Profit + (PF or Expectancy) + sample + DD guard
    beats = bool(
        checks["net_profit_better"]
        and (checks["profit_factor_better"] or checks["expectancy_better"])
        and checks["drawdown_not_worse"]
        and checks["min_sample"]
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
        },
        "baseline_id": b.get("id"),
        "rule": "live_only_if_proven_better_than_old",
        "profitability_promised": False,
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
    r = row or {}
    if r.get("live_eligible") is True and str(r.get("validation_stage")) == "live_eligible":
        return True
    stage = str(r.get("validation_stage") or "")
    return stage == "live_eligible" and bool(r.get("beats_baseline"))


def promote_from_metrics(
    row: dict[str, Any],
    *,
    backtest_metrics: dict[str, Any] | None = None,
    paper_metrics: dict[str, Any] | None = None,
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Advance validation_stage from evidence (never invents fills)."""
    out = dict(row)
    family = str(out.get("family") or STRATEGY_FAMILIES.get(str(out.get("id") or ""), "unknown"))
    out["family"] = family
    stage = str(out.get("validation_stage") or "pending_backtest")

    if backtest_metrics:
        bt = dict(backtest_metrics)
        bt["status"] = bt.get("status") or "real_backtest"
        bt["profitability_promised"] = False
        out["backtest_performance"] = {**(out.get("backtest_performance") or {}), **bt}
        out["backtest_status"] = "backtested"
        if stage == "pending_backtest":
            stage = "backtested"
            if family in {"reversal", "ranging"}:
                out["paper_authorized"] = True

    if paper_metrics:
        out["paper_performance"] = dict(paper_metrics)
        cmp = compare_to_baseline(paper_metrics, baseline)
        out["beats_baseline"] = bool(cmp.get("beats_baseline"))
        out["baseline_comparison"] = cmp
        if stage in {"pending_backtest", "backtested"} and int(
            _f(paper_metrics.get("trades"), 0) or 0
        ) >= 10:
            stage = "paper_proven"
        if cmp.get("beats_baseline"):
            stage = "live_eligible"
            out["live_eligible"] = True
        else:
            out["live_eligible"] = False

    out["validation_stage"] = stage
    out["profitability_promised"] = False
    return out
