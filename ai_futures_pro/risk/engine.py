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
    ) -> dict[str, Any]:
        sizing = self.size_notional(
            entry, stop, risk_size_mult=risk_size_mult, leverage=leverage
        )
        rr = None
        if tps and abs(entry - stop) > 0:
            tp1 = float(tps[0].get("price") or entry)
            rr = abs(tp1 - entry) / abs(entry - stop)
        # Counter-trend elevated: allow only with stricter RR and reduced size
        min_rr = 1.8 if risk_class == "counter_trend_elevated" else 1.2
        return {
            "side": side,
            "step": "6.1",
            "sizing": sizing,
            "position_sizing": sizing,
            "reward_risk_tp1": round(rr, 3) if rr is not None else None,
            "risk_class": risk_class or "standard",
            "risk_size_mult": risk_size_mult,
            "risk_per_trade_pct": self.risk_per_trade_pct,
            "min_rr": min_rr,
            "leverage_increases_risk": False,
            "allowed": bool(
                sizing.get("ok") and sizing.get("daily_ok") and (rr or 0) >= min_rr
            ),
            "risk_schedule": self.risk_schedule(),
        }
