"""Fee-net expectancy, profit factor, and drawdown metrics.

No profitability promise — these measure observed paper/live journals only.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Iterable

from futures_ai_bot.execution.models import ClosedTrade


@dataclass(frozen=True)
class JournalMetrics:
    trades: int
    wins: int
    losses: int
    win_rate: float
    gross_profit: float
    gross_loss: float
    fee_net_pnl: float
    expectancy: float
    profit_factor: float | None
    max_drawdown_pct: float
    by_structure: dict[str, dict[str, float]]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _equity_curve(nets: list[float], start: float = 100.0) -> tuple[list[float], float]:
    eq = start
    peak = start
    max_dd = 0.0
    curve = [start]
    for n in nets:
        eq += n
        curve.append(eq)
        if eq > peak:
            peak = eq
        if peak > 0:
            dd = (peak - eq) / peak * 100.0
            if dd > max_dd:
                max_dd = dd
    return curve, max_dd


def compute_metrics(
    trades: Iterable[ClosedTrade],
    *,
    starting_equity: float = 100.0,
) -> JournalMetrics:
    rows = list(trades)
    wins = [t for t in rows if t.net_pnl_usdt > 0]
    losses = [t for t in rows if t.net_pnl_usdt <= 0]
    gross_profit = sum(t.net_pnl_usdt for t in wins)
    # gross_loss as positive magnitude of losing nets
    gross_loss_mag = abs(sum(t.net_pnl_usdt for t in losses))
    fee_net = sum(t.net_pnl_usdt for t in rows)
    n = len(rows)
    win_rate = (len(wins) / n) if n else 0.0
    avg_win = (gross_profit / len(wins)) if wins else 0.0
    avg_loss = (gross_loss_mag / len(losses)) if losses else 0.0
    expectancy = (win_rate * avg_win) - ((1.0 - win_rate) * avg_loss) if n else 0.0
    pf = (gross_profit / gross_loss_mag) if gross_loss_mag > 1e-12 else (None if not wins else float("inf"))

    by_structure: dict[str, dict[str, float]] = {}
    for t in rows:
        key = t.structure_type or "unknown"
        bucket = by_structure.setdefault(key, {"trades": 0, "fee_net_pnl": 0.0, "wins": 0})
        bucket["trades"] += 1
        bucket["fee_net_pnl"] += t.net_pnl_usdt
        if t.net_pnl_usdt > 0:
            bucket["wins"] += 1

    _, max_dd = _equity_curve([t.net_pnl_usdt for t in rows], start=starting_equity)

    return JournalMetrics(
        trades=n,
        wins=len(wins),
        losses=len(losses),
        win_rate=round(win_rate, 4),
        gross_profit=round(gross_profit, 6),
        gross_loss=round(gross_loss_mag, 6),
        fee_net_pnl=round(fee_net, 6),
        expectancy=round(expectancy, 6),
        profit_factor=(round(pf, 6) if isinstance(pf, float) and pf != float("inf") else pf),
        max_drawdown_pct=round(max_dd, 4),
        by_structure=by_structure,
    )
