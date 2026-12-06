"""PRD §14 trading modes engine — Mode 1/2/3 + testing gates."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from spot_ta_bot.modules.trading_modes.config import (
    TESTING_REQUIREMENTS,
    TRADING_MODES,
    TradingModesConfig,
)
from spot_ta_bot.security import security_state

STATE_PATH = Path("/tmp/spot_ta_bot_trading_modes_state.json")


def _load_state() -> dict[str, Any]:
    if not STATE_PATH.exists():
        return {
            "paper_started_at": None,
            "paper_days_accumulated": 0.0,
            "simulated_trade_observations": 0,
            "last_boot_at": None,
            "live_was_enabled_at_boot": False,
        }
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "paper_started_at": None,
            "paper_days_accumulated": 0.0,
            "simulated_trade_observations": 0,
            "last_boot_at": None,
            "live_was_enabled_at_boot": False,
        }


def _save_state(state: dict[str, Any]) -> None:
    try:
        STATE_PATH.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except OSError:
        pass


class TradingModesEngine:
    """Resolves Mode 1/2/3, enforces live gates, tracks testing progress."""

    def __init__(self, cfg: TradingModesConfig | None = None) -> None:
        self.cfg = cfg or TradingModesConfig()
        self._state = _load_state()
        self._record_boot()

    def _record_boot(self) -> None:
        """Live must never auto-enable after restart — only env/legal gates count."""
        sec = security_state()
        self._state["last_boot_at"] = time.time()
        # Snapshot whether live was somehow requested; effective allow stays gated.
        self._state["live_was_enabled_at_boot"] = bool(sec.live_trading_enabled_flag)
        # Explicit: restart does not promote live. Effective allow recomputed from env.
        self._state["live_auto_enable_blocked"] = True
        _save_state(self._state)

    def catalog(self) -> dict[str, Any]:
        return {
            "ok": True,
            "modes": list(TRADING_MODES),
            "testing_requirements": list(TESTING_REQUIREMENTS),
            "config": self.cfg.as_dict(),
            "hard_rules": {
                "no_insample_optimization_report": True,
                "live_disabled_by_default": True,
                "never_auto_enable_live_after_restart": self.cfg.never_auto_enable_live_after_restart,
            },
        }

    def resolve_mode(self, requested: str | None) -> dict[str, Any]:
        """Map config trading_mode → Mode 1/2/3 with live gate."""
        raw = (requested or "simulation").strip().lower()
        sec = security_state()

        if raw in {"backtest", "historical", "historical_backtesting"}:
            return {
                "mode_id": "historical_backtesting",
                "mode": "1",
                "title": "Historical Backtesting",
                "execution": "backtest",
                "live_orders": False,
                "allowed": True,
                "reason": "mode_1_backtest",
            }

        if raw in {"paper", "simulation", "sim", "live_market_paper_trading"}:
            return {
                "mode_id": "live_market_paper_trading",
                "mode": "2",
                "title": "Live Market Paper Trading",
                "execution": "paper" if raw == "paper" else "simulation",
                "live_orders": False,
                "allowed": True,
                "reason": "mode_2_paper",
            }

        if raw == "live":
            # Mode 3 — never auto; require legal + explicit flags + stage unlock
            allowed = bool(sec.live_orders_allowed)
            return {
                "mode_id": "live_trading",
                "mode": "3",
                "title": "Live Trading",
                "execution": "live" if allowed else "simulation",
                "live_orders": allowed,
                "allowed": allowed,
                "reason": sec.reason if not allowed else "authorized",
                "gates": {
                    "live_trading_enabled_flag": sec.live_trading_enabled_flag,
                    "legal_requirements_verified": sec.legal_requirements_verified,
                    "live_orders_allowed": sec.live_orders_allowed,
                    "never_auto_enable_after_restart": True,
                    "auto_enable_blocked_this_boot": True,
                },
            }

        return {
            "mode_id": "live_market_paper_trading",
            "mode": "2",
            "title": "Live Market Paper Trading",
            "execution": "simulation",
            "live_orders": False,
            "allowed": True,
            "reason": "fallback_mode_2",
        }

    def ensure_paper_tracking(self, *, trading_mode: str) -> None:
        resolved = self.resolve_mode(trading_mode)
        if resolved["mode"] != "2":
            return
        if not self._state.get("paper_started_at"):
            self._state["paper_started_at"] = time.time()
            _save_state(self._state)

    def record_simulated_trades(self, n: int) -> None:
        if n <= 0:
            return
        self._state["simulated_trade_observations"] = int(
            self._state.get("simulated_trade_observations") or 0
        ) + int(n)
        _save_state(self._state)

    def paper_days_elapsed(self) -> float:
        started = self._state.get("paper_started_at")
        if not started:
            return 0.0
        return max(0.0, (time.time() - float(started)) / 86400.0)

    def testing_progress(
        self,
        *,
        last_backtest: dict[str, Any] | None = None,
        paper_fills: int = 0,
    ) -> dict[str, Any]:
        bt = last_backtest or {}
        months = float(bt.get("history_months") or 0.0)
        oos_ok = bool(bt.get("oos") or bt.get("out_of_sample"))
        wf_ok = bool(bt.get("walk_forward"))
        sim_trades = int(self._state.get("simulated_trade_observations") or 0) + int(
            bt.get("round_trips") or 0
        ) + int(paper_fills)
        paper_days = self.paper_days_elapsed()
        regimes = bt.get("stress_regimes_tested") or []
        anti_overfit = bool(bt.get("anti_overfit_ok", True)) and not bool(
            bt.get("reported_on_insample_only")
        )

        checks = [
            {
                "id": "historical_data_months",
                "met": months >= self.cfg.min_historical_months,
                "value": months,
                "target": f"{self.cfg.min_historical_months}-{self.cfg.target_historical_months}",
            },
            {
                "id": "out_of_sample_period",
                "met": oos_ok,
                "value": oos_ok,
                "target": True,
            },
            {
                "id": "walk_forward_testing",
                "met": wf_ok,
                "value": wf_ok,
                "target": True,
            },
            {
                "id": "simulated_trade_observations",
                "met": sim_trades >= self.cfg.target_simulated_trades,
                "value": sim_trades,
                "target": self.cfg.target_simulated_trades,
            },
            {
                "id": "paper_trading_days",
                "met": paper_days >= self.cfg.target_paper_days,
                "value": round(paper_days, 2),
                "target": self.cfg.target_paper_days,
            },
            {
                "id": "stress_regimes",
                "met": len(regimes) >= 3 or bool(bt.get("stress_suite_ok")),
                "value": regimes,
                "target": ["crash", "low_volume", "high_volatility"],
            },
            {
                "id": "no_in_sample_optimization_report",
                "met": anti_overfit,
                "value": anti_overfit,
                "target": True,
                "hard_rule": True,
            },
        ]
        return {
            "ok": True,
            "checks": checks,
            "all_met": all(c["met"] for c in checks),
            "paper_started_at": self._state.get("paper_started_at"),
            "live_boot_guard": {
                "never_auto_enable": True,
                "live_flag_at_boot": self._state.get("live_was_enabled_at_boot"),
                "effective_live_allowed": security_state().live_orders_allowed,
            },
        }

    def evaluate_live_gate(self) -> dict[str, Any]:
        sec = security_state()
        return {
            "mode": "3",
            "disabled_by_default": True,
            "live_trading_enabled_flag": sec.live_trading_enabled_flag,
            "legal_requirements_verified": sec.legal_requirements_verified,
            "live_orders_allowed": sec.live_orders_allowed,
            "reason": sec.reason,
            "never_auto_enable_after_restart": True,
            "requires_explicit_authorized_config_change": True,
            "requires_separate_legal_compliance_approval": True,
        }

    def snapshot(self, *, requested_mode: str, last_backtest: dict[str, Any] | None = None) -> dict[str, Any]:
        resolved = self.resolve_mode(requested_mode)
        self.ensure_paper_tracking(trading_mode=requested_mode)
        return {
            "ok": True,
            "resolved": resolved,
            "live_gate": self.evaluate_live_gate(),
            "testing": self.testing_progress(last_backtest=last_backtest),
            "catalog": {"modes": list(TRADING_MODES)},
        }
