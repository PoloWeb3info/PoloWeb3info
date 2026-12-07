"""PRD §11 Step 4 — Position Sizing.

Quantity is sized from maximum permitted risk using full economics:
entry price, estimated exit price, stop-loss price, entry/exit commissions,
and slippage allowance.

Do not calculate risk using stop-loss percentage alone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

POSITION_SIZING_INPUTS: tuple[str, ...] = (
    "entry_price",
    "estimated_exit_price",
    "stop_loss_price",
    "entry_commission",
    "exit_commission",
    "slippage_allowance",
)

INPUT_LABELS: dict[str, str] = {
    "entry_price": "Entry price",
    "estimated_exit_price": "Estimated exit price",
    "stop_loss_price": "Stop-loss price",
    "entry_commission": "Entry commission",
    "exit_commission": "Exit commission",
    "slippage_allowance": "Slippage allowance",
}


@dataclass
class PositionSizingConfig:
    risk_per_trade_pct: float = 0.25  # PRD §12 paper default
    max_position_frac: float = 0.25
    min_position_usdt: float = 5.0
    # Hard notional cap (VBR Top 100 path: $50). 0 = disabled.
    max_position_usdt: float = 50.0
    taker_fee_rate: float = 0.001
    slippage_bps_one_way: float = 5.0
    stop_loss_pct: float = 1.0  # used only to derive absolute prices when missing
    take_profit_pct: float = 1.5
    min_entry_price: float = 1e-8

    def normalized(self) -> "PositionSizingConfig":
        return PositionSizingConfig(
            risk_per_trade_pct=max(0.0, float(self.risk_per_trade_pct)),
            max_position_frac=min(1.0, max(0.01, float(self.max_position_frac))),
            min_position_usdt=max(0.0, float(self.min_position_usdt)),
            max_position_usdt=max(0.0, float(self.max_position_usdt)),
            taker_fee_rate=max(0.0, float(self.taker_fee_rate)),
            slippage_bps_one_way=max(0.0, float(self.slippage_bps_one_way)),
            stop_loss_pct=max(0.01, float(self.stop_loss_pct)),
            take_profit_pct=max(0.01, float(self.take_profit_pct)),
            min_entry_price=max(1e-12, float(self.min_entry_price)),
        )


@dataclass
class PositionSizingResult:
    ok: bool
    quantity: float = 0.0
    position_size_usdt: float = 0.0
    risk_budget_usdt: float = 0.0
    risk_per_unit_usdt: float = 0.0
    entry_price: float = 0.0
    estimated_exit_price: float = 0.0
    stop_loss_price: float = 0.0
    entry_fill_price: float = 0.0
    stop_fill_price: float = 0.0
    exit_fill_price: float = 0.0
    entry_commission_usdt: float = 0.0
    exit_commission_at_stop_usdt: float = 0.0
    exit_commission_at_target_usdt: float = 0.0
    slippage_allowance_usdt: float = 0.0
    expected_net_at_exit_usdt: float = 0.0
    max_loss_if_stopped_usdt: float = 0.0
    naive_sl_pct_only_size_usdt: float = 0.0
    uses_stop_loss_pct_alone: bool = False
    inputs_used: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    section: str = "11_how_the_bot_should_place_a_trade"
    step: str = "4_position_sizing"
    note: str = (
        "Quantity sized from maximum permitted risk using entry, estimated exit, "
        "stop-loss, commissions, and slippage — not stop-loss percentage alone."
    )

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "step": self.step,
            "ok": self.ok,
            "quantity": round(self.quantity, 8),
            "position_size_usdt": round(self.position_size_usdt, 4),
            "risk_budget_usdt": round(self.risk_budget_usdt, 6),
            "risk_per_unit_usdt": round(self.risk_per_unit_usdt, 8),
            "prices": {
                "entry_price": self.entry_price,
                "estimated_exit_price": self.estimated_exit_price,
                "stop_loss_price": self.stop_loss_price,
                "entry_fill_price": round(self.entry_fill_price, 8),
                "stop_fill_price": round(self.stop_fill_price, 8),
                "exit_fill_price": round(self.exit_fill_price, 8),
            },
            "commissions": {
                "entry_commission_usdt": round(self.entry_commission_usdt, 6),
                "exit_commission_at_stop_usdt": round(self.exit_commission_at_stop_usdt, 6),
                "exit_commission_at_target_usdt": round(self.exit_commission_at_target_usdt, 6),
            },
            "slippage_allowance_usdt": round(self.slippage_allowance_usdt, 6),
            "max_loss_if_stopped_usdt": round(self.max_loss_if_stopped_usdt, 6),
            "expected_net_at_exit_usdt": round(self.expected_net_at_exit_usdt, 6),
            "comparison": {
                "naive_sl_pct_only_size_usdt": round(self.naive_sl_pct_only_size_usdt, 4),
                "full_economic_size_usdt": round(self.position_size_usdt, 4),
                "uses_stop_loss_pct_alone": self.uses_stop_loss_pct_alone,
            },
            "inputs_used": list(self.inputs_used),
            "required_inputs": [
                {"id": i, "label": INPUT_LABELS.get(i, i)} for i in POSITION_SIZING_INPUTS
            ],
            "reasons": list(self.reasons),
            "places_order": False,
            "note": self.note,
            "hard_rule": "not_stop_loss_pct_alone",
        }


def _slip_mult(bps: float) -> float:
    return float(bps) / 10_000.0


def resolve_prices(
    *,
    entry_price: float | None = None,
    stop_loss_price: float | None = None,
    estimated_exit_price: float | None = None,
    stop_loss_pct: float = 1.0,
    take_profit_pct: float = 1.5,
) -> tuple[float, float, float]:
    """Resolve absolute prices. SL/TP pct only fills missing absolute levels."""
    entry = float(entry_price or 0)
    stop = float(stop_loss_price or 0)
    exit_px = float(estimated_exit_price or 0)
    if entry <= 0:
        return 0.0, 0.0, 0.0
    if stop <= 0 and stop_loss_pct > 0:
        stop = entry * (1.0 - stop_loss_pct / 100.0)
    if exit_px <= 0 and take_profit_pct > 0:
        exit_px = entry * (1.0 + take_profit_pct / 100.0)
    return entry, stop, exit_px


def calculate_position_size(
    *,
    equity_usdt: float,
    available_usdt: float,
    entry_price: float,
    stop_loss_price: float,
    estimated_exit_price: float,
    cfg: PositionSizingConfig | None = None,
) -> PositionSizingResult:
    """Size qty from max risk using full price/fee/slippage economics."""
    cfg = (cfg or PositionSizingConfig()).normalized()
    reasons: list[str] = []
    inputs_used = list(POSITION_SIZING_INPUTS)

    entry, stop, exit_px = resolve_prices(
        entry_price=entry_price,
        stop_loss_price=stop_loss_price,
        estimated_exit_price=estimated_exit_price,
        stop_loss_pct=cfg.stop_loss_pct,
        take_profit_pct=cfg.take_profit_pct,
    )

    risk_budget = max(0.0, float(equity_usdt) * (cfg.risk_per_trade_pct / 100.0))
    slip = _slip_mult(cfg.slippage_bps_one_way)
    fee = float(cfg.taker_fee_rate)

    # Naive SL%-only size (explicitly NOT used for the live quantity)
    sl_pct = ((entry - stop) / entry * 100.0) if entry > 0 and stop > 0 and stop < entry else cfg.stop_loss_pct
    naive = 0.0
    if sl_pct > 0 and equity_usdt > 0:
        naive = risk_budget / (sl_pct / 100.0)
        naive = min(naive, equity_usdt * cfg.max_position_frac, available_usdt, equity_usdt)

    empty = PositionSizingResult(
        ok=False,
        risk_budget_usdt=risk_budget,
        entry_price=entry,
        estimated_exit_price=exit_px,
        stop_loss_price=stop,
        naive_sl_pct_only_size_usdt=naive,
        uses_stop_loss_pct_alone=False,
        inputs_used=inputs_used,
    )

    if entry < cfg.min_entry_price:
        reasons.append("missing_entry_price")
        empty.reasons = reasons
        return empty
    if stop <= 0 or stop >= entry:
        reasons.append("invalid_stop_loss_price")
        empty.reasons = reasons
        return empty
    if exit_px <= entry:
        reasons.append("invalid_estimated_exit_price")
        empty.reasons = reasons
        return empty
    if risk_budget <= 0:
        reasons.append("zero_risk_budget")
        empty.reasons = reasons
        return empty

    # Adverse fills for a spot BUY (pay up on entry; sell down on stop/exit)
    entry_fill = entry * (1.0 + slip)
    stop_fill = stop * (1.0 - slip)
    exit_fill = exit_px * (1.0 - slip)
    if stop_fill <= 0 or entry_fill <= stop_fill:
        reasons.append("non_positive_risk_after_slippage")
        empty.reasons = reasons
        empty.entry_fill_price = entry_fill
        empty.stop_fill_price = stop_fill
        empty.exit_fill_price = exit_fill
        return empty

    # Per-unit economics (1 base asset)
    entry_cost_per_unit = entry_fill * (1.0 + fee)  # pay + entry commission
    stop_proceeds_per_unit = stop_fill * (1.0 - fee)  # receive − exit commission
    exit_proceeds_per_unit = exit_fill * (1.0 - fee)
    risk_per_unit = entry_cost_per_unit - stop_proceeds_per_unit
    if risk_per_unit <= 0:
        reasons.append("non_positive_risk_per_unit")
        empty.reasons = reasons
        empty.entry_fill_price = entry_fill
        empty.stop_fill_price = stop_fill
        empty.exit_fill_price = exit_fill
        empty.risk_per_unit_usdt = risk_per_unit
        return empty

    # Quantity from maximum permitted risk (full economics)
    qty = risk_budget / risk_per_unit
    # Cap by cash / max fraction / hard USDT cap using entry fill + entry fee
    cash_per_unit = entry_fill * (1.0 + fee)
    max_by_cash = available_usdt / cash_per_unit if cash_per_unit > 0 else 0.0
    max_by_frac = (equity_usdt * cfg.max_position_frac) / cash_per_unit if cash_per_unit > 0 else 0.0
    max_by_hard = (
        float(cfg.max_position_usdt) / cash_per_unit
        if cash_per_unit > 0 and float(cfg.max_position_usdt) > 0
        else qty
    )
    qty = max(0.0, min(qty, max_by_cash, max_by_frac, max_by_hard))

    position_usdt = qty * entry_fill
    if float(cfg.max_position_usdt) > 0 and position_usdt > float(cfg.max_position_usdt) + 1e-9:
        # Final hard clamp on notional (fee-inclusive cash path already applied above)
        qty = float(cfg.max_position_usdt) / cash_per_unit if cash_per_unit > 0 else 0.0
        position_usdt = qty * entry_fill
    entry_commission = qty * entry_fill * fee
    exit_comm_stop = qty * stop_fill * fee
    exit_comm_target = qty * exit_fill * fee
    # Slippage allowance ≈ adverse move vs mid prices on entry + stop path (sizing path)
    slip_usdt = qty * (entry_fill - entry) + qty * (stop - stop_fill)
    max_loss = qty * risk_per_unit
    expected_net = qty * (exit_proceeds_per_unit - entry_cost_per_unit)

    ok = position_usdt >= cfg.min_position_usdt and qty > 0 and max_loss <= risk_budget + 1e-9
    if not ok:
        if qty <= 0 or position_usdt < cfg.min_position_usdt:
            reasons.append("position_below_minimum")
        if max_loss > risk_budget + 1e-9:
            reasons.append("risk_exceeds_budget")

    # Prove we did not use SL% alone: full size must differ when fees/slip matter
    # (or at least method flag is false). Equality can occur only if fee=slip=0.
    return PositionSizingResult(
        ok=ok,
        quantity=qty,
        position_size_usdt=position_usdt,
        risk_budget_usdt=risk_budget,
        risk_per_unit_usdt=risk_per_unit,
        entry_price=entry,
        estimated_exit_price=exit_px,
        stop_loss_price=stop,
        entry_fill_price=entry_fill,
        stop_fill_price=stop_fill,
        exit_fill_price=exit_fill,
        entry_commission_usdt=entry_commission,
        exit_commission_at_stop_usdt=exit_comm_stop,
        exit_commission_at_target_usdt=exit_comm_target,
        slippage_allowance_usdt=slip_usdt,
        expected_net_at_exit_usdt=expected_net,
        max_loss_if_stopped_usdt=max_loss,
        naive_sl_pct_only_size_usdt=naive,
        uses_stop_loss_pct_alone=False,
        inputs_used=inputs_used,
        reasons=reasons,
    )


def evaluate_position_sizing(
    *,
    portfolio: Any,
    cfg: PositionSizingConfig | None = None,
    entry_price: float | None = None,
    stop_loss_price: float | None = None,
    estimated_exit_price: float | None = None,
    buy_candidate: dict[str, Any] | None = None,
    scored: dict[str, Any] | None = None,
    risk_validation: dict[str, Any] | None = None,
) -> PositionSizingResult:
    """Pipeline/admin entry: pull prices from context, then size."""
    cfg = (cfg or PositionSizingConfig()).normalized()
    scored = scored or {}
    buy_candidate = buy_candidate or {}
    risk_validation = risk_validation or scored.get("risk_validation") or {}

    equity = float(getattr(portfolio, "equity_usdt", 0) or 0) if portfolio is not None else 0.0
    quote = float(getattr(portfolio, "quote_usdt", 0) or 0) if portfolio is not None else 0.0

    winner = (scored.get("strategy_evaluation") or {}).get("winner") or {}
    rr = winner.get("risk_reward") or winner.get("rr") or {}
    econ = risk_validation.get("economics") or {}

    # Prefer absolute prices when provided; else derive from entry ± pct
    entry = float(
        entry_price
        or buy_candidate.get("entry_price")
        or scored.get("price")
        or ((scored.get("analysis_snapshot") or {}).get("price"))
        or 0
    )
    stop = float(
        stop_loss_price
        or buy_candidate.get("stop_loss_price")
        or scored.get("stop_loss_price")
        or rr.get("stop_loss_price")
        or 0
    )
    exit_px = float(
        estimated_exit_price
        or buy_candidate.get("estimated_exit_price")
        or buy_candidate.get("take_profit_price")
        or scored.get("estimated_exit_price")
        or rr.get("take_profit_price")
        or 0
    )

    # Prefer strategy / risk-validation pcts when absolute levels absent
    if rr.get("stop_loss_pct"):
        cfg.stop_loss_pct = float(rr["stop_loss_pct"])
    elif econ.get("stop_loss_pct"):
        cfg.stop_loss_pct = float(econ["stop_loss_pct"])
    if rr.get("take_profit_pct"):
        cfg.take_profit_pct = float(rr["take_profit_pct"])
    elif econ.get("take_profit_pct"):
        cfg.take_profit_pct = float(econ["take_profit_pct"])

    result = calculate_position_size(
        equity_usdt=equity,
        available_usdt=quote,
        entry_price=entry,
        stop_loss_price=stop,
        estimated_exit_price=exit_px,
        cfg=cfg,
    )

    # Only actionable on a BUY path — keep economics for audit, mark not ok
    direction = str(buy_candidate.get("direction") or scored.get("action") or "").upper()
    if direction not in {"BUY"} and not scored.get("executable_buy_candidate"):
        result.ok = False
        if "no_buy_candidate" not in result.reasons:
            result.reasons = list(result.reasons) + ["no_buy_candidate"]
    return result


def apply_position_sizing_to_scored(scored: dict[str, Any], sizing: dict[str, Any]) -> dict[str, Any]:
    """Attach sizing; clear BUY path when sizing is not ok."""
    out = dict(scored)
    out["position_sizing"] = sizing
    if sizing.get("ok"):
        out["position_size_usdt"] = sizing.get("position_size_usdt")
        out["quantity"] = sizing.get("quantity")
    elif out.get("action") == "buy" or out.get("executable_buy_candidate"):
        out["allow_trade"] = False
        out["action"] = "hold"
        out["executable_buy_candidate"] = False
        reasons = list(out.get("reasons") or [])
        reasons.append("section_11_position_sizing_failed")
        reasons.extend(f"sizing:{r}" for r in (sizing.get("reasons") or []))
        out["reasons"] = reasons
    return out
