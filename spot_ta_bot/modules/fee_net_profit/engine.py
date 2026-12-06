"""PRD §13 — Fee and Net Profit Engine.

Calculate profitability before every proposed entry.
Reject trades with insufficient expected net profitability.
Do not execute just because price movement is positive.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from spot_ta_bot.modules.fee_net_profit.config import (
    DATA_LABELS,
    REQUIRED_DATA,
    FeeNetProfitConfig,
)


@dataclass
class FeeNetProfitResult:
    ok: bool
    allow_entry: bool
    rejected: bool
    classification: str  # maker | taker
    actual_commission_rate: float
    discount_pct: float
    entry_fee_usdt: float
    exit_fee_usdt: float
    spread_cost_usdt: float
    slippage_cost_usdt: float
    other_execution_costs_usdt: float
    total_transaction_cost_usdt: float
    gross_pnl_usdt: float
    net_pnl_usdt: float
    net_to_cost_ratio: float | None
    min_net_to_cost_ratio: float
    commission_asset: str
    commission_asset_conversion: dict[str, Any]
    fill_assumptions: dict[str, Any]
    reasons: list[str] = field(default_factory=list)
    section: str = "13_fee_and_net_profit_engine"
    note: str = (
        "Net PnL = Gross − Entry Fee − Exit Fee − Other Execution Costs. "
        "Expected net must be ≥ 3× total transaction cost. "
        "Positive price movement alone is not sufficient."
    )

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "ok": self.ok,
            "allow_entry": self.allow_entry,
            "rejected": self.rejected,
            "classification": self.classification,
            "maker_taker_classification": self.classification,
            "actual_account_commission_rate": round(self.actual_commission_rate, 8),
            "applicable_discounts": {"discount_pct": self.discount_pct},
            "entry_fee_usdt": round(self.entry_fee_usdt, 8),
            "exit_fee_usdt": round(self.exit_fee_usdt, 8),
            "spread_cost_usdt": round(self.spread_cost_usdt, 8),
            "slippage_cost_usdt": round(self.slippage_cost_usdt, 8),
            "other_execution_costs_usdt": round(self.other_execution_costs_usdt, 8),
            "total_transaction_cost_usdt": round(self.total_transaction_cost_usdt, 8),
            "gross_pnl_usdt": round(self.gross_pnl_usdt, 8),
            "net_pnl_usdt": round(self.net_pnl_usdt, 8),
            "net_to_cost_ratio": None
            if self.net_to_cost_ratio is None
            else round(self.net_to_cost_ratio, 4),
            "min_net_to_cost_ratio": self.min_net_to_cost_ratio,
            "commission_asset": self.commission_asset,
            "commission_asset_conversion": self.commission_asset_conversion,
            "fill_assumptions": self.fill_assumptions,
            "required_data": [
                {"id": d, "label": DATA_LABELS.get(d, d)} for d in REQUIRED_DATA
            ],
            "formula": "Net PnL = Gross PnL - Entry Fee - Exit Fee - Other Execution Costs",
            "initial_rule": "expected_net_profit >= 3x_estimated_total_transaction_cost",
            "reasons": list(self.reasons),
            "places_order": False,
            "hard_rule": "reject_insufficient_expected_net;not_positive_move_alone",
            "note": self.note,
        }


def _spread_bps(order_book: dict[str, Any] | None, default_bps: float) -> float:
    if not order_book:
        return float(default_bps)
    if order_book.get("spread_bps") is not None:
        try:
            return max(0.0, float(order_book["spread_bps"]))
        except (TypeError, ValueError):
            pass
    bid = float(order_book.get("best_bid") or 0)
    ask = float(order_book.get("best_ask") or 0)
    if bid > 0 and ask > 0 and ask >= bid:
        mid = (bid + ask) / 2.0
        if mid > 0:
            return (ask - bid) / mid * 10_000.0
    return float(default_bps)


def evaluate_fee_net_profit(
    *,
    entry_price: float,
    exit_price: float,
    quantity: float,
    position_size_usdt: float | None = None,
    order_book: dict[str, Any] | None = None,
    is_maker: bool | None = None,
    cfg: FeeNetProfitConfig | None = None,
    order_style: str | None = None,
) -> FeeNetProfitResult:
    """Pre-entry profitability check with realistic fill assumptions."""
    cfg = (cfg or FeeNetProfitConfig()).normalized()
    reasons: list[str] = []

    entry = float(entry_price or 0)
    exit_px = float(exit_price or 0)
    qty = float(quantity or 0)
    size = float(position_size_usdt) if position_size_usdt is not None else (entry * qty if entry > 0 else 0.0)

    # Maker/taker classification from style preference
    if is_maker is None:
        style = str(order_style or "").lower()
        is_maker = cfg.prefer_maker and style in {
            "",
            "limit",
            "post_only_limit",
            "post_only",
            "maker",
        }
        if style in {"market", "marketable_limit", "taker"}:
            is_maker = False
    classification = "maker" if is_maker else "taker"
    rate = cfg.effective_rate(is_maker=bool(is_maker))

    if entry <= 0 or exit_px <= 0 or qty <= 0 or size < cfg.min_position_usdt:
        return FeeNetProfitResult(
            ok=False,
            allow_entry=False,
            rejected=True,
            classification=classification,
            actual_commission_rate=rate,
            discount_pct=cfg.discount_pct,
            entry_fee_usdt=0.0,
            exit_fee_usdt=0.0,
            spread_cost_usdt=0.0,
            slippage_cost_usdt=0.0,
            other_execution_costs_usdt=0.0,
            total_transaction_cost_usdt=0.0,
            gross_pnl_usdt=0.0,
            net_pnl_usdt=0.0,
            net_to_cost_ratio=None,
            min_net_to_cost_ratio=cfg.min_net_to_cost_ratio,
            commission_asset=cfg.commission_asset,
            commission_asset_conversion={
                "asset": cfg.commission_asset,
                "rate_to_usdt": cfg.commission_asset_rate_to_usdt,
            },
            fill_assumptions={},
            reasons=["insufficient_inputs_for_fee_net_profit"],
        )

    # Realistic fill assumptions: adverse slip + half-spread each way
    slip = cfg.slippage_bps_one_way / 10_000.0
    spread_bps = _spread_bps(order_book, cfg.default_spread_bps)
    half_spread = (spread_bps / 10_000.0) / 2.0

    entry_fill = entry * (1.0 + slip + half_spread)  # buy pays up
    exit_fill = exit_px * (1.0 - slip - half_spread)  # sell receives down

    entry_notional = qty * entry_fill
    exit_notional = qty * exit_fill

    entry_fee_native = entry_notional * rate
    exit_fee_native = exit_notional * rate
    # Commission asset conversion → USDT
    conv = float(cfg.commission_asset_rate_to_usdt) or 1.0
    entry_fee = entry_fee_native * conv
    exit_fee = exit_fee_native * conv

    # Spread + slippage as explicit other execution costs (on intended notionals)
    intended_entry_notional = qty * entry
    intended_exit_notional = qty * exit_px
    slip_cost = intended_entry_notional * slip + intended_exit_notional * slip
    spread_cost = intended_entry_notional * half_spread + intended_exit_notional * half_spread
    other = slip_cost + spread_cost

    gross = (exit_fill - entry_fill) * qty  # at realistic fills before fees
    # Gross before fee/slip accounting for display: price move on mid
    gross_mid = (exit_px - entry) * qty
    net = gross_mid - entry_fee - exit_fee - other
    # Prefer consistent formula using mid gross as "Gross PnL" per PRD wording
    gross = gross_mid

    total_cost = entry_fee + exit_fee + other
    ratio = (net / total_cost) if total_cost > 0 else (None if net <= 0 else float("inf"))

    positive_move_alone = gross > 0
    ratio_ok = ratio is not None and ratio >= cfg.min_net_to_cost_ratio
    net_positive = net > 0
    allow = bool(ratio_ok and net_positive and size >= cfg.min_position_usdt)

    if not net_positive:
        reasons.append("expected_net_not_positive")
    if positive_move_alone and not allow:
        reasons.append("positive_price_move_alone_insufficient")
    if ratio is not None and ratio < cfg.min_net_to_cost_ratio:
        reasons.append(
            f"net_to_cost_ratio_{ratio:.2f}_below_min_{cfg.min_net_to_cost_ratio:.2f}"
        )
    if total_cost <= 0:
        reasons.append("zero_transaction_cost_unexpected")
    if allow:
        reasons.append("expected_net_profit_sufficient")

    return FeeNetProfitResult(
        ok=True,
        allow_entry=allow,
        rejected=not allow,
        classification=classification,
        actual_commission_rate=rate,
        discount_pct=cfg.discount_pct,
        entry_fee_usdt=entry_fee,
        exit_fee_usdt=exit_fee,
        spread_cost_usdt=spread_cost,
        slippage_cost_usdt=slip_cost,
        other_execution_costs_usdt=other,
        total_transaction_cost_usdt=total_cost,
        gross_pnl_usdt=gross,
        net_pnl_usdt=net,
        net_to_cost_ratio=None if ratio == float("inf") else ratio,
        min_net_to_cost_ratio=cfg.min_net_to_cost_ratio,
        commission_asset=cfg.commission_asset,
        commission_asset_conversion={
            "asset": cfg.commission_asset,
            "native_entry_fee": round(entry_fee_native, 8),
            "native_exit_fee": round(exit_fee_native, 8),
            "rate_to_usdt": conv,
            "entry_fee_usdt": round(entry_fee, 8),
            "exit_fee_usdt": round(exit_fee, 8),
        },
        fill_assumptions={
            "entry_price": entry,
            "exit_price": exit_px,
            "entry_fill_price": round(entry_fill, 8),
            "exit_fill_price": round(exit_fill, 8),
            "quantity": qty,
            "position_size_usdt": round(size, 6),
            "slippage_bps_one_way": cfg.slippage_bps_one_way,
            "spread_bps": round(spread_bps, 6),
            "classification": classification,
            "order_style": order_style,
        },
        reasons=reasons,
    )
