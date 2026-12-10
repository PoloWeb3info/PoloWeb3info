"""Step 7.6 — Performance metrics from closed trade history.

Illustrative paper metrics — not a profitability promise.
Sharpe/Sortino use per-trade returns vs starting equity when provided;
otherwise vs mean of trade PnLs (sample-limited).
"""

from __future__ import annotations

import math
from typing import Any


PERFORMANCE_METRIC_FIELDS = (
    "win_rate",
    "profit_factor",
    "average_win",
    "average_loss",
    "expectancy",
    "maximum_drawdown",
    "sharpe_ratio",
    "sortino_ratio",
    "consecutive_wins_losses",
    "strategy_wise_performance",
)

PAPER_TAKER_FEE_RATE = 0.0004  # 4 bps modelled paper fee per side


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def modelled_fees(notional: float, *, sides: int = 2) -> float:
    """Paper modelled fees — labelled modelled, not invented fills."""
    return round(abs(_f(notional)) * PAPER_TAKER_FEE_RATE * max(1, int(sides)), 6)


def modelled_slippage_bps(entry: float, exit_px: float, side: str) -> float:
    """Adverse slippage in bps vs entry→exit mid assumption (paper mark)."""
    e = _f(entry)
    x = _f(exit_px)
    if e <= 0:
        return 0.0
    # For LONG, exit below mid is adverse; we use absolute move as paper proxy
    raw = abs(x - e) / e * 10000.0
    return round(raw, 4)


def _outcome(net_pnl: float) -> str:
    if net_pnl > 1e-9:
        return "win"
    if net_pnl < -1e-9:
        return "loss"
    return "breakeven"


def consecutive_streaks(outcomes: list[str]) -> dict[str, Any]:
    max_wins = 0
    max_losses = 0
    cur_w = 0
    cur_l = 0
    for o in outcomes:
        if o == "win":
            cur_w += 1
            cur_l = 0
            max_wins = max(max_wins, cur_w)
        elif o == "loss":
            cur_l += 1
            cur_w = 0
            max_losses = max(max_losses, cur_l)
        else:
            cur_w = 0
            cur_l = 0
    # Current streak from end
    current = {"type": "none", "count": 0}
    if outcomes:
        last = outcomes[-1]
        if last in {"win", "loss"}:
            n = 0
            for o in reversed(outcomes):
                if o != last:
                    break
                n += 1
            current = {"type": last, "count": n}
    return {
        "max_consecutive_wins": max_wins,
        "max_consecutive_losses": max_losses,
        "current_streak": current,
    }


def _max_drawdown(pnls: list[float], start_equity: float) -> dict[str, Any]:
    equity = float(start_equity)
    peak = equity
    max_dd = 0.0
    max_dd_pct = 0.0
    for p in pnls:
        equity += p
        if equity > peak:
            peak = equity
        dd = peak - equity
        if dd > max_dd:
            max_dd = dd
        if peak > 0:
            pct = dd / peak * 100.0
            if pct > max_dd_pct:
                max_dd_pct = pct
    return {
        "maximum_drawdown_usdt": round(max_dd, 6),
        "maximum_drawdown_pct": round(max_dd_pct, 4),
    }


def _sharpe_sortino(returns: list[float]) -> tuple[float | None, float | None]:
    if len(returns) < 2:
        return None, None
    mean = sum(returns) / len(returns)
    var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    std = math.sqrt(var) if var > 0 else 0.0
    sharpe = (mean / std) if std > 1e-12 else None
    downside = [min(0.0, r - 0.0) for r in returns]
    dvar = sum(d * d for d in downside) / (len(returns) - 1)
    dstd = math.sqrt(dvar) if dvar > 0 else 0.0
    sortino = (mean / dstd) if dstd > 1e-12 else None
    return (
        round(sharpe, 4) if sharpe is not None else None,
        round(sortino, 4) if sortino is not None else None,
    )


def strategy_breakdown(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = {}
    for t in trades:
        if t.get("status") != "closed":
            continue
        name = str(t.get("strategy_name") or "Unknown")
        buckets.setdefault(name, []).append(t)
    rows = []
    for name, rows_t in sorted(buckets.items()):
        pnls = [_f(t.get("realized_pnl")) for t in rows_t]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p < 0]
        gross_win = sum(wins)
        gross_loss = abs(sum(losses))
        n = len(pnls)
        wr = (len(wins) / n * 100.0) if n else 0.0
        pf = (gross_win / gross_loss) if gross_loss > 1e-12 else (None if not wins else None)
        if gross_loss > 1e-12:
            pf = round(gross_win / gross_loss, 4)
        elif wins:
            pf = None  # undefined / infinite — expose null with note
        avg = (sum(pnls) / n) if n else 0.0
        rows.append(
            {
                "strategy_name": name,
                "trades": n,
                "wins": len(wins),
                "losses": len(losses),
                "win_rate_pct": round(wr, 2),
                "net_pnl": round(sum(pnls), 6),
                "profit_factor": pf,
                "profit_factor_undefined": pf is None and bool(wins) and gross_loss <= 1e-12,
                "average_pnl": round(avg, 6),
                "recommendation": (
                    "review_keep"
                    if n >= 5 and wr >= 45 and (pf or 0) >= 1.0
                    else (
                        "consider_disable"
                        if n >= 5 and (wr < 40 or (pf is not None and pf < 0.9))
                        else "insufficient_sample"
                    )
                ),
                # Soft signal only — never auto-applied from losses / outcome learning
                "auto_apply": False,
                "auto_mutation_allowed": False,
                "requires_backtest_and_paper": True,
                "proposal_only": True,
            }
        )
    return rows


def compute_performance(
    trades: list[dict[str, Any]],
    *,
    start_equity: float = 300.0,
) -> dict[str, Any]:
    closed = [t for t in trades if t.get("status") == "closed"]
    pnls = [_f(t.get("realized_pnl")) for t in closed]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    n = len(pnls)
    win_rate = (len(wins) / n * 100.0) if n else 0.0
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    if gross_loss > 1e-12:
        profit_factor: float | None = round(gross_win / gross_loss, 4)
        pf_undefined = False
    elif wins:
        profit_factor = None
        pf_undefined = True
    else:
        profit_factor = 0.0
        pf_undefined = False
    avg_win = (sum(wins) / len(wins)) if wins else 0.0
    avg_loss = (sum(losses) / len(losses)) if losses else 0.0  # negative
    # Expectancy = win_rate * avg_win + loss_rate * avg_loss
    if n:
        expectancy = (len(wins) / n) * avg_win + (len(losses) / n) * avg_loss
    else:
        expectancy = 0.0
    dd = _max_drawdown(pnls, start_equity)
    # Per-trade return vs start equity for Sharpe/Sortino (sample-limited)
    returns = [p / start_equity for p in pnls] if start_equity > 0 else list(pnls)
    sharpe, sortino = _sharpe_sortino(returns)
    outcomes = [str(t.get("trade_outcome") or _outcome(_f(t.get("realized_pnl")))) for t in closed]
    streaks = consecutive_streaks(outcomes)
    strat = strategy_breakdown(closed)

    return {
        "ok": True,
        "step": "7.6",
        "fields": list(PERFORMANCE_METRIC_FIELDS),
        "trade_count": n,
        "open_count": sum(1 for t in trades if t.get("status") == "open"),
        "win_rate": {
            "label": "Win Rate",
            "value_pct": round(win_rate, 2),
            "wins": len(wins),
            "losses": len(losses),
            "breakeven": n - len(wins) - len(losses),
        },
        "profit_factor": {
            "label": "Profit Factor",
            "value": profit_factor,
            "undefined": pf_undefined,
            "gross_profit": round(gross_win, 6),
            "gross_loss": round(gross_loss, 6),
        },
        "average_win": {"label": "Average Win", "value": round(avg_win, 6)},
        "average_loss": {"label": "Average Loss", "value": round(avg_loss, 6)},
        "expectancy": {"label": "Expectancy", "value": round(expectancy, 6), "unit": "USDT/trade"},
        "maximum_drawdown": {
            "label": "Maximum Drawdown",
            **dd,
        },
        "sharpe_ratio": {
            "label": "Sharpe Ratio",
            "value": sharpe,
            "note": "per-trade returns vs start equity; sample-limited",
        },
        "sortino_ratio": {
            "label": "Sortino Ratio",
            "value": sortino,
            "note": "downside deviation of per-trade returns; sample-limited",
        },
        "consecutive_wins_losses": {
            "label": "Consecutive Wins/Losses",
            **streaks,
        },
        "strategy_wise_performance": {
            "label": "Strategy-wise Performance",
            "rows": strat,
            "note": "Helps decide which strategies to keep or disable — not a profitability promise",
        },
        "net_pnl": round(sum(pnls), 6),
        "profitability_promised": False,
        "sample_limited": n < 30,
    }
