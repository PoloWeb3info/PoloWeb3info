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

from ai_futures_pro.strategy.validation import (
    BASELINE_OLD_LOGIC,
    default_validation,
    promote_from_metrics,
)


# Catalog — Adaptive Entry Engine strategy families (Upgrade 1).
DEFAULT_STRATEGIES: tuple[dict[str, Any], ...] = (
    {
        "id": "trend_pullback",
        "name": "Trend Pullback",
        "enabled": True,
        "description": (
            "Trend + Pullback + Confirmation — sweep optional; "
            "sweep-less Live needs own backtest+paper validation"
        ),
        "tags": ["trend_pullback", "pullback", "confirmation", "adaptive"],
        "family": "trend_pullback",
        "entry_condition": "Trend + Pullback + Confirmation",
        "sweep_required": False,
    },
    {
        "id": "liquidity_reversal",
        "name": "Liquidity Reversal",
        "enabled": True,
        "description": "Sweep + Reclaim + Reversal Confirmation — own SL/TP profile",
        "tags": ["liquidity_reversal", "sweep", "reclaim", "adaptive"],
        "family": "liquidity_reversal",
        "entry_condition": "Sweep + Reclaim + Reversal Confirmation",
        "sweep_required": True,
    },
    {
        "id": "range_trading",
        "name": "Range Trading",
        "enabled": False,
        "description": (
            "Range boundary + Rejection + Confirmation — requires "
            "Historical Backtest + Paper before Live (sweep optional)"
        ),
        "tags": ["range_trading", "range", "rejection", "adaptive"],
        "family": "range_trading",
        "entry_condition": "Range boundary + Rejection + Confirmation",
        "sweep_required": False,
    },
    # Legacy ids kept disabled for migration / diagnostics
    {
        "id": "pullback_continuation",
        "name": "Pullback Continuation (alias→Trend Pullback)",
        "enabled": False,
        "description": "Alias — use trend_pullback",
        "tags": ["alias", "legacy"],
        "family": "trend_pullback",
        "sweep_required": False,
    },
    {
        "id": "trend_following",
        "name": "Trend Following (legacy)",
        "enabled": False,
        "description": "LEGACY — naked trend-following market entry CLOSED",
        "tags": ["trend", "legacy", "closed"],
        "family": "legacy_trend",
    },
    {
        "id": "liquidity_sweep",
        "name": "Liquidity Sweep (alias→Liquidity Reversal)",
        "enabled": False,
        "description": "Alias — use liquidity_reversal",
        "tags": ["alias", "legacy"],
        "family": "liquidity_reversal",
        "sweep_required": True,
    },
    {
        "id": "breakout",
        "name": "Breakout (legacy)",
        "enabled": False,
        "description": "LEGACY — alone does not authorize Entry Decision",
        "tags": ["breakout", "legacy"],
        "family": "legacy_trend",
    },
    {
        "id": "mean_reversion",
        "name": "Mean Reversion (alias→Range Trading)",
        "enabled": False,
        "description": "Alias — use range_trading",
        "tags": ["alias", "legacy"],
        "family": "range_trading",
        "sweep_required": False,
    },
    {
        "id": "momentum",
        "name": "Momentum (legacy)",
        "enabled": False,
        "description": "LEGACY — momentum chase without pullback CLOSED",
        "tags": ["momentum", "legacy", "closed"],
        "family": "legacy_trend",
    },
    {
        "id": "counter_trend",
        "name": "Counter-Trend (alias→Liquidity Reversal)",
        "enabled": False,
        "description": "Alias — use liquidity_reversal",
        "tags": ["alias", "legacy"],
        "family": "liquidity_reversal",
        "sweep_required": True,
    },
)


def _default_backtest(strategy_id: str) -> dict[str, Any]:
    """Separate performance slot per strategy — not live-validated."""
    # Deterministic illustrative seeds so UI is populated; clearly marked.
    # These seeds NEVER grant live_eligible.
    seeds = {
        "trend_pullback": {
            "trades": 0,
            "win_rate_pct": None,
            "avg_rr": None,
            "max_drawdown_pct": None,
            "profit_factor": None,
            "expectancy_r": None,
        },
        "liquidity_reversal": {
            "trades": 0,
            "win_rate_pct": None,
            "avg_rr": None,
            "max_drawdown_pct": None,
            "profit_factor": None,
            "expectancy_r": None,
        },
        "range_trading": {
            "trades": 0,
            "win_rate_pct": None,
            "avg_rr": None,
            "max_drawdown_pct": None,
            "profit_factor": None,
            "expectancy_r": None,
        },
        "pullback_continuation": {
            "trades": 0,
            "win_rate_pct": None,
            "avg_rr": None,
            "max_drawdown_pct": None,
            "profit_factor": None,
            "expectancy_r": None,
        },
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
                            # Entry Decision Engine migration: close legacy trend entry
                            family = str(
                                merged.get("family")
                                or (catalog or {}).get("family")
                                or ""
                            )
                            if family == "legacy_trend" or sid in {
                                "trend_following",
                                "momentum",
                                "breakout",
                            }:
                                merged["family"] = "legacy_trend"
                                merged["enabled"] = False
                                merged["legacy_trend_entry_closed"] = True
                            val = dict(default_validation(sid))
                            val.update(merged.get("validation") or {})
                            val["id"] = sid
                            val["family"] = merged.get("family") or val.get("family")
                            # Never inherit live_eligible from illustrative seeds
                            bp = merged.get("backtest_performance") or {}
                            if bp.get("status") == "pending_real_backtest":
                                val["live_eligible"] = False
                                if val.get("validation_stage") == "live_eligible":
                                    val["validation_stage"] = "pending_backtest"
                            # Aliases stay off — prefer canonical Adaptive family ids
                            fam = str(val.get("family") or merged.get("family") or "")
                            if sid in {
                                "pullback_continuation",
                                "liquidity_sweep",
                                "mean_reversion",
                                "counter_trend",
                            }:
                                merged["enabled"] = False
                            # range_trading: catalog default false; respect admin toggle on disk
                            merged["family"] = fam or merged.get("family")
                            merged["validation"] = val
                            self._strategies[sid] = merged
                        # Ensure new catalog entries appear
                        for c in DEFAULT_STRATEGIES:
                            if c["id"] not in self._strategies:
                                self._strategies[c["id"]] = {
                                    **deepcopy(c),
                                    "backtest_performance": _default_backtest(c["id"]),
                                    "validation": {
                                        **default_validation(c["id"]),
                                        "id": c["id"],
                                    },
                                    "updated_at": None,
                                }
                        self._persist()
                        return
                except (OSError, json.JSONDecodeError, TypeError):
                    pass
            for c in DEFAULT_STRATEGIES:
                self._strategies[c["id"]] = {
                    **deepcopy(c),
                    "backtest_performance": _default_backtest(c["id"]),
                    "validation": {**default_validation(c["id"]), "id": c["id"]},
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

    def set_enabled(
        self,
        strategy_id: str,
        enabled: bool,
        *,
        source: str | None = None,
    ) -> dict[str, Any]:
        """Enable/disable a strategy. Outcome-learning auto sources are refused."""
        src = str(source or "admin").lower()
        blocked_sources = {
            "outcome_learning",
            "trade_outcome_learning",
            "loss_analysis",
            "auto",
            "auto_mutation",
            "learning_engine",
        }
        if src in blocked_sources:
            from ai_futures_pro.performance.trade_outcome_learning import (
                refuse_auto_mutation,
            )

            blocked = refuse_auto_mutation(
                action="set_enabled",
                strategy_id=strategy_id,
                proposed={"enabled": bool(enabled), "source": src},
            )
            return {
                **blocked,
                "id": strategy_id,
                "enabled_unchanged": True,
                "error": "auto_mutation_forbidden",
            }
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
                "source": src,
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

    def validation_map(self) -> dict[str, dict[str, Any]]:
        """id → validation row for Entry Decision Engine."""
        out: dict[str, dict[str, Any]] = {}
        for row in self.list_strategies():
            sid = str(row.get("id") or "")
            val = dict(row.get("validation") or default_validation(sid))
            val["id"] = sid
            val["family"] = row.get("family") or val.get("family")
            val["enabled"] = bool(row.get("enabled"))
            out[sid] = val
        return out

    def set_validation(
        self,
        strategy_id: str,
        *,
        stage: str | None = None,
        paper_metrics: dict[str, Any] | None = None,
        backtest_metrics: dict[str, Any] | None = None,
        oos_metrics: dict[str, Any] | None = None,
        walk_forward: dict[str, Any] | None = None,
        evidence_pack: dict[str, Any] | None = None,
        live_eligible: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            row = self._strategies.get(strategy_id)
            if row is None:
                return {"ok": False, "error": "strategy_not_found", "id": strategy_id}
            val = dict(row.get("validation") or default_validation(strategy_id))
            val["id"] = strategy_id
            val["family"] = row.get("family") or val.get("family")

            pack = dict(evidence_pack or {})
            if pack:
                from ai_futures_pro.strategy.validation_engine import apply_evidence_pack

                val = apply_evidence_pack(
                    val,
                    historical_backtest=pack.get("historical_backtest") or backtest_metrics,
                    historical_trades=pack.get("historical_trades"),
                    out_of_sample=pack.get("out_of_sample") or oos_metrics,
                    oos_trades=pack.get("oos_trades"),
                    walk_forward=pack.get("walk_forward") or walk_forward,
                    paper=pack.get("paper") or paper_metrics,
                    paper_trades=pack.get("paper_trades"),
                    baseline=BASELINE_OLD_LOGIC,
                )
            elif backtest_metrics or paper_metrics or oos_metrics or walk_forward:
                val = promote_from_metrics(
                    val,
                    backtest_metrics=backtest_metrics,
                    paper_metrics=paper_metrics,
                    baseline=BASELINE_OLD_LOGIC,
                    oos_metrics=oos_metrics,
                    walk_forward=walk_forward,
                )
            if stage:
                if stage not in {
                    "pending_backtest",
                    "backtested",
                    "paper_proven",
                    "live_eligible",
                }:
                    return {"ok": False, "error": "invalid_validation_stage", "stage": stage}
                # Manual live_eligible requires full proof pack + baseline
                if stage == "live_eligible":
                    from ai_futures_pro.strategy.validation import proof_pack_status
                    from ai_futures_pro.strategy.validation_engine import (
                        refuse_live_without_proof,
                    )

                    pack_status = proof_pack_status(val)
                    if not (
                        val.get("beats_baseline") and pack_status.get("complete")
                    ):
                        refused = refuse_live_without_proof(val, strategy_id=strategy_id)
                        return {
                            **refused,
                            "error": "cannot_mark_live_without_proof_pack",
                            "id": strategy_id,
                        }
                val["validation_stage"] = stage
                val["live_eligible"] = stage == "live_eligible"
            if live_eligible is False:
                val["live_eligible"] = False
                if val.get("validation_stage") == "live_eligible":
                    val["validation_stage"] = "paper_proven"
            # Enrich report for dashboard
            from ai_futures_pro.strategy.validation_engine import (
                evaluate_strategy_validation,
            )

            val["validation_report"] = evaluate_strategy_validation(val)
            row["validation"] = val
            row["updated_at"] = time.time()
            self._strategies[strategy_id] = row
            self._persist()
            return {"ok": True, "id": strategy_id, "validation": deepcopy(val)}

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
        candle = report.get("candle_entry") or report.get("_candle_entry") or {}
        cg = candle.get("gates") if isinstance(candle.get("gates"), dict) else {}
        adv = report.get("advanced_entry") or {}
        ag = adv.get("gates") if isinstance(adv.get("gates"), dict) else {}
        pullback_ok = bool(cg.get("pullback_zone") or ag.get("pullback"))
        confirm_ok = bool(
            cg.get("candle_confirm") or candle.get("ok") or ag.get("candle_closes")
        )

        # Adaptive Entry families
        if pullback_ok and confirm_ok and decision in {"LONG", "SHORT"}:
            add("trend_pullback", "trend_plus_pullback_plus_confirmation")
        if sc.get("confirmed") or any(
            isinstance(s, dict) and (s.get("confirmed") or s.get("side")) for s in sweeps
        ):
            add("liquidity_reversal", "sweep_reclaim_reversal_context")
        if bias in {"range", "ranging"} or mtf.get("opportunity") == "RANGE":
            add("range_trading", "range_boundary_context")
        # Legacy matches kept for diagnostics only (strategies disabled)
        if mtf.get("alignment") in {"aligned_trend", "partial_align"} or (
            bias in {"bullish", "bearish"} and event == "BOS"
        ):
            add("trend_following", "mtf_or_bos_trend_legacy")
        if event == "BOS" or flags.get("bos") or (
            (vol.get("rel_volume") or 0) >= 1.4 and bias in {"bullish", "bearish"}
        ):
            add("breakout", "bos_or_volume_break_legacy")
        if (vol.get("rel_volume") or 0) >= 1.2 or oflow.get("cvd_slope") or oflow.get(
            "buy_pressure"
        ) is not None:
            add("momentum", "volume_or_cvd_momentum_legacy")
        if risk_class == "counter_trend_elevated" or mtf.get("alignment") == "counter_trend":
            add("counter_trend", "counter_trend_risk_class_legacy")

        enabled = set(self.enabled_ids())
        matched_enabled = [s for s in matched if s in enabled]
        matched_disabled = [s for s in matched if s not in enabled]
        # If we have matches but all disabled → block
        blocked = bool(matched) and not matched_enabled and decision in {"LONG", "SHORT"}
        # Legacy-only enabled matches do not authorize (engine enforces)
        authorizing = [
            s
            for s in matched_enabled
            if (self._strategies.get(s) or {}).get("family") != "legacy_trend"
        ]

        return {
            "matched": matched,
            "matched_enabled": matched_enabled,
            "matched_disabled": matched_disabled,
            "authorizing": authorizing,
            "reasons": reasons,
            "blocked_by_disabled_strategies": blocked,
            "tradeable_by_strategy": bool(authorizing) or (
                decision == "WAIT" and not matched
            ),
            "enabled_ids": sorted(enabled),
            "entry_decision_rule": "legacy_trend_not_entry_authority",
            "baseline": {
                "id": BASELINE_OLD_LOGIC["id"],
                "note": BASELINE_OLD_LOGIC["note"],
            },
        }

    def snapshot(self) -> dict[str, Any]:
        from ai_futures_pro.strategy.validation_engine import (
            evaluate_strategy_validation,
        )

        rows = self.list_strategies()
        for r in rows:
            r["status"] = "enabled" if r.get("enabled") else "disabled"
            val = dict(r.get("validation") or default_validation(str(r.get("id") or "")))
            val["id"] = r.get("id")
            val["family"] = r.get("family") or val.get("family")
            report = evaluate_strategy_validation(val)
            r["validation"] = {**val, "validation_report": report}
            r["validation_stage"] = val.get("validation_stage")
            r["live_eligible"] = bool(report.get("live_eligible"))
            r["beats_baseline"] = bool(report.get("beats_baseline"))
            r["proof_pack_complete"] = bool(report.get("proof_pack_complete"))
            r["validation_missing"] = list(report.get("missing") or [])
        return {
            "ok": True,
            "phase": 7,
            "step": "7.4",
            "engine": self.name,
            "product": "AI Expert Futures Trading System",
            "strategies": rows,
            "validation_engine": "strategy_validation_engine_v1",
            "enabled_count": sum(1 for r in rows if r.get("enabled")),
            "disabled_count": sum(1 for r in rows if not r.get("enabled")),
            "live_eligible_count": sum(1 for r in rows if r.get("live_eligible")),

            "table": [
                {"strategy": r.get("name"), "status": r["status"], "id": r.get("id")}
                for r in rows
            ],
            "validation_map": self.validation_map(),
            "baseline_old_logic": deepcopy(BASELINE_OLD_LOGIC),
            "note": (
                "Strategy Validation Engine — Live requires Historical Backtest + "
                "OOS + Walk-forward + Paper with fee/funding-aware Net Profit, PF, "
                "Expectancy, Max DD, min sample, and baseline win. "
                "Legacy trend-following entry is CLOSED."
            ),
            "profitability_promised": False,
            "hidden_from_admin": False,
            "rule": "live_only_if_full_proof_pack_beats_baseline",
        }
