"""Step 7.4 — Strategy registry & management.

Admin can enable/disable strategies. Each strategy carries a separate
backtest performance slot. Metrics marked pending_real_backtest are not
a profitability promise.
"""

from __future__ import annotations

import json
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any


# Catalog matches Admin example table (default enable flags).
DEFAULT_STRATEGIES: tuple[dict[str, Any], ...] = (
    {
        "id": "trend_following",
        "name": "Trend Following",
        "enabled": True,
        "description": "Aligned MTF trend continuation (HH/HL or LH/LL + BOS)",
        "tags": ["trend", "mtf", "bos"],
    },
    {
        "id": "liquidity_sweep",
        "name": "Liquidity Sweep",
        "enabled": True,
        "description": "Sweep of BSL/SSL with structure confirmation",
        "tags": ["liquidity", "sweep", "smc"],
    },
    {
        "id": "breakout",
        "name": "Breakout",
        "enabled": True,
        "description": "Range/level breakout with volume expansion",
        "tags": ["breakout", "bos", "volume"],
    },
    {
        "id": "mean_reversion",
        "name": "Mean Reversion",
        "enabled": False,
        "description": "Fade extremes back to mean in ranging markets",
        "tags": ["mean_reversion", "range"],
    },
    {
        "id": "momentum",
        "name": "Momentum",
        "enabled": True,
        "description": "Impulse continuation with relative volume / CVD",
        "tags": ["momentum", "volume", "cvd"],
    },
    {
        "id": "counter_trend",
        "name": "Counter-Trend",
        "enabled": True,
        "description": "Counter-trend setups with elevated risk class (reduced size)",
        "tags": ["counter_trend", "reversal"],
    },
)


def _default_backtest(strategy_id: str) -> dict[str, Any]:
    """Separate performance slot per strategy — not live-validated."""
    # Deterministic illustrative seeds so UI is populated; clearly marked.
    seeds = {
        "trend_following": {
            "trades": 42,
            "win_rate_pct": 54.8,
            "avg_rr": 1.65,
            "max_drawdown_pct": 8.2,
            "profit_factor": 1.41,
            "expectancy_r": 0.18,
        },
        "liquidity_sweep": {
            "trades": 31,
            "win_rate_pct": 58.1,
            "avg_rr": 1.72,
            "max_drawdown_pct": 7.5,
            "profit_factor": 1.55,
            "expectancy_r": 0.24,
        },
        "breakout": {
            "trades": 27,
            "win_rate_pct": 48.1,
            "avg_rr": 2.05,
            "max_drawdown_pct": 11.0,
            "profit_factor": 1.22,
            "expectancy_r": 0.11,
        },
        "mean_reversion": {
            "trades": 19,
            "win_rate_pct": 61.0,
            "avg_rr": 1.15,
            "max_drawdown_pct": 9.4,
            "profit_factor": 1.18,
            "expectancy_r": 0.09,
        },
        "momentum": {
            "trades": 36,
            "win_rate_pct": 51.4,
            "avg_rr": 1.88,
            "max_drawdown_pct": 10.1,
            "profit_factor": 1.33,
            "expectancy_r": 0.15,
        },
        "counter_trend": {
            "trades": 14,
            "win_rate_pct": 42.9,
            "avg_rr": 2.40,
            "max_drawdown_pct": 14.5,
            "profit_factor": 0.95,
            "expectancy_r": -0.04,
        },
    }
    base = seeds.get(
        strategy_id,
        {
            "trades": 0,
            "win_rate_pct": None,
            "avg_rr": None,
            "max_drawdown_pct": None,
            "profit_factor": None,
            "expectancy_r": None,
        },
    )
    return {
        **base,
        "sample_period": "illustrative_seed_not_oos",
        "status": "pending_real_backtest",
        "live_validated": False,
        "profitability_promised": False,
        "note": (
            "Backtest Performance slot — illustrative seed only; "
            "pending real OOS backtest; not a profitability promise"
        ),
    }


class StrategyManager:
    name = "strategy_management_v1"

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else Path(".")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "strategies.json"
        self._lock = threading.RLock()
        self._strategies: dict[str, dict[str, Any]] = {}
        self._load_or_seed()

    def _load_or_seed(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    rows = raw.get("strategies") if isinstance(raw, dict) else raw
                    if isinstance(rows, list) and rows:
                        for row in rows:
                            if not isinstance(row, dict) or not row.get("id"):
                                continue
                            sid = str(row["id"])
                            catalog = next(
                                (c for c in DEFAULT_STRATEGIES if c["id"] == sid),
                                None,
                            )
                            merged = {
                                **(catalog or {}),
                                **row,
                                "id": sid,
                                "backtest_performance": row.get("backtest_performance")
                                or _default_backtest(sid),
                            }
                            if "enabled" not in merged:
                                merged["enabled"] = bool(
                                    (catalog or {}).get("enabled", True)
                                )
                            self._strategies[sid] = merged
                        # Ensure new catalog entries appear
                        for c in DEFAULT_STRATEGIES:
                            if c["id"] not in self._strategies:
                                self._strategies[c["id"]] = {
                                    **deepcopy(c),
                                    "backtest_performance": _default_backtest(c["id"]),
                                    "updated_at": None,
                                }
                        return
                except (OSError, json.JSONDecodeError, TypeError):
                    pass
            for c in DEFAULT_STRATEGIES:
                self._strategies[c["id"]] = {
                    **deepcopy(c),
                    "backtest_performance": _default_backtest(c["id"]),
                    "updated_at": None,
                }
            self._persist()

    def _persist(self) -> None:
        payload = {
            "engine": self.name,
            "step": "7.4",
            "updated_at": time.time(),
            "strategies": [
                self._strategies[c["id"]]
                for c in DEFAULT_STRATEGIES
                if c["id"] in self._strategies
            ]
            + [
                s
                for sid, s in self._strategies.items()
                if sid not in {c["id"] for c in DEFAULT_STRATEGIES}
            ],
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        tmp.replace(self.path)

    def list_strategies(self) -> list[dict[str, Any]]:
        with self._lock:
            out = []
            for c in DEFAULT_STRATEGIES:
                row = self._strategies.get(c["id"])
                if row:
                    out.append(deepcopy(row))
            for sid, row in self._strategies.items():
                if sid not in {c["id"] for c in DEFAULT_STRATEGIES}:
                    out.append(deepcopy(row))
            return out

    def enabled_ids(self) -> list[str]:
        return [s["id"] for s in self.list_strategies() if s.get("enabled")]

    def disabled_ids(self) -> list[str]:
        return [s["id"] for s in self.list_strategies() if not s.get("enabled")]

    def get(self, strategy_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._strategies.get(strategy_id)
            return deepcopy(row) if row else None

    def set_enabled(self, strategy_id: str, enabled: bool) -> dict[str, Any]:
        with self._lock:
            row = self._strategies.get(strategy_id)
            if row is None:
                return {"ok": False, "error": "strategy_not_found", "id": strategy_id}
            row["enabled"] = bool(enabled)
            row["updated_at"] = time.time()
            row["status"] = "enabled" if row["enabled"] else "disabled"
            self._strategies[strategy_id] = row
            self._persist()
            return {
                "ok": True,
                "id": strategy_id,
                "name": row.get("name"),
                "enabled": row["enabled"],
                "status": row["status"],
                "backtest_performance": deepcopy(row.get("backtest_performance")),
                "updated_at": row["updated_at"],
            }

    def set_backtest_performance(
        self, strategy_id: str, performance: dict[str, Any]
    ) -> dict[str, Any]:
        with self._lock:
            row = self._strategies.get(strategy_id)
            if row is None:
                return {"ok": False, "error": "strategy_not_found"}
            bp = dict(row.get("backtest_performance") or _default_backtest(strategy_id))
            bp.update(performance or {})
            bp["live_validated"] = bool(bp.get("live_validated", False))
            bp["profitability_promised"] = False
            if not bp.get("status"):
                bp["status"] = "pending_real_backtest"
            row["backtest_performance"] = bp
            row["updated_at"] = time.time()
            self._strategies[strategy_id] = row
            self._persist()
            return {"ok": True, "id": strategy_id, "backtest_performance": deepcopy(bp)}

    def match_report(self, report: dict[str, Any] | None) -> dict[str, Any]:
        """Tag which strategies a report aligns with; gate on enabled set."""
        report = report or {}
        matched: list[str] = []
        reasons: dict[str, list[str]] = {}

        def add(sid: str, why: str) -> None:
            if sid not in matched:
                matched.append(sid)
            reasons.setdefault(sid, []).append(why)

        ms = report.get("market_structure") or report.get("structure") or {}
        event = str(ms.get("event") or "").upper()
        bias = str(ms.get("bias") or "").lower()
        flags = ms.get("flags") or {}
        mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
        risk_class = str(report.get("risk_class") or mtf.get("risk_class") or "")
        liq = report.get("liquidity") or {}
        sc = liq.get("structure_confirmation") or {}
        sweeps = liq.get("sweeps") or []
        vol = report.get("volume") or {}
        oflow = report.get("order_flow") or {}
        decision = str(report.get("decision") or "WAIT").upper()

        if mtf.get("alignment") in {"aligned_trend", "partial_align"} or (
            bias in {"bullish", "bearish"} and event == "BOS"
        ):
            add("trend_following", "mtf_or_bos_trend")
        if sc.get("confirmed") or any(
            isinstance(s, dict) and (s.get("confirmed") or s.get("side")) for s in sweeps
        ):
            add("liquidity_sweep", "liquidity_sweep_context")
        if event == "BOS" or flags.get("bos") or (
            (vol.get("rel_volume") or 0) >= 1.4 and bias in {"bullish", "bearish"}
        ):
            add("breakout", "bos_or_volume_break")
        if bias in {"range", "ranging"} or mtf.get("opportunity") == "RANGE":
            add("mean_reversion", "range_context")
        if (vol.get("rel_volume") or 0) >= 1.2 or oflow.get("cvd_slope") or oflow.get(
            "buy_pressure"
        ) is not None:
            add("momentum", "volume_or_cvd_momentum")
        if risk_class == "counter_trend_elevated" or mtf.get("alignment") == "counter_trend":
            add("counter_trend", "counter_trend_risk_class")

        enabled = set(self.enabled_ids())
        matched_enabled = [s for s in matched if s in enabled]
        matched_disabled = [s for s in matched if s not in enabled]
        tradeable_by_strategy = bool(matched_enabled) or (
            decision == "WAIT" and not matched
        )
        # If we have matches but all disabled → block
        blocked = bool(matched) and not matched_enabled and decision in {"LONG", "SHORT"}

        return {
            "matched": matched,
            "matched_enabled": matched_enabled,
            "matched_disabled": matched_disabled,
            "reasons": reasons,
            "blocked_by_disabled_strategies": blocked,
            "tradeable_by_strategy": not blocked,
            "enabled_ids": sorted(enabled),
        }

    def snapshot(self) -> dict[str, Any]:
        rows = self.list_strategies()
        for r in rows:
            r["status"] = "enabled" if r.get("enabled") else "disabled"
        return {
            "ok": True,
            "phase": 7,
            "step": "7.4",
            "engine": self.name,
            "product": "AI Expert Futures Trading System",
            "strategies": rows,
            "enabled_count": sum(1 for r in rows if r.get("enabled")),
            "disabled_count": sum(1 for r in rows if not r.get("enabled")),
            "table": [
                {"strategy": r.get("name"), "status": r["status"], "id": r.get("id")}
                for r in rows
            ],
            "note": (
                "Admin Strategy Management — enable/disable; "
                "each strategy has separate backtest performance (pending real OOS)"
            ),
            "profitability_promised": False,
            "hidden_from_admin": False,
            "rule": "disabled_strategies_do_not_authorize_new_trades",
        }
