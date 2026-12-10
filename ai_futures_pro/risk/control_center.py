"""Step 7.5 — Risk Control Center + Emergency Control Center.

Admin-tunable risk limits. Emergency Pause blocks new entries only —
existing position protective orders are never cancelled by pause.
"""

from __future__ import annotations

import json
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any


RISK_CONTROL_FIELDS = (
    "maximum_risk_per_trade",
    "maximum_daily_loss",
    "maximum_open_positions",
    "maximum_concurrent_exposure",
    "maximum_leverage",
    "maximum_spread",
    "maximum_slippage",
    "maximum_consecutive_losses",
    "daily_trading_limit",
    "emergency_stop",
)

DEFAULT_LIMITS: dict[str, Any] = {
    # Step 8.5 — $300 conservative starting profile
    "maximum_risk_per_trade_pct": 0.5,
    "maximum_daily_loss_pct": 2.0,
    "maximum_open_positions": 3,  # match scan board MAX_TRADE_CANDIDATES (3)
    "maximum_concurrent_exposure_pct": 40.0,  # % of capital in used margin
    "maximum_leverage": 3.0,
    "maximum_spread_bps": 8.0,
    "maximum_slippage_bps": 15.0,
    "maximum_consecutive_losses": 3,
    "daily_trading_limit": 10,
    "emergency_stop": False,
}

DEFAULT_EMERGENCY: dict[str, Any] = {
    "bot_trading": "enabled",  # enabled | disabled
    "new_order_placement": "active",  # active | paused
    "existing_position_protection": "always_protected",
    "emergency_close": "admin_controlled",
    "emergency_pause": False,
    "note": (
        "Emergency Pause নতুন Entry বন্ধ করবে; "
        "বিদ্যমান Position-এর Protective Orders অকারণে বাতিল করবে না"
    ),
}


def _f(v: Any, default: float) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _i(v: Any, default: int) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


class RiskControlCenter:
    name = "risk_control_center_v1"

    def __init__(
        self,
        data_dir: Path | None = None,
        *,
        defaults: dict[str, Any] | None = None,
    ):
        self.data_dir = Path(data_dir) if data_dir else Path(".")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "risk_controls.json"
        self._lock = threading.RLock()
        self.limits: dict[str, Any] = dict(DEFAULT_LIMITS)
        if defaults:
            self.limits.update({k: defaults[k] for k in defaults if k in self.limits or k in DEFAULT_LIMITS})
            # map settings aliases
            if "risk_per_trade_pct" in defaults:
                self.limits["maximum_risk_per_trade_pct"] = float(
                    defaults["risk_per_trade_pct"]
                )
            if "max_daily_loss_pct" in defaults:
                self.limits["maximum_daily_loss_pct"] = float(
                    defaults["max_daily_loss_pct"]
                )
            if "position_leverage" in defaults:
                self.limits["maximum_leverage"] = float(defaults["position_leverage"])
        self.emergency: dict[str, Any] = deepcopy(DEFAULT_EMERGENCY)
        self.consecutive_losses: int = 0
        self.daily_trades: int = 0
        self.daily_trades_day: str | None = None  # UTC date YYYY-MM-DD
        self._recorded_trade_keys: set[str] = set()
        self._load_or_seed()

    def _today(self) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime())

    def _roll_day(self) -> None:
        today = self._today()
        if self.daily_trades_day != today:
            self.daily_trades_day = today
            self.daily_trades = 0

    def _load_or_seed(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        lim = raw.get("limits") or {}
                        if isinstance(lim, dict):
                            self.limits.update(lim)
                        em = raw.get("emergency") or {}
                        if isinstance(em, dict):
                            self.emergency.update(em)
                        self.consecutive_losses = _i(
                            raw.get("consecutive_losses"), self.consecutive_losses
                        )
                        self.daily_trades = _i(raw.get("daily_trades"), 0)
                        self.daily_trades_day = raw.get("daily_trades_day")
                        self._roll_day()
                        return
                except (OSError, json.JSONDecodeError, TypeError):
                    pass
            self._persist()

    def _persist(self) -> None:
        payload = {
            "engine": self.name,
            "step": "7.5",
            "updated_at": time.time(),
            "limits": deepcopy(self.limits),
            "emergency": deepcopy(self.emergency),
            "consecutive_losses": self.consecutive_losses,
            "daily_trades": self.daily_trades,
            "daily_trades_day": self.daily_trades_day or self._today(),
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        tmp.replace(self.path)

    def update_limits(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if patch.get("reset_runtime_counters"):
                self.consecutive_losses = 0
                self.daily_trades = 0
                self.daily_trades_day = self._today()
                self._recorded_trade_keys.clear()
            allowed = {
                "maximum_risk_per_trade_pct": lambda v: max(0.05, min(5.0, _f(v, 0.5))),
                "maximum_daily_loss_pct": lambda v: max(0.1, min(20.0, _f(v, 2.0))),
                "maximum_open_positions": lambda v: max(1, min(20, _i(v, 3))),
                "maximum_concurrent_exposure_pct": lambda v: max(
                    5.0, min(100.0, _f(v, 50.0))
                ),
                "maximum_leverage": lambda v: max(1.0, min(20.0, _f(v, 5.0))),
                "maximum_spread_bps": lambda v: max(0.1, min(100.0, _f(v, 8.0))),
                "maximum_slippage_bps": lambda v: max(0.1, min(200.0, _f(v, 15.0))),
                "maximum_consecutive_losses": lambda v: max(1, min(20, _i(v, 3))),
                "daily_trading_limit": lambda v: max(0, min(100, _i(v, 10))),
                "emergency_stop": lambda v: bool(v),
            }
            changed = {}
            if patch.get("reset_runtime_counters"):
                changed["reset_runtime_counters"] = True
                changed["consecutive_losses"] = 0
                changed["daily_trades"] = 0
            for k, coerce in allowed.items():
                if k in patch and patch[k] is not None:
                    self.limits[k] = coerce(patch[k])
                    changed[k] = self.limits[k]
            self._persist()
            return {
                "ok": True,
                "changed": changed,
                "limits": deepcopy(self.limits),
                "runtime": {
                    "consecutive_losses": self.consecutive_losses,
                    "daily_trades": self.daily_trades,
                    "daily_trades_day": self.daily_trades_day,
                },
            }

    def set_bot_trading(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self.emergency["bot_trading"] = "enabled" if enabled else "disabled"
            if not enabled:
                # Disabling bot trading also implies pause new orders
                self.emergency["new_order_placement"] = "paused"
                self.emergency["emergency_pause"] = True
            else:
                # Re-enable trading; clear pause unless emergency_stop still on
                if not self.limits.get("emergency_stop"):
                    self.emergency["new_order_placement"] = "active"
                    self.emergency["emergency_pause"] = False
            self._persist()
            return self.emergency_snapshot()

    def set_emergency_pause(self, paused: bool) -> dict[str, Any]:
        """Pause/resume new entries only — never cancels protective orders."""
        with self._lock:
            self.emergency["emergency_pause"] = bool(paused)
            self.emergency["new_order_placement"] = "paused" if paused else "active"
            # Explicit: protective orders untouched
            self.emergency["existing_position_protection"] = "always_protected"
            self.emergency["protective_orders_cancelled_by_pause"] = False
            self._persist()
            return {
                "ok": True,
                "emergency_pause": self.emergency["emergency_pause"],
                "new_order_placement": self.emergency["new_order_placement"],
                "existing_position_protection": "always_protected",
                "protective_orders_cancelled": False,
                "note": self.emergency.get("note"),
                "emergency": deepcopy(self.emergency),
            }

    def set_emergency_stop(self, active: bool) -> dict[str, Any]:
        with self._lock:
            self.limits["emergency_stop"] = bool(active)
            if active:
                self.emergency["bot_trading"] = "disabled"
                self.emergency["new_order_placement"] = "paused"
                self.emergency["emergency_pause"] = True
            self.emergency["existing_position_protection"] = "always_protected"
            self.emergency["protective_orders_cancelled_by_stop"] = False
            self._persist()
            return {
                "ok": True,
                "emergency_stop": self.limits["emergency_stop"],
                "protective_orders_cancelled": False,
                "emergency": deepcopy(self.emergency),
                "limits": deepcopy(self.limits),
            }

    def record_trade_result(
        self,
        *,
        win: bool,
        trade_key: str | None = None,
        realized_pnl: float | None = None,
        min_meaningful_pnl: float = 0.25,
        close_reason: str | None = None,
    ) -> None:
        """Count a real closed trade once.

        Unknown / dust / reconcile / score-fade closes must NOT inflate the
        consecutive-loss or daily-trade gates (that permanently blocked place).
        """
        ignore_reasons = {
            "exchange_flat_reconcile",
            "score_below_hold",
            "signal_flipped_against",
            "score_exit",
            "entry_grace_hold",
            "ghost",
            "reconcile",
        }
        reason_l = str(close_reason or "").lower()
        if any(tok in reason_l for tok in ignore_reasons):
            return
        with self._lock:
            self._roll_day()
            if self.daily_trades_day:
                day_prefix = self.daily_trades_day
            else:
                day_prefix = self._today()
            key = f"{day_prefix}:{trade_key or f'anon:{time.time_ns()}'}"
            if key in self._recorded_trade_keys:
                return
            # Known PnL required — None was incorrectly treated as meaningful
            # and inflated consecutive_losses / daily_trades forever.
            if realized_pnl is None:
                return
            try:
                pnl = float(realized_pnl)
            except (TypeError, ValueError):
                return
            if abs(pnl) < float(min_meaningful_pnl):
                # Dust / flap close — ignore for streak + daily limit
                return
            self._recorded_trade_keys.add(key)
            self.daily_trades += 1
            if win or pnl > 0:
                self.consecutive_losses = 0
            else:
                self.consecutive_losses += 1
            self._persist()

    def heal_runtime_counters(
        self,
        *,
        today_meaningful_closes: list[dict[str, Any]] | None = None,
        force_clear_if_over_limit: bool = True,
    ) -> dict[str, Any]:
        """Recompute or clear inflated runtime counters from real closes.

        If today_meaningful_closes is provided, counters are rebuilt from it.
        Otherwise, when already over daily/loss limits, clear so a valid
        pullback signal can place again (limits themselves stay unchanged).
        """
        with self._lock:
            self._roll_day()
            before = {
                "consecutive_losses": self.consecutive_losses,
                "daily_trades": self.daily_trades,
                "daily_trades_day": self.daily_trades_day,
            }
            rows = list(today_meaningful_closes or [])
            if rows:
                self._recorded_trade_keys.clear()
                self.daily_trades = 0
                self.consecutive_losses = 0
                day = self.daily_trades_day or self._today()
                for i, row in enumerate(rows):
                    try:
                        pnl = float(row.get("realized_pnl"))
                    except (TypeError, ValueError):
                        continue
                    if abs(pnl) < 0.25:
                        continue
                    key = f"{day}:heal:{row.get('trade_key') or row.get('id') or i}"
                    self._recorded_trade_keys.add(key)
                    self.daily_trades += 1
                    if pnl > 0:
                        self.consecutive_losses = 0
                    else:
                        self.consecutive_losses += 1
                self._persist()
                return {
                    "ok": True,
                    "healed": True,
                    "mode": "recompute_from_history",
                    "before": before,
                    "after": {
                        "consecutive_losses": self.consecutive_losses,
                        "daily_trades": self.daily_trades,
                        "daily_trades_day": self.daily_trades_day,
                    },
                }
            over = self.daily_trades >= _i(
                self.limits.get("daily_trading_limit"), 10
            ) or self.consecutive_losses >= _i(
                self.limits.get("maximum_consecutive_losses"), 3
            )
            if force_clear_if_over_limit and over:
                self.consecutive_losses = 0
                self.daily_trades = 0
                self.daily_trades_day = self._today()
                self._recorded_trade_keys.clear()
                self._persist()
                return {
                    "ok": True,
                    "healed": True,
                    "mode": "clear_over_limit_inflation",
                    "before": before,
                    "after": {
                        "consecutive_losses": 0,
                        "daily_trades": 0,
                        "daily_trades_day": self.daily_trades_day,
                    },
                    "note": "Inflated counters cleared so signal+pullback can place; limits unchanged",
                }
            return {
                "ok": True,
                "healed": False,
                "mode": "noop",
                "before": before,
                "after": before,
            }

    def reset_runtime_counters(self) -> dict[str, Any]:
        """Clear inflated daily/loss counters (does not change limits)."""
        with self._lock:
            self.consecutive_losses = 0
            self.daily_trades = 0
            self.daily_trades_day = self._today()
            self._recorded_trade_keys.clear()
            self._persist()
            return {
                "ok": True,
                "consecutive_losses": 0,
                "daily_trades": 0,
                "daily_trades_day": self.daily_trades_day,
            }

    def new_entries_allowed(self) -> dict[str, Any]:
        with self._lock:
            self._roll_day()
            reasons: list[str] = []
            if self.limits.get("emergency_stop"):
                reasons.append("emergency_stop")
            if self.emergency.get("bot_trading") == "disabled":
                reasons.append("bot_trading_disabled")
            if self.emergency.get("emergency_pause") or self.emergency.get(
                "new_order_placement"
            ) == "paused":
                reasons.append("emergency_pause_new_entries")
            if self.daily_trades >= _i(self.limits.get("daily_trading_limit"), 10):
                reasons.append("daily_trading_limit")
            if self.consecutive_losses >= _i(
                self.limits.get("maximum_consecutive_losses"), 3
            ):
                reasons.append("maximum_consecutive_losses")
            return {
                "allowed": not reasons,
                "reasons": reasons,
                "protective_orders_cancelled": False,
                "existing_position_protection": "always_protected",
            }

    def pretrade_gate(
        self,
        *,
        open_positions: int,
        used_margin: float,
        capital: float,
        leverage: float,
        spread_bps: float | None = None,
        slippage_bps: float | None = None,
        equity: float | None = None,
        start_equity: float | None = None,
    ) -> dict[str, Any]:
        """Evaluate all Risk Control Center limits before a new entry."""
        from ai_futures_pro.risk.gates import daily_loss_ok

        with self._lock:
            self._roll_day()
            checks: dict[str, Any] = {}
            entry_gate = self.new_entries_allowed()
            checks["new_entries"] = entry_gate
            ok = bool(entry_gate.get("allowed"))

            max_pos = _i(self.limits.get("maximum_open_positions"), 3)
            checks["maximum_open_positions"] = {
                "ok": open_positions < max_pos,
                "current": open_positions,
                "limit": max_pos,
            }
            if open_positions >= max_pos:
                ok = False

            max_exp = _f(self.limits.get("maximum_concurrent_exposure_pct"), 50.0)
            exp_pct = (used_margin / capital * 100.0) if capital > 0 else 100.0
            checks["maximum_concurrent_exposure"] = {
                "ok": exp_pct < max_exp,
                "current_pct": round(exp_pct, 3),
                "limit_pct": max_exp,
            }
            if exp_pct >= max_exp:
                ok = False

            max_lev = _f(self.limits.get("maximum_leverage"), 5.0)
            checks["maximum_leverage"] = {
                "ok": float(leverage) <= max_lev + 1e-9,
                "current": leverage,
                "limit": max_lev,
            }
            if float(leverage) > max_lev + 1e-9:
                ok = False

            if spread_bps is not None:
                max_sp = _f(self.limits.get("maximum_spread_bps"), 8.0)
                checks["maximum_spread"] = {
                    "ok": float(spread_bps) <= max_sp,
                    "current_bps": spread_bps,
                    "limit_bps": max_sp,
                }
                if float(spread_bps) > max_sp:
                    ok = False
            else:
                checks["maximum_spread"] = {"ok": True, "skipped": True}

            if slippage_bps is not None:
                max_sl = _f(self.limits.get("maximum_slippage_bps"), 15.0)
                checks["maximum_slippage"] = {
                    "ok": float(slippage_bps) <= max_sl,
                    "current_bps": slippage_bps,
                    "limit_bps": max_sl,
                }
                if float(slippage_bps) > max_sl:
                    ok = False
            else:
                checks["maximum_slippage"] = {"ok": True, "skipped": True}

            eq = float(equity if equity is not None else capital)
            start = float(start_equity if start_equity is not None else capital)
            daily_ok = daily_loss_ok(
                eq, start, _f(self.limits.get("maximum_daily_loss_pct"), 2.0)
            )
            checks["maximum_daily_loss"] = {
                "ok": daily_ok,
                "limit_pct": self.limits.get("maximum_daily_loss_pct"),
            }
            if not daily_ok:
                ok = False

            checks["maximum_risk_per_trade"] = {
                "ok": True,
                "limit_pct": self.limits.get("maximum_risk_per_trade_pct"),
                "note": "enforced via RiskEngine sizing",
            }
            checks["daily_trading_limit"] = {
                "ok": self.daily_trades
                < _i(self.limits.get("daily_trading_limit"), 10),
                "current": self.daily_trades,
                "limit": self.limits.get("daily_trading_limit"),
            }
            checks["maximum_consecutive_losses"] = {
                "ok": self.consecutive_losses
                < _i(self.limits.get("maximum_consecutive_losses"), 3),
                "current": self.consecutive_losses,
                "limit": self.limits.get("maximum_consecutive_losses"),
            }
            checks["emergency_stop"] = {
                "ok": not bool(self.limits.get("emergency_stop")),
                "active": bool(self.limits.get("emergency_stop")),
            }

            return {
                "ok": ok,
                "checks": checks,
                "protective_orders_cancelled": False,
                "existing_position_protection": "always_protected",
                "step": "7.5",
            }

    def emergency_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "bot_trading": self.emergency.get("bot_trading"),
                "bot_trading_label": (
                    "Enabled"
                    if self.emergency.get("bot_trading") == "enabled"
                    else "Disabled"
                ),
                "new_order_placement": self.emergency.get("new_order_placement"),
                "new_order_placement_label": (
                    "Can Pause"
                    if self.emergency.get("new_order_placement") == "paused"
                    or self.emergency.get("emergency_pause")
                    else "Active (Can Pause)"
                ),
                "existing_position_protection": "Always Protected",
                "emergency_close": "Admin Controlled",
                "emergency_pause": bool(self.emergency.get("emergency_pause")),
                "protective_orders_cancelled_by_pause": False,
                "note": self.emergency.get("note"),
            }

    def limits_table(self) -> list[dict[str, Any]]:
        with self._lock:
            lim = self.limits
            return [
                {
                    "key": "maximum_risk_per_trade",
                    "label": "Maximum Risk Per Trade",
                    "value": lim.get("maximum_risk_per_trade_pct"),
                    "unit": "%",
                },
                {
                    "key": "maximum_daily_loss",
                    "label": "Maximum Daily Loss",
                    "value": lim.get("maximum_daily_loss_pct"),
                    "unit": "%",
                },
                {
                    "key": "maximum_open_positions",
                    "label": "Maximum Open Positions",
                    "value": lim.get("maximum_open_positions"),
                    "unit": "count",
                },
                {
                    "key": "maximum_concurrent_exposure",
                    "label": "Maximum Concurrent Exposure",
                    "value": lim.get("maximum_concurrent_exposure_pct"),
                    "unit": "% capital margin",
                },
                {
                    "key": "maximum_leverage",
                    "label": "Maximum Leverage",
                    "value": lim.get("maximum_leverage"),
                    "unit": "x",
                },
                {
                    "key": "maximum_spread",
                    "label": "Maximum Spread",
                    "value": lim.get("maximum_spread_bps"),
                    "unit": "bps",
                },
                {
                    "key": "maximum_slippage",
                    "label": "Maximum Slippage",
                    "value": lim.get("maximum_slippage_bps"),
                    "unit": "bps",
                },
                {
                    "key": "maximum_consecutive_losses",
                    "label": "Maximum Consecutive Losses",
                    "value": lim.get("maximum_consecutive_losses"),
                    "unit": "count",
                },
                {
                    "key": "daily_trading_limit",
                    "label": "Daily Trading Limit",
                    "value": lim.get("daily_trading_limit"),
                    "unit": "trades/day",
                },
                {
                    "key": "emergency_stop",
                    "label": "Emergency Stop",
                    "value": bool(lim.get("emergency_stop")),
                    "unit": "flag",
                },
            ]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._roll_day()
            entry = self.new_entries_allowed()
            return {
                "ok": True,
                "phase": 7,
                "step": "7.5",
                "engine": self.name,
                "product": "AI Expert Futures Trading System",
                "fields": list(RISK_CONTROL_FIELDS),
                "limits": deepcopy(self.limits),
                "limits_table": self.limits_table(),
                "emergency_control_center": self.emergency_snapshot(),
                "runtime": {
                    "consecutive_losses": self.consecutive_losses,
                    "daily_trades": self.daily_trades,
                    "daily_trades_day": self.daily_trades_day or self._today(),
                    "new_entries": entry,
                },
                "note": (
                    "Risk Control Center — Emergency Pause blocks new entries only; "
                    "protective orders stay in force"
                ),
                "hidden_from_admin": False,
                "rule": "emergency_pause_never_cancels_protective_orders",
            }
