"""PRD §11 Step 3 — Risk Validation.

Risk Engine checklist. If any required condition fails, reject the trade.
"""

from __future__ import annotations

import calendar
import time
from dataclasses import dataclass, field
from typing import Any

RISK_VALIDATION_CHECKS: tuple[str, ...] = (
    "current_equity",
    "available_usdt",
    "existing_positions",
    "maximum_position_size",
    "stop_loss_distance",
    "estimated_entry_fee",
    "estimated_exit_fee",
    "expected_slippage",
    "maximum_daily_loss",
    "minimum_expected_net_reward",
)

CHECK_LABELS: dict[str, str] = {
    "current_equity": "Current equity",
    "available_usdt": "Available USDT",
    "existing_positions": "Existing positions",
    "maximum_position_size": "Maximum position size",
    "stop_loss_distance": "Stop-loss distance",
    "estimated_entry_fee": "Estimated entry fee",
    "estimated_exit_fee": "Estimated exit fee",
    "expected_slippage": "Expected slippage",
    "maximum_daily_loss": "Maximum daily loss",
    "minimum_expected_net_reward": "Minimum expected net reward",
}


@dataclass
class RiskCheck:
    id: str
    passed: bool
    detail: str = ""
    value: Any = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": CHECK_LABELS.get(self.id, self.id),
            "passed": self.passed,
            "detail": self.detail,
            "value": self.value,
        }


@dataclass
class RiskValidationConfig:
    min_equity_usdt: float = 10.0
    min_available_usdt: float = 5.0
    min_position_usdt: float = 5.0
    max_position_frac: float = 0.25
    risk_per_trade_pct: float = 1.0
    stop_loss_pct: float = 1.0
    take_profit_pct: float = 1.5
    min_stop_loss_pct: float = 0.2
    max_stop_loss_pct: float = 10.0
    taker_fee_rate: float = 0.001
    max_fee_pct_of_size: float = 1.0  # entry or exit fee as % of size
    slippage_bps_one_way: float = 5.0
    max_slippage_bps_one_way: float = 50.0
    max_daily_loss_pct: float = 1.0  # PRD §12 paper default
    max_daily_loss_usdt: float | None = None
    min_expected_net_usdt: float = 0.05
    allow_existing_position: bool = False

    def normalized(self) -> "RiskValidationConfig":
        return RiskValidationConfig(**{k: getattr(self, k) for k in self.__dataclass_fields__})


@dataclass
class RiskValidationResult:
    passed: bool
    rejected: bool
    checks: list[RiskCheck] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    position_size_usdt: float = 0.0
    stop_loss_pct: float = 1.0
    take_profit_pct: float = 1.5
    entry_fee_usdt: float = 0.0
    exit_fee_usdt: float = 0.0
    slippage_cost_usdt: float = 0.0
    expected_net_usdt: float = 0.0
    equity_usdt: float = 0.0
    available_usdt: float = 0.0
    section: str = "11_how_the_bot_should_place_a_trade"
    step: str = "3_risk_validation"
    note: str = "If any required condition fails, reject the trade."

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "step": self.step,
            "passed": self.passed,
            "rejected": self.rejected,
            "all_passed": self.passed,
            "checks": [c.as_dict() for c in self.checks],
            "failed": list(self.failed),
            "passed_count": sum(1 for c in self.checks if c.passed),
            "total_checks": len(self.checks),
            "economics": {
                "equity_usdt": round(self.equity_usdt, 4),
                "available_usdt": round(self.available_usdt, 4),
                "position_size_usdt": round(self.position_size_usdt, 4),
                "stop_loss_pct": self.stop_loss_pct,
                "take_profit_pct": self.take_profit_pct,
                "entry_fee_usdt": round(self.entry_fee_usdt, 6),
                "exit_fee_usdt": round(self.exit_fee_usdt, 6),
                "slippage_cost_usdt": round(self.slippage_cost_usdt, 6),
                "expected_net_usdt": round(self.expected_net_usdt, 6),
            },
            "places_order": False,
            "note": self.note,
            "hard_rule": "reject_if_any_risk_condition_fails",
        }


def _daily_pnl(fills: list[dict[str, Any]] | None) -> float:
    if not fills:
        return 0.0
    now = time.gmtime()
    day_start = calendar.timegm((now.tm_year, now.tm_mon, now.tm_mday, 0, 0, 0, 0, 0, 0))
    total = 0.0
    for f in fills:
        if float(f.get("ts") or 0) >= day_start:
            total += float(f.get("pnl") or 0)
    return total


def _size(
    *,
    equity: float,
    available: float,
    stop_loss_pct: float,
    risk_per_trade_pct: float,
    max_position_frac: float,
) -> float:
    if stop_loss_pct <= 0 or equity <= 0:
        return 0.0
    risk_budget = equity * (risk_per_trade_pct / 100.0)
    notional = risk_budget / (stop_loss_pct / 100.0)
    cap = equity * max_position_frac
    return max(0.0, min(notional, cap, available, equity))


def evaluate_risk_validation(
    *,
    portfolio: Any,
    cfg: RiskValidationConfig | None = None,
    buy_candidate: dict[str, Any] | None = None,
    scored: dict[str, Any] | None = None,
) -> RiskValidationResult:
    """Run all §11 Step 3 checks. Any failure → rejected."""
    cfg = (cfg or RiskValidationConfig()).normalized()
    scored = scored or {}
    buy_candidate = buy_candidate or {}

    equity = float(getattr(portfolio, "equity_usdt", 0) or 0) if portfolio is not None else 0.0
    quote = float(getattr(portfolio, "quote_usdt", 0) or 0) if portfolio is not None else 0.0
    starting = (
        float(getattr(portfolio, "starting_capital_usdt", equity) or equity) if portfolio is not None else equity
    )
    raw_signal = scored.get("signal")
    if isinstance(raw_signal, dict):
        signal_symbol = raw_signal.get("symbol")
    else:
        signal_symbol = getattr(raw_signal, "symbol", None)
    symbol = str(
        scored.get("symbol")
        or buy_candidate.get("symbol")
        or signal_symbol
        or ""
    )
    position = None
    if portfolio is not None:
        try:
            position = portfolio.position_for(symbol) if symbol else None  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            position = getattr(portfolio, "position", None)
    fills = list(getattr(portfolio, "fills", None) or []) if portfolio is not None else []

    # Prefer strategy R:R from candidate / scored when present
    winner = (scored.get("strategy_evaluation") or {}).get("winner") or {}
    rr = winner.get("risk_reward") or winner.get("rr") or {}
    sl = float(rr.get("stop_loss_pct") or cfg.stop_loss_pct)
    tp = float(rr.get("take_profit_pct") or cfg.take_profit_pct)
    size = _size(
        equity=equity,
        available=quote,
        stop_loss_pct=sl,
        risk_per_trade_pct=cfg.risk_per_trade_pct,
        max_position_frac=cfg.max_position_frac,
    )
    entry_fee = size * cfg.taker_fee_rate
    exit_fee = size * cfg.taker_fee_rate
    slip = size * (cfg.slippage_bps_one_way / 10_000.0) * 2.0
    expected_gross = size * (tp / 100.0)
    expected_net = expected_gross - entry_fee - exit_fee - slip

    checks: list[RiskCheck] = []

    # 1) Current equity
    eq_ok = equity >= cfg.min_equity_usdt
    checks.append(RiskCheck("current_equity", eq_ok, f"equity={equity:.4f} min={cfg.min_equity_usdt}", equity))

    # 2) Available USDT
    avail_ok = quote >= max(cfg.min_available_usdt, cfg.min_position_usdt)
    checks.append(RiskCheck("available_usdt", avail_ok, f"quote={quote:.4f} min={cfg.min_available_usdt}", quote))

    # 3) Existing positions — block only if THIS symbol already open (or allow_existing).
    # Other symbols may remain open up to MAX_SIMULTANEOUS_POSITIONS.
    has_pos = position is not None
    pos_ok = True if cfg.allow_existing_position else (not has_pos)
    checks.append(
        RiskCheck(
            "existing_positions",
            pos_ok,
            f"open_position_this_symbol={'yes' if has_pos else 'no'} allow_existing={cfg.allow_existing_position}",
            has_pos,
        )
    )

    # 4) Maximum position size
    max_size = equity * cfg.max_position_frac if equity > 0 else 0.0
    size_ok = size >= cfg.min_position_usdt and size <= max_size + 1e-9 and size <= quote + 1e-9
    checks.append(
        RiskCheck(
            "maximum_position_size",
            size_ok,
            f"size={size:.4f} max={max_size:.4f} frac={cfg.max_position_frac}",
            size,
        )
    )

    # 5) Stop-loss distance
    sl_ok = cfg.min_stop_loss_pct <= sl <= cfg.max_stop_loss_pct
    checks.append(
        RiskCheck(
            "stop_loss_distance",
            sl_ok,
            f"sl_pct={sl} range=[{cfg.min_stop_loss_pct},{cfg.max_stop_loss_pct}]",
            sl,
        )
    )

    # 6) Estimated entry fee
    entry_fee_pct = (entry_fee / size * 100.0) if size > 0 else 0.0
    entry_ok = size > 0 and entry_fee >= 0 and entry_fee_pct <= cfg.max_fee_pct_of_size
    checks.append(
        RiskCheck(
            "estimated_entry_fee",
            entry_ok,
            f"entry_fee={entry_fee:.6f} ({entry_fee_pct:.4f}% of size)",
            entry_fee,
        )
    )

    # 7) Estimated exit fee
    exit_fee_pct = (exit_fee / size * 100.0) if size > 0 else 0.0
    exit_ok = size > 0 and exit_fee >= 0 and exit_fee_pct <= cfg.max_fee_pct_of_size
    checks.append(
        RiskCheck(
            "estimated_exit_fee",
            exit_ok,
            f"exit_fee={exit_fee:.6f} ({exit_fee_pct:.4f}% of size)",
            exit_fee,
        )
    )

    # 8) Expected slippage
    slip_ok = cfg.slippage_bps_one_way <= cfg.max_slippage_bps_one_way and slip >= 0
    checks.append(
        RiskCheck(
            "expected_slippage",
            slip_ok,
            f"slip_bps_one_way={cfg.slippage_bps_one_way} cost={slip:.6f} max={cfg.max_slippage_bps_one_way}",
            slip,
        )
    )

    # 9) Maximum daily loss
    day_pnl = _daily_pnl(fills)
    max_loss = (
        float(cfg.max_daily_loss_usdt)
        if cfg.max_daily_loss_usdt is not None
        else starting * (cfg.max_daily_loss_pct / 100.0)
    )
    loss_hit = day_pnl <= -abs(max_loss) if max_loss > 0 else False
    checks.append(
        RiskCheck(
            "maximum_daily_loss",
            not loss_hit,
            f"day_pnl={day_pnl:.4f} max_loss={max_loss:.4f}",
            day_pnl,
        )
    )

    # 10) Minimum expected net reward
    net_ok = size >= cfg.min_position_usdt and expected_net >= cfg.min_expected_net_usdt and expected_net > 0
    checks.append(
        RiskCheck(
            "minimum_expected_net_reward",
            net_ok,
            f"net={expected_net:.6f} min={cfg.min_expected_net_usdt} gross={expected_gross:.6f}",
            expected_net,
        )
    )

    failed = [c.id for c in checks if not c.passed]
    passed = len(failed) == 0
    # Only meaningful to validate when there is a BUY candidate path
    direction = str(buy_candidate.get("direction") or scored.get("action") or "").upper()
    if direction not in {"BUY", "buy"} and not scored.get("executable_buy_candidate"):
        # No buy to validate — mark as rejected for execution purposes but note N/A
        return RiskValidationResult(
            passed=False,
            rejected=True,
            checks=checks,
            failed=failed or ["no_buy_candidate"],
            position_size_usdt=size,
            stop_loss_pct=sl,
            take_profit_pct=tp,
            entry_fee_usdt=entry_fee,
            exit_fee_usdt=exit_fee,
            slippage_cost_usdt=slip,
            expected_net_usdt=expected_net,
            equity_usdt=equity,
            available_usdt=quote,
            note="No BUY candidate to validate — trade rejected for execution.",
        )

    return RiskValidationResult(
        passed=passed,
        rejected=not passed,
        checks=checks,
        failed=failed,
        position_size_usdt=size,
        stop_loss_pct=sl,
        take_profit_pct=tp,
        entry_fee_usdt=entry_fee,
        exit_fee_usdt=exit_fee,
        slippage_cost_usdt=slip,
        expected_net_usdt=expected_net,
        equity_usdt=equity,
        available_usdt=quote,
    )


def apply_risk_validation_to_scored(scored: dict[str, Any], validation: dict[str, Any]) -> dict[str, Any]:
    """Reject BUY path when any risk condition fails."""
    out = dict(scored)
    out["risk_validation"] = validation
    if validation.get("rejected") or not validation.get("passed"):
        if out.get("action") == "buy" or out.get("executable_buy_candidate"):
            out["allow_trade"] = False
            out["action"] = "hold"
            out["executable_buy_candidate"] = False
            reasons = list(out.get("reasons") or [])
            reasons.append("section_11_risk_validation_failed")
            reasons.extend(f"risk:{f}" for f in (validation.get("failed") or []))
            out["reasons"] = reasons
    return out
