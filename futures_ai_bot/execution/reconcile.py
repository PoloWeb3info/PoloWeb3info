"""Reconcile local intent vs exchange positions / openAlgoOrders."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from futures_ai_bot.market_data.binance_futures_public import normalize_fapi_symbol
from futures_ai_bot.market_data.binance_futures_signed import BinanceFuturesSignedClient


@dataclass(frozen=True)
class ReconcileReport:
    ok: bool
    reason: str
    exchange_positions: list[dict[str, Any]] = field(default_factory=list)
    open_algo_orders: list[dict[str, Any]] = field(default_factory=list)
    issues: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _abs_pos_amt(row: dict[str, Any]) -> float:
    try:
        return abs(float(row.get("positionAmt") or 0))
    except (TypeError, ValueError):
        return 0.0


def reconcile_symbol(
    client: BinanceFuturesSignedClient,
    symbol: str,
    *,
    expect_open: bool,
    require_algo_sl: bool = True,
) -> ReconcileReport:
    """Compare exchange truth for one symbol against expected open/protected state."""
    sym = normalize_fapi_symbol(symbol)
    positions = client.position_risk(sym)
    open_pos = [p for p in positions if normalize_fapi_symbol(str(p.get("symbol") or "")) == sym and _abs_pos_amt(p) > 0]
    algos = client.open_algo_orders(sym)
    issues: list[str] = []

    has_pos = len(open_pos) > 0
    if expect_open and not has_pos:
        issues.append("expected_open_position_missing")
    if not expect_open and has_pos:
        issues.append("unexpected_open_position")

    if expect_open and require_algo_sl:
        sl_types = {"STOP_MARKET", "STOP"}
        has_sl = any(str(a.get("type") or a.get("orderType") or "").upper() in sl_types for a in algos)
        # Also accept algoType CONDITIONAL + type STOP_MARKET
        if not has_sl:
            issues.append("missing_algo_stop_loss")

    ok = not issues
    return ReconcileReport(
        ok=ok,
        reason="reconcile_ok" if ok else "reconcile_mismatch",
        exchange_positions=open_pos,
        open_algo_orders=algos,
        issues=tuple(issues),
    )
