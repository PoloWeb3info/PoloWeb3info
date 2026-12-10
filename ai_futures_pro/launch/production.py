"""Step 8.5 — Production Launch.

Preferred launch sequence:
1. Development — live order disabled; analysis & dashboard
2. Backtesting — historical performance & strategy validation
3. Paper Trading — multi-week observation, sample size, varied conditions
4. Live Pilot — low risk, minimum approved position size (requires yes)
5. Production — after approval; scale only if performance & risk OK

$300 conservative starting configuration — proposed initial limits,
not a profit guarantee. Correlated coins share combined risk.
Daily loss limit hit → new trades blocked. Live trading initially disabled.
"""

from __future__ import annotations

import json
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any


LAUNCH_STAGES = (
    "development",
    "backtesting",
    "paper_trading",
    "live_pilot",
    "production",
)

STAGE_META: dict[str, dict[str, Any]] = {
    "development": {
        "order": 1,
        "label": "Development",
        "live_orders": False,
        "description": "Live Order Disabled · Analysis ও Dashboard তৈরি",
    },
    "backtesting": {
        "order": 2,
        "label": "Backtesting",
        "live_orders": False,
        "description": "Historical Performance ও Strategy Validation",
    },
    "paper_trading": {
        "order": 3,
        "label": "Paper Trading",
        "live_orders": False,
        "description": (
            "অন্তত কয়েক সপ্তাহের পর্যবেক্ষণ, পর্যাপ্ত Trade Sample "
            "এবং বিভিন্ন Market Condition পরীক্ষা"
        ),
    },
    "live_pilot": {
        "order": 4,
        "label": "Live Pilot",
        "live_orders": True,
        "description": "Low Risk · সর্বনিম্ন অনুমোদিত Position Size দিয়ে শুরু",
        "requires_user_yes": True,
    },
    "production": {
        "order": 5,
        "label": "Production",
        "live_orders": True,
        "description": "After Approval · Performance ও Risk Limit ঠিক থাকলে ধাপে ধাপে Scale",
        "requires_user_yes": True,
    },
}

# Proposed initial limits for $300 — not a profit guarantee
CONSERVATIVE_300: dict[str, Any] = {
    "total_capital_usdt": 300.0,
    "risk_per_trade_pct": 0.5,
    "maximum_risk_per_trade_usdt": 1.50,  # 0.5% of 300
    "maximum_daily_loss_pct": 2.0,
    "maximum_daily_loss_usdt": 6.0,  # 2% of 300
    "maximum_open_positions": 2,
    "maximum_leverage": 3.0,
    "maximum_coins_watched": 50,
    "simultaneous_active_strategies_min": 2,
    "simultaneous_active_strategies_max": 3,
    "trading_mode": "selective",
    "martingale": False,
    "unlimited_averaging": False,
    "live_trading_initially": False,
    "profitability_promised": False,
    "note": (
        "Proposed initial limits for $300 — not a profit guarantee. "
        "Correlated coins share combined risk. "
        "Daily loss limit hit blocks new trades."
    ),
}

# Simple correlation families for combined risk (base asset / theme)
CORRELATION_FAMILIES: dict[str, str] = {
    "BTC": "btc_beta",
    "ETH": "eth_beta",
    "BNB": "bnb_beta",
    "SOL": "sol_beta",
    "XRP": "alt_l1",
    "ADA": "alt_l1",
    "AVAX": "alt_l1",
    "DOT": "alt_l1",
    "LINK": "defi",
    "UNI": "defi",
    "AAVE": "defi",
    "DOGE": "meme",
    "SHIB": "meme",
    "PEPE": "meme",
    "WIF": "meme",
}


def correlation_family(symbol: str) -> str:
    sym = (symbol or "").upper().replace("USDT", "").replace("PERP", "")
    for prefix, fam in CORRELATION_FAMILIES.items():
        if sym.startswith(prefix):
            return fam
    return f"solo:{sym or 'unknown'}"


class ProductionLaunch:
    """Launch sequence controller + $300 conservative risk profile."""

    name = "production_launch_v1"
    __test__ = False

    def __init__(
        self,
        data_dir: Path | None = None,
        *,
        paper_mode: bool = True,
        trading_enabled: bool = False,
        live_armed: bool = False,
        user_live_yes: bool = False,
    ):
        self.data_dir = Path(data_dir) if data_dir else Path(".")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "production_launch.json"
        self.paper_mode = bool(paper_mode)
        self.trading_enabled = bool(trading_enabled)
        self.live_armed = bool(live_armed)
        self.user_live_yes = bool(user_live_yes)
        self._lock = threading.RLock()
        self._state: dict[str, Any] = {
            "stage": "paper_trading",  # greenfield is past dev/backtest tooling
            "completed": ["development", "backtesting"],
            "approvals": {},
            "applied_profile": "conservative_300",
            "risk_profile_seeded": False,
            "live_trading_enabled": False,
            "updated_at": None,
            "events": [],
        }
        self._load()
        # Restore persisted user yes (explicit approval)
        if (self._state.get("approvals") or {}).get("user_live_yes"):
            self.user_live_yes = True
        # Hard rule: live initially disabled unless permitted
        if not self._live_permitted():
            self._state["live_trading_enabled"] = False
            if self._state.get("stage") in {"live_pilot", "production"}:
                # Without yes, fall back to paper_trading
                self._state["stage"] = "paper_trading"

    def _load(self) -> None:
        if not self.path.exists():
            self._persist()
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(raw, dict):
            self._state.update({k: raw[k] for k in raw if k in self._state or k in {
                "stage", "completed", "approvals", "applied_profile",
                "risk_profile_seeded", "live_trading_enabled", "updated_at", "events",
            }})
            if self._state.get("stage") not in LAUNCH_STAGES:
                self._state["stage"] = "paper_trading"

    def _persist(self) -> None:
        self._state["updated_at"] = time.time()
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(self._state, indent=2, sort_keys=True, default=str) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)

    def _note(self, kind: str, **extra: Any) -> None:
        self._state.setdefault("events", []).append(
            {"ts": time.time(), "kind": kind, **extra}
        )
        self._state["events"] = self._state["events"][-100:]

    def set_user_live_yes(self, yes: bool = True, *, actor: str = "admin") -> dict[str, Any]:
        with self._lock:
            self.user_live_yes = bool(yes)
            self._state.setdefault("approvals", {})["user_live_yes"] = bool(yes)
            self._state["approvals"]["user_live_yes_at"] = time.time()
            self._state["approvals"]["user_live_yes_actor"] = actor
            self._note("user_live_yes", yes=bool(yes), actor=actor)
            if not self._live_permitted():
                self._state["live_trading_enabled"] = False
            self._persist()
            return {
                "ok": True,
                "user_live_yes": self.user_live_yes,
                "live_permitted": self._live_permitted(),
            }

    def _live_permitted(self) -> bool:
        approved = self.user_live_yes or bool(
            (self._state.get("approvals") or {}).get("user_live_yes")
        )
        return (
            bool(approved)
            and self.live_armed
            and self.trading_enabled
            and not self.paper_mode
        )

    @property
    def stage(self) -> str:
        with self._lock:
            return str(self._state.get("stage") or "paper_trading")

    def conservative_config(self, *, capital: float | None = None) -> dict[str, Any]:
        cfg = deepcopy(CONSERVATIVE_300)
        cap = float(capital if capital is not None else cfg["total_capital_usdt"])
        cfg["total_capital_usdt"] = cap
        cfg["maximum_risk_per_trade_usdt"] = round(cap * cfg["risk_per_trade_pct"] / 100.0, 4)
        cfg["maximum_daily_loss_usdt"] = round(cap * cfg["maximum_daily_loss_pct"] / 100.0, 4)
        return cfg

    def risk_limits_patch(self, *, capital: float | None = None) -> dict[str, Any]:
        """Map conservative profile onto Risk Control Center limit keys."""
        cfg = self.conservative_config(capital=capital)
        return {
            "maximum_risk_per_trade_pct": cfg["risk_per_trade_pct"],
            "maximum_daily_loss_pct": cfg["maximum_daily_loss_pct"],
            "maximum_open_positions": cfg["maximum_open_positions"],
            "maximum_leverage": cfg["maximum_leverage"],
            "maximum_concurrent_exposure_pct": 40.0,  # tighter for $300
            "emergency_stop": False,
        }

    def apply_to_risk_center(
        self, risk_controls: Any, *, capital: float, force: bool = False
    ) -> dict[str, Any]:
        """Seed conservative limits once (or force re-apply). Does not clobber admin edits on restart."""
        with self._lock:
            already = bool(self._state.get("risk_profile_seeded"))
        if already and not force:
            return {
                "ok": True,
                "skipped": True,
                "reason": "already_seeded",
                "patch": self.risk_limits_patch(capital=capital),
            }
        patch = self.risk_limits_patch(capital=capital)
        result = risk_controls.update_limits(patch)
        with self._lock:
            self._state["applied_profile"] = "conservative_300"
            self._state["risk_profile_seeded"] = True
            self._note("applied_conservative_300", patch=patch, force=force)
            self._persist()
        return {"ok": True, "skipped": False, "patch": patch, "risk_update": result}

    def combined_correlated_risk(
        self,
        *,
        open_positions: list[dict[str, Any]],
        candidate_symbol: str,
        candidate_risk_usdt: float,
        capital: float,
        max_risk_per_trade_pct: float | None = None,
    ) -> dict[str, Any]:
        """Same-family open risk + candidate must fit combined budget."""
        cfg = self.conservative_config(capital=capital)
        per_trade = float(
            max_risk_per_trade_pct
            if max_risk_per_trade_pct is not None
            else cfg["risk_per_trade_pct"]
        )
        # Allow up to 1.5x single-trade risk for a correlated family cluster
        family_budget = capital * (per_trade / 100.0) * 1.5
        fam = correlation_family(candidate_symbol)
        existing = 0.0
        members: list[str] = []
        seen: set[str] = set()
        for p in open_positions:
            sym = str(p.get("symbol") or "").upper()
            if not sym or correlation_family(sym) != fam:
                continue
            # Dedupe ghost/duplicate local rows for the same symbol
            if sym in seen:
                continue
            seen.add(sym)
            members.append(sym)
            # Approximate open risk as risk_per_trade allocation still at risk
            existing += capital * (per_trade / 100.0)
        combined = existing + float(candidate_risk_usdt)
        ok = combined <= family_budget + 1e-9
        return {
            "ok": ok,
            "family": fam,
            "members": members,
            "existing_risk_usdt": round(existing, 4),
            "candidate_risk_usdt": round(float(candidate_risk_usdt), 4),
            "combined_risk_usdt": round(combined, 4),
            "family_budget_usdt": round(family_budget, 4),
            "rule": "correlated_coins_use_combined_risk",
            "error": None if ok else "correlated_combined_risk_exceeded",
        }

    def strategy_count_ok(self, enabled_count: int) -> dict[str, Any]:
        cfg = CONSERVATIVE_300
        lo = int(cfg["simultaneous_active_strategies_min"])
        hi = int(cfg["simultaneous_active_strategies_max"])
        # Soft guidance: warn if outside band, hard-block only if zero or absurdly many
        ok = enabled_count > 0
        return {
            "ok": ok,
            "enabled": enabled_count,
            "recommended_min": lo,
            "recommended_max": hi,
            "in_band": lo <= enabled_count <= hi,
            "note": "Recommended 2–3 simultaneous active strategies",
        }

    def advance_stage(
        self,
        target: str,
        *,
        actor: str = "admin",
        force: bool = False,
    ) -> dict[str, Any]:
        target = (target or "").strip().lower()
        if target not in LAUNCH_STAGES:
            return {"ok": False, "error": "unknown_stage", "stages": list(LAUNCH_STAGES)}
        with self._lock:
            current = self.stage
            cur_i = LAUNCH_STAGES.index(current)
            tgt_i = LAUNCH_STAGES.index(target)
            meta = STAGE_META[target]
            if tgt_i > cur_i + 1 and not force:
                return {
                    "ok": False,
                    "error": "must_advance_one_stage_at_a_time",
                    "current": current,
                    "target": target,
                }
            if meta.get("requires_user_yes") or meta.get("live_orders"):
                if not self._live_permitted():
                    return {
                        "ok": False,
                        "error": "live_stage_requires_user_yes",
                        "current": current,
                        "target": target,
                        "requires": [
                            "user_yes_for_live",
                            "BOT_TRADING_ENABLED=true",
                            "BOT_PAPER_MODE=false",
                            "live_armed (API keys)",
                        ],
                        "live_trading_initially": False,
                    }
            # Mark prior stages completed
            completed = list(self._state.get("completed") or [])
            for s in LAUNCH_STAGES[: tgt_i + 1]:
                if s not in completed:
                    completed.append(s)
            self._state["completed"] = completed
            self._state["stage"] = target
            self._state["live_trading_enabled"] = bool(
                meta.get("live_orders") and self._live_permitted()
            )
            self._note("stage_advanced", from_stage=current, to_stage=target, actor=actor)
            self._persist()
            return {
                "ok": True,
                "stage": target,
                "previous": current,
                "live_trading_enabled": self._state["live_trading_enabled"],
                "meta": deepcopy(meta),
            }

    def trade_gate(
        self,
        *,
        open_positions: list[dict[str, Any]] | None = None,
        candidate_symbol: str | None = None,
        candidate_risk_usdt: float | None = None,
        capital: float = 300.0,
        daily_loss_ok: bool = True,
        enabled_strategies: int | None = None,
    ) -> dict[str, Any]:
        """Block new trades outside allowed stage rules / correlated risk / daily loss."""
        stage = self.stage
        meta = STAGE_META[stage]
        reasons: list[str] = []
        if meta.get("live_orders"):
            if not self._live_permitted():
                reasons.append("live_not_approved")
            if self.paper_mode:
                reasons.append("paper_mode_still_on")
        if not daily_loss_ok:
            reasons.append("daily_loss_limit_hit")
        corr = None
        if candidate_symbol and candidate_risk_usdt is not None:
            corr = self.combined_correlated_risk(
                open_positions=open_positions or [],
                candidate_symbol=candidate_symbol,
                candidate_risk_usdt=candidate_risk_usdt,
                capital=capital,
            )
            if not corr.get("ok"):
                reasons.append("correlated_combined_risk_exceeded")
        strat = None
        if enabled_strategies is not None:
            strat = self.strategy_count_ok(enabled_strategies)
            if not strat.get("ok"):
                reasons.append("no_active_strategies")
        # Profile forbids martingale / unlimited averaging
        if CONSERVATIVE_300.get("martingale"):
            reasons.append("martingale_enabled_forbidden")
        if CONSERVATIVE_300.get("unlimited_averaging"):
            reasons.append("unlimited_averaging_forbidden")
        return {
            "allowed": not reasons,
            "stage": stage,
            "reasons": reasons,
            "correlated_risk": corr,
            "strategies": strat,
            "martingale": False,
            "unlimited_averaging": False,
            "live_trading_initially": False,
            "rule": "daily_loss_limit_blocks_new_trades_correlated_risk_combined",
        }

    def snapshot(self, *, capital: float = 300.0) -> dict[str, Any]:
        with self._lock:
            stage = self.stage
            cfg = self.conservative_config(capital=capital)
            sequence = []
            for s in LAUNCH_STAGES:
                m = STAGE_META[s]
                sequence.append(
                    {
                        "id": s,
                        "order": m["order"],
                        "label": m["label"],
                        "description": m["description"],
                        "live_orders": m["live_orders"],
                        "requires_user_yes": bool(m.get("requires_user_yes")),
                        "current": s == stage,
                        "completed": s in (self._state.get("completed") or [])
                        or LAUNCH_STAGES.index(s) < LAUNCH_STAGES.index(stage),
                    }
                )
            return {
                "ok": True,
                "step": "8.5",
                "engine": self.name,
                "stage": stage,
                "stage_meta": deepcopy(STAGE_META[stage]),
                "sequence": sequence,
                "conservative_300": cfg,
                "live_trading_enabled": bool(self._state.get("live_trading_enabled")),
                "live_trading_initially": False,
                "live_permitted": self._live_permitted(),
                "paper_mode": self.paper_mode,
                "trading_enabled": self.trading_enabled,
                "user_live_yes": self.user_live_yes,
                "martingale": False,
                "unlimited_averaging": False,
                "trading_mode": "selective",
                "profitability_promised": False,
                "recent_events": list(self._state.get("events") or [])[-20:],
                "rule": (
                    "proposed_initial_limits_not_profit_guarantee · "
                    "correlated_combined_risk · daily_loss_blocks_new_trades · "
                    "live_disabled_until_user_yes"
                ),
            }
