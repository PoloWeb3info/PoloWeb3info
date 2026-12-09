"""Risk Engine — position risk calculation + daily loss gate."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.risk.gates import daily_loss_ok


class RiskEngine:
    name = "risk_engine"

    def __init__(
        self,
        *,
        capital: float,
        max_daily_loss_pct: float = 2.0,
        max_risk_per_trade_pct: float = 1.0,
        max_notional_usdt: float = 50.0,
    ):
        self.capital = capital
        self.start_equity = capital
        self.max_daily_loss_pct = max_daily_loss_pct
        self.max_risk_per_trade_pct = max_risk_per_trade_pct
        self.max_notional_usdt = max_notional_usdt

    def daily_ok(self, equity: float | None = None) -> bool:
        return daily_loss_ok(
            equity if equity is not None else self.capital,
            self.start_equity,
            self.max_daily_loss_pct,
        )

    def size_notional(
        self,
        entry: float,
        stop: float,
        *,
        risk_size_mult: float = 1.0,
    ) -> dict[str, Any]:
        mult = max(0.0, min(1.0, float(risk_size_mult)))
        risk_budget = self.capital * (self.max_risk_per_trade_pct / 100.0) * mult
        stop_dist = abs(entry - stop)
        if stop_dist <= 0 or entry <= 0:
            return {"ok": False, "error": "bad_stop", "notional": 0.0}
        if mult <= 0:
            return {
                "ok": False,
                "error": "risk_size_mult_zero",
                "notional": 0.0,
                "risk_size_mult": mult,
            }
        qty = risk_budget / stop_dist
        notional = min(qty * entry, self.max_notional_usdt * mult, self.capital * 0.25 * mult)
        return {
            "ok": True,
            "notional": round(notional, 4),
            "qty": round(notional / entry, 8),
            "risk_usdt": round(risk_budget, 4),
            "stop_distance": round(stop_dist, 8),
            "risk_size_mult": mult,
            "daily_ok": self.daily_ok(),
        }

    def evaluate_plan(
        self,
        side: str,
        entry: float,
        stop: float,
        tps: list[dict],
        *,
        risk_class: str | None = None,
        risk_size_mult: float = 1.0,
    ) -> dict[str, Any]:
        sizing = self.size_notional(entry, stop, risk_size_mult=risk_size_mult)
        rr = None
        if tps and abs(entry - stop) > 0:
            tp1 = float(tps[0].get("price") or entry)
            rr = abs(tp1 - entry) / abs(entry - stop)
        # Counter-trend elevated: allow only with stricter RR and reduced size
        min_rr = 1.8 if risk_class == "counter_trend_elevated" else 1.2
        return {
            "side": side,
            "sizing": sizing,
            "reward_risk_tp1": round(rr, 3) if rr is not None else None,
            "risk_class": risk_class or "standard",
            "risk_size_mult": risk_size_mult,
            "min_rr": min_rr,
            "allowed": bool(
                sizing.get("ok") and sizing.get("daily_ok") and (rr or 0) >= min_rr
            ),
        }
