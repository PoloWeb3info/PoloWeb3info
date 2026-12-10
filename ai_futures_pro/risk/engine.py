"""Risk Engine — Step 6.1 position sizing + daily loss gate."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.risk.gates import daily_loss_ok
from ai_futures_pro.risk.position_sizing import (
    DEFAULT_RISK_PER_TRADE_PCT,
    risk_table_for_capital,
    size_from_stop,
)


class RiskEngine:
    name = "risk_engine"

    def __init__(
        self,
        *,
        capital: float,
        max_daily_loss_pct: float = 2.0,
        risk_per_trade_pct: float = DEFAULT_RISK_PER_TRADE_PCT,
        max_risk_per_trade_pct: float | None = None,
        leverage: float = 5.0,
        max_notional_usdt: float | None = None,
    ):
        self.capital = capital
        self.start_equity = capital
        self.max_daily_loss_pct = max_daily_loss_pct
        # Prefer risk_per_trade_pct; keep max_risk_per_trade_pct alias for callers
        self.risk_per_trade_pct = float(
            risk_per_trade_pct
            if max_risk_per_trade_pct is None
            else max_risk_per_trade_pct
        )
        self.max_risk_per_trade_pct = self.risk_per_trade_pct
        self.leverage = max(1.0, float(leverage))
        self.max_notional_usdt = max_notional_usdt

    def daily_ok(self, equity: float | None = None) -> bool:
        return daily_loss_ok(
            equity if equity is not None else self.capital,
            self.start_equity,
            self.max_daily_loss_pct,
        )

    def risk_schedule(self) -> dict[str, Any]:
        return {
            "step": "6.1",
            "capital": self.capital,
            "selected_risk_per_trade_pct": self.risk_per_trade_pct,
            "selected_dollar_risk": round(
                self.capital * self.risk_per_trade_pct / 100.0, 4
            ),
            "table": risk_table_for_capital(self.capital),
            "leverage_default": self.leverage,
            "leverage_increases_risk": False,
            "paper_default_pct": DEFAULT_RISK_PER_TRADE_PCT,
        }

    def size_notional(
        self,
        entry: float,
        stop: float,
        *,
        risk_size_mult: float = 1.0,
        leverage: float | None = None,
    ) -> dict[str, Any]:
        sizing = size_from_stop(
            capital=self.capital,
            entry=entry,
            stop=stop,
            risk_per_trade_pct=self.risk_per_trade_pct,
            risk_size_mult=risk_size_mult,
            leverage=self.leverage if leverage is None else leverage,
            max_notional_usdt=self.max_notional_usdt,
        )
        sizing["daily_ok"] = self.daily_ok()
        if not sizing.get("ok"):
            return sizing
        if not sizing.get("daily_ok"):
            sizing["ok"] = False
            sizing["error"] = "daily_loss_gate"
        return sizing

    def evaluate_plan(
        self,
        side: str,
        entry: float,
        stop: float,
        tps: list[dict],
        *,
        risk_class: str | None = None,
        risk_size_mult: float = 1.0,
        leverage: float | None = None,
        report: dict[str, Any] | None = None,
        dynamic_rr: dict[str, Any] | None = None,
        atr: float | None = None,
    ) -> dict[str, Any]:
        sizing = self.size_notional(
            entry, stop, risk_size_mult=risk_size_mult, leverage=leverage
        )
        # Upgrade 3 — Dynamic RR (Net after fees/funding/slippage), not ATR TP alone
        from ai_futures_pro.engine.dynamic_rr import (
            MIN_GROSS_RR,
            MIN_NET_RR,
            run_dynamic_rr_engine,
        )

        notion = None
        if isinstance(sizing, dict):
            notion = sizing.get("notional") or sizing.get("notional_usdt")
        drr = dynamic_rr
        if not isinstance(drr, dict) or drr.get("engine") != "dynamic_rr_engine_v1":
            drr = run_dynamic_rr_engine(
                side=side,
                entry=float(entry),
                stop=float(stop),
                take_profits=list(tps or []),
                report=report,
                notional=float(notion) if notion else None,
                atr=atr,
                adjust_tp_to_meet_net=True,
            )
        gross = drr.get("gross_rr")
        net = drr.get("net_rr")
        # Legacy field stays gross for compatibility; gate on both
        min_rr = MIN_GROSS_RR
        min_net = MIN_NET_RR
        rr_ok = bool(
            (gross or 0) >= min_rr
            and (net or 0) >= min_net
            and drr.get("ok", False)
        )
        return {
            "side": side,
            "step": "6.1",
            "sizing": sizing,
            "position_sizing": sizing,
            "reward_risk_tp1": round(float(gross), 3) if gross is not None else None,
            "reward_risk_tp1_net": round(float(net), 3) if net is not None else None,
            "dynamic_rr": drr,
            "risk_class": risk_class or "standard",
            "risk_size_mult": risk_size_mult,
            "risk_per_trade_pct": self.risk_per_trade_pct,
            "min_rr": min_rr,
            "min_net_rr": min_net,
            "leverage_increases_risk": False,
            "allowed": bool(
                sizing.get("ok") and sizing.get("daily_ok") and rr_ok
            ),
            "risk_schedule": self.risk_schedule(),
            "rule": "gate_on_net_rr_not_gross_atr_multiple_alone",
        }
