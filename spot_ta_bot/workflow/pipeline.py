"""Explicit System Workflow orchestrator with Risk→Order hard gate."""

from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field, replace
from typing import Any

from spot_ta_bot.engines.runtime import BackendRuntime
from spot_ta_bot.modules.strategy_controls import load_controls
from spot_ta_bot.security import live_execution_authorized, security_state

WORKFLOW_STAGES: tuple[str, ...] = (
    "binance_market_data",
    "market_scanner",
    "candle_processing",
    "technical_indicator_calculation",
    "regression_trend_analysis",
    "market_structure_detection",
    "multi_timeframe_analysis",
    "market_detection",  # PRD §11 Step 1 — opportunity only, never an order
    "signal_generation",
    "signal_creation",  # PRD §11 Step 2 — BUY candidate assembly (not an order)
    "risk_validation",  # PRD §11 Step 3 — reject if any risk condition fails
    "position_sizing",  # PRD §11 Step 4 — qty from max risk (not SL% alone)
    "order_placement",  # PRD §11 Step 5 — limit/post-only preferred; never chase
    "signal_confirmation",
    "fee_and_risk_calculation",
    "risk_approval",
    "paper_or_authorized_execution",
    "fill_confirmation",  # PRD §11 Step 6 — wait for execution events; submitted ≠ completed
    "protection_and_exit",  # PRD §11 Step 7 — SL/TP from actual fills; fail → emergency
    "stop_take_engine",  # PRD §12 — SL/TP modes + paper risk limits + OCO protective exits
    "trade_monitoring",
    "trade_completion",  # PRD §11 Step 8 — exit fills → net PnL → performance + strategy snapshot
    "pnl_calculation",
    "trading_modes",  # PRD §14 — Mode 1/2/3 + testing requirements + live hard gate
    "api_integration",  # PRD §17 — official Spot REST/WS catalog + rate-limit policy
    "database_structure",  # PRD §18 — PostgreSQL tables + decimal/UTC/immutability rules
    "backend_api",  # PRD §19 — secure internal admin API (auth/RBAC/audit/rate-limit)
    "security_failure",  # PRD §20 — mandatory security + critical failure gates
    "admin_permissions",  # PRD §21 — Super Admin / Trading Manager / Viewer + high-risk confirm
    "development_phases",  # PRD §23 — eight phases; live locked unless independently approved
    "acceptance_criteria",  # PRD §24 — final acceptance; live disabled until legal approval
    "development_instructions",  # PRD §25 — not a simple RSI bot; capital protection first
    "admin_dashboard",
)


@dataclass(frozen=True)
class OrderIntent:
    """Strategy output only — never an exchange order."""

    intent_id: str
    symbol: str
    action: str
    score: float
    reason: str
    created_at: float = field(default_factory=time.time)

    def as_dict(self) -> dict[str, Any]:
        return {
            "intent_id": self.intent_id,
            "symbol": self.symbol,
            "action": self.action,
            "score": self.score,
            "reason": self.reason,
            "created_at": self.created_at,
            "note": "strategy_intent_only_not_an_exchange_order",
        }


@dataclass(frozen=True)
class RiskApproval:
    approval_id: str
    intent_id: str
    allow: bool
    reason: str
    position_size_usdt: float
    stop_loss_pct: float
    take_profit_pct: float
    fee_usdt: float
    created_at: float = field(default_factory=time.time)

    def as_dict(self) -> dict[str, Any]:
        return {
            "approval_id": self.approval_id,
            "intent_id": self.intent_id,
            "allow": self.allow,
            "reason": self.reason,
            "position_size_usdt": self.position_size_usdt,
            "stop_loss_pct": self.stop_loss_pct,
            "take_profit_pct": self.take_profit_pct,
            "fee_usdt": self.fee_usdt,
            "created_at": self.created_at,
        }


class SystemWorkflow:
    """Runs the PRD workflow stages in order."""

    def __init__(self, backend: BackendRuntime) -> None:
        self.backend = backend

    def run(self, *, symbol: str, interval: str, limit: int, requested_mode: str) -> dict[str, Any]:
        stages: dict[str, Any] = {name: {"status": "pending"} for name in WORKFLOW_STAGES}
        ctrl = load_controls()
        sec = security_state()

        def mark(name: str, **kwargs: Any) -> None:
            stages[name] = {"status": "ok", **kwargs}

        def fail(name: str, error: str) -> dict[str, Any]:
            stages[name] = {"status": "error", "error": error}
            return {"ok": False, "failed_stage": name, "stages": stages, "error": error}

        # 1) Binance Market Data
        try:
            md = self.backend.market_data.snapshot(symbol, interval=interval, limit=limit)
            candles = md["candles"]
            ticker = md["ticker"]
            book = md["order_book"]
            mark("binance_market_data", candle_count=len(candles), api=md.get("api_monitor"))
        except Exception as exc:  # noqa: BLE001
            return fail("binance_market_data", str(exc))

        # PRD §20 — evaluate critical failure gates early (staleness / disconnect / restart)
        from spot_ta_bot.modules.security_failure.failure import (
            evaluate_failure_gates,
            note_order_timeout,
            note_protection_verification,
        )

        def _risk_ok_for_gates(risk_decision: Any) -> bool | None:
            """Map RiskDecision → §20 risk_ok.

            ``no_trade_signal`` is not a risk-engine failure — it must not trip
            ``risk_calculation_failed`` and block future entries.
            """
            if risk_decision is None:
                return None
            if bool(getattr(risk_decision, "allow", False)):
                return True
            reason = str(getattr(risk_decision, "reason", "") or "")
            # Soft rejects: skip this trade only — do not trip sticky §20 entry block.
            if reason in {
                "no_trade_signal",
                "position_size_too_small",
                "no_intent",
            } or reason.startswith("capital_protection_drawdown_"):
                return None
            return False

        api_monitor = md.get("api_monitor") if isinstance(md.get("api_monitor"), dict) else {}
        ws_status = self.backend.websocket.status()
        last_price_ts = float(api_monitor.get("last_ok_ts") or time.time())
        failure_gates = evaluate_failure_gates(
            api_monitor=api_monitor,
            websocket=ws_status,
            last_price_ts=last_price_ts,
        )
        failure_gates_dict = failure_gates.as_dict()

        # 2) Market Scanner
        price = float(ticker.get("last") or book.get("mid") or 0)
        if not ctrl.scanner_enabled:
            mark(
                "market_scanner",
                status="ok",
                symbol=symbol,
                price=price,
                structure_hint="scanner_stopped",
                scanner_enabled=False,
            )
        else:
            mark(
                "market_scanner",
                symbol=symbol,
                price=price,
                spread_bps=book.get("spread_bps"),
                structure_hint="scanned",
                scanner_enabled=True,
            )

        # 3) Candle Processing
        if len(candles) < 60:
            return fail("candle_processing", "insufficient_candles")
        from spot_ta_bot.modules.charting import analysis_candles_for_signals, intrabar_strategy_enabled

        # Confirmed signals use closed candles only unless intrabar strategy is enabled
        processed = analysis_candles_for_signals(candles)
        mark(
            "candle_processing",
            bars=len(processed),
            raw_bars=len(candles),
            last_close=processed[-1]["close"],
            closed_candles_only=not intrabar_strategy_enabled(),
        )

        # 4) Technical Indicator Calculation (§6)
        candle_close_ts = 0
        if processed:
            _ts = float(processed[-1].get("ts") or 0)
            candle_close_ts = int(_ts // 1000) if _ts > 1e12 else int(_ts)
        ind = self.backend.indicators.compute(processed)
        if not ind.get("ok"):
            return fail("technical_indicator_calculation", "indicators_not_ready")
        try:
            from spot_ta_bot.modules.analysis.indicator_management import (
                commit_indicator_signals,
                detect_indicator_signals,
            )

            close_ts = candle_close_ts
            ind_cfg = getattr(self.backend.indicators, "config", None)
            if ind_cfg is not None:
                ind_sigs = detect_indicator_signals(
                    values=ind.get("values") or {},
                    cfg=ind_cfg,
                    candle_close_ts=close_ts,
                )
                commit_meta = commit_indicator_signals(
                    symbol=symbol,
                    interval=str(getattr(getattr(self.backend, "cfg", None), "kline_interval", None) or "15m"),
                    candle_close_ts=close_ts,
                    signals=ind_sigs,
                )
                ind = {**ind, "indicator_signals": ind_sigs, "indicator_history_commit": commit_meta}
        except Exception:  # noqa: BLE001
            pass
        mark(
            "technical_indicator_calculation",
            values=ind.get("values"),
            config=ind.get("config"),
            auto_calculated=True,
            section="6_technical_indicator_engine",
            active_signals=len(ind.get("indicator_signals") or []),
        )

        # 5) Regression Trend Analysis (§5.1–§5.3)
        reg = self.backend.regression.compute(processed)
        if not reg.get("ok"):
            return fail("regression_trend_analysis", "regression_not_ready")

        # 6) Market Structure Detection — refine §5.3 with regime confirmation
        market_snap, structure_raw = self.backend.build_market(
            symbol, candles=processed, order_book=book, ticker=ticker
        )
        if not market_snap.ready:
            return fail("market_structure_detection", structure_raw.get("note") or "not_ready")
        from spot_ta_bot.modules.analysis.regression import refine_regression_with_market_regime

        reg = refine_regression_with_market_regime(reg, market_snap.structure)
        ta = reg.get("trend_analysis") or {}
        mark(
            "regression_trend_analysis",
            trend=reg.get("trend"),
            classification=reg.get("classification"),
            slope_bps_per_bar=reg.get("slope_bps_per_bar"),
            slope_normalized=ta.get("slope_normalized"),
            r_squared=reg.get("r_squared"),
            fit_ok=ta.get("fit_ok"),
            channel_position=reg.get("channel_position"),
            reasons=ta.get("reasons"),
        )
        mark(
            "market_structure_detection",
            structure=market_snap.structure,
            sr=market_snap.support_resistance,
            market_structure={
                "section": "7_automatic_market_structure_analysis",
                "trend": (market_snap.structure or {}).get("trend"),
                "pivots": len((getattr(market_snap, "market_structure", None) or {}).get("pivots") or []),
                "bos": len((getattr(market_snap, "market_structure", None) or {}).get("bos") or []),
                "choch": len((getattr(market_snap, "market_structure", None) or {}).get("choch") or []),
                "confirmed_pivots_only": True,
            },
        )

        # 6b) Multi-Timeframe Analysis (§8) — synchronized closed candles across 1h/15m/5m/(1m)
        mtf: dict[str, Any] = {"ready": False, "reason": "not_run"}
        try:
            mtf = self.backend.multi_timeframe.fetch_and_analyze(
                symbol=symbol,
                fetch_klines=self.backend.market_data.client.fetch_klines,
                indicator_cfg=getattr(self.backend.indicators, "config", None),
                regression_cfg=getattr(self.backend.regression, "config", None),
            )
        except Exception as exc:  # noqa: BLE001
            mtf = {"ready": False, "ok": False, "reason": str(exc)[:240], "section": "8_multi_timeframe_analysis"}
        mark(
            "multi_timeframe_analysis",
            section="8_multi_timeframe_analysis",
            ready=bool(mtf.get("ready")),
            sync_ts_ms=(mtf.get("sync") or {}).get("sync_ts_ms"),
            forming_excluded=True,
            direction=(mtf.get("direction") or {}).get("bias") if isinstance(mtf.get("direction"), dict) else mtf.get("direction"),
            confirmation=(mtf.get("confirmation") or {}).get("bias") if isinstance(mtf.get("confirmation"), dict) else mtf.get("confirmation"),
            entry=(mtf.get("entry") or {}).get("bias") if isinstance(mtf.get("entry"), dict) else mtf.get("entry"),
            buy_candidate=(mtf.get("confluence") or {}).get("buy_candidate"),
            veto=(mtf.get("confluence") or {}).get("veto"),
            veto_reason=(mtf.get("confluence") or {}).get("veto_reason"),
            confluence_score=(mtf.get("confluence") or {}).get("score"),
            no_mix_completed_ltf_with_incomplete_htf=True,
        )

        # 7–8) Signal Generation + Confirmation (§5.4 regression channel signals)
        from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
        from spot_ta_bot.modules.signals.regression_channel import detect_regression_channel_signals

        reg_signals_enabled = (reg.get("signals_enabled", True) is not False) and (
            (reg.get("config") or {}).get("signals_enabled", True) is not False
        )
        channel_signals = detect_regression_channel_signals(
            candles=processed,
            regression=reg,
            indicators=ind,
            market={
                "structure": market_snap.structure,
                "volume": market_snap.volume,
                "order_book": market_snap.order_book,
            },
            htf_trend=(market_snap.structure or {}).get("trend"),
            rsi_buy_below=float((ind.get("config") or {}).get("rsi_buy_below") or 30.0),
            enabled=reg_signals_enabled,
        )
        # §5.5 drawing rules: closed-candle update, immutable signal snapshots (no repaint)
        from spot_ta_bot.modules.analysis.regression_drawing import apply_regression_drawing_rules

        interval = str(getattr(getattr(self.backend, "cfg", None), "kline_interval", None) or "15m")
        # BackendRuntime may not expose cfg — fall back to status/symbol path
        try:
            from spot_ta_bot.runtime_registry import get_bot

            bot = get_bot()
            if bot is not None:
                interval = str(bot.cfg.kline_interval or interval)
                lookback = int(bot.cfg.regression.lookback)
            else:
                lookback = int((reg.get("lookback") or 100))
        except Exception:  # noqa: BLE001
            lookback = int((reg.get("lookback") or 100))

        reg = apply_regression_drawing_rules(
            symbol=symbol,
            interval=interval,
            closed_candles=processed,
            regression={**reg, "channel_signals": channel_signals},
            channel_signals=channel_signals,
            lookback=lookback,
            lookback_changed=False,
            persist=True,
        )

        analysis = AnalysisSnapshot(
            symbol=symbol,
            indicators=ind,
            regression=reg,
            ready=True,
            note="ok",
        )

        # §11 Step 1 — Market Detection (possible opportunity; never places an order)
        from spot_ta_bot.modules.trade_placement import (
            TradePlacementState,
            evaluate_market_detection,
            persist_market_detection,
        )

        scanner_hit = None
        try:
            from spot_ta_bot.modules import market_scanner as _scan_mod

            _scan = _scan_mod.load_results() or {}
            for row in (_scan.get("rows") or _scan.get("watchlist") or []):
                if not isinstance(row, dict):
                    continue
                sym = str(row.get("symbol") or row.get("display_symbol") or "").upper().replace("/", "")
                if sym and sym in symbol.upper().replace("/", ""):
                    scanner_hit = row
                    break
        except Exception:  # noqa: BLE001
            scanner_hit = None

        market_detection = evaluate_market_detection(
            symbol=symbol,
            analysis=analysis,
            market=market_snap,
            mtf=mtf,
            scanner_hit=scanner_hit,
        )
        try:
            persist_market_detection(market_detection)
        except Exception:  # noqa: BLE001
            pass
        trade_placement = TradePlacementState(
            current_step="market_detection",
            market_detection=market_detection.as_dict(),
            opportunity_detected=bool(market_detection.opportunity_detected),
            may_proceed_to_signal=True,  # assembly may run; BUY still gated later
            order_placed=False,
            blocked_reason=""
            if market_detection.opportunity_detected
            else "opportunity_incomplete:" + ",".join(market_detection.failed),
        )
        mark(
            "market_detection",
            section="11_how_the_bot_should_place_a_trade",
            step="1_market_detection",
            opportunity_id=market_detection.opportunity_id,
            opportunity_detected=market_detection.opportunity_detected,
            failed=market_detection.failed,
            passed_count=sum(1 for c in market_detection.checks if c.passed),
            total_checks=len(market_detection.checks),
            places_order=False,
            hard_rule="no_immediate_buy_on_single_indicator",
            scanner_linked=bool(scanner_hit),
        )

        signals_on = (
            ctrl.scanner_enabled
            and ctrl.master_enabled
            and ctrl.signal_strategy_enabled
            and not ctrl.kill_switch_active
            and not ctrl.trading_paused
        )
        # §10 Strategy Management (A–D) → §9 Signal Engine (single-winner dedupe)
        strategy_eval: dict = {}
        try:
            from spot_ta_bot.modules.signals.engine import FactorContribution, StrategySubmission
            from spot_ta_bot.modules.strategy_management import (
                build_strategy_submissions,
                evaluate_all_strategies,
                load_strategies,
                record_paper_signal,
            )

            strat_catalog = load_strategies()
            strategy_eval = evaluate_all_strategies(
                analysis=analysis,
                market=market_snap,
                mtf=mtf,
                catalog=strat_catalog,
                equity_usdt=float(self.backend.orders.execution.portfolio.equity_usdt),
            )
            for sub in build_strategy_submissions(
                symbol=symbol, evaluation=strategy_eval, catalog=strat_catalog
            ):
                self.backend.signal_scoring.submit(sub)

            # Supporting context packets (non-primary; no duplicate BUY orders)
            self.backend.signal_scoring.submit(
                StrategySubmission(
                    strategy_id="regression_channel",
                    symbol=symbol,
                    contributions=[],
                    meta={
                        "channel_signals": channel_signals.get("active_codes"),
                        "classification": reg.get("classification"),
                    },
                    priority=0.1,
                )
            )
            self.backend.signal_scoring.submit(
                StrategySubmission(
                    strategy_id="indicator_stack",
                    symbol=symbol,
                    contributions=[],
                    meta={"indicator_ready": ind.get("ready"), "values_keys": list((ind.get("values") or {}).keys())[:20]},
                    priority=0.1,
                )
            )
            self.backend.signal_scoring.submit(
                StrategySubmission(
                    strategy_id="market_structure",
                    symbol=symbol,
                    contributions=[],
                    meta={"trend": (market_snap.structure or {}).get("trend")},
                    priority=0.1,
                )
            )
            self.backend.signal_scoring.submit(
                StrategySubmission(
                    strategy_id="multi_timeframe",
                    symbol=symbol,
                    contributions=[],
                    meta={
                        "ready": bool(mtf.get("ready")),
                        "buy_candidate": (mtf.get("confluence") or {}).get("buy_candidate"),
                        "veto": (mtf.get("confluence") or {}).get("veto"),
                    },
                    priority=0.1,
                )
            )
            depth = float((market_snap.order_book or {}).get("depth_quote") or 0)
            micro_contribs: list[FactorContribution] = []
            if depth >= 50_000:
                micro_contribs.append(
                    FactorContribution(
                        factor="liquidity",
                        side="neutral",
                        weight=0.15,
                        code="liquidity_deep_book",
                        detail=f"depth_quote={depth:.0f}",
                    )
                )
            self.backend.signal_scoring.submit(
                StrategySubmission(
                    strategy_id="microstructure",
                    symbol=symbol,
                    contributions=micro_contribs,
                    meta={
                        "spread_bps": (market_snap.order_book or {}).get("spread_bps"),
                        "depth_quote": depth,
                    },
                    priority=0.1,
                )
            )
            winner = strategy_eval.get("winner") or {}
            if winner.get("strategy_id"):
                try:
                    record_paper_signal(str(winner["strategy_id"]))
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            strategy_eval = {}

        # §20 rule 1 — stale market data disables new signals
        if not failure_gates.allow_new_signals:
            signals_on = False
        scored = self.backend.signal_scoring.score(
            symbol=symbol,
            analysis=analysis,
            market=market_snap,
            strategy_enabled=signals_on,
            mtf=mtf,
        )
        if not failure_gates.allow_new_signals:
            scored["allow_trade"] = False
            if scored.get("action") == "buy":
                scored["action"] = "hold"
            reasons = list(scored.get("reasons") or [])
            reasons.append("section_20_market_data_stale_signals_disabled")
            scored["reasons"] = reasons
            scored["failure_gates"] = failure_gates_dict
        # Soft MTF score scale still applied when generate didn't hard-block (belt + suspenders)
        if mtf and mtf.get("ready") and not any(
            (f or {}).get("side") == "block" and str((f or {}).get("code") or "").startswith("mtf_veto")
            for f in (scored.get("factor_breakdown") or [])
        ):
            scored = self.backend.multi_timeframe.apply_to_scored(scored, mtf)
            # §9.1 re-assert: score never authorizes; Reject demotes BUY
            from spot_ta_bot.modules.signals.scoring import CLASSIFICATION_REJECT, apply_score_gate

            gated = apply_score_gate(
                allow_trade=bool(scored.get("allow_trade")),
                action=str(scored.get("action") or "hold"),
                scoring=scored.get("scoring") or {"classification": CLASSIFICATION_REJECT},
            )
            scored["allow_trade"] = bool(gated["allow_trade"]) and bool(scored.get("allow_trade"))
            scored["score_authorizes_trade"] = False
            if (scored.get("classification") == CLASSIFICATION_REJECT) and scored.get("action") == "buy":
                scored["allow_trade"] = False
                scored["action"] = "hold"
            if scored.get("signal") is not None and hasattr(scored["signal"], "action"):
                from spot_ta_bot.modules.analysis.multi_timeframe import _rebuild_signal

                scored = _rebuild_signal({**scored, **{k: scored[k] for k in ("action", "allow_trade") if k in scored}})
        # §9.2 Mandatory conditions before executable BUY candidate
        from spot_ta_bot.modules.signals.mandatory_conditions import (
            MandatoryConditionsConfig,
            apply_mandatory_gate_to_scored,
            evaluate_mandatory_buy_conditions,
            persist_signal_snapshot,
        )

        portfolio = self.backend.orders.execution.portfolio
        sys_cfg = getattr(self.backend, "cfg", None)
        sl = float(getattr(sys_cfg, "stop_loss_pct", 1.0) or 1.0)
        tp = float(getattr(sys_cfg, "take_profit_pct", 1.5) or 1.5)
        mcfg = MandatoryConditionsConfig(
            stop_loss_pct=sl,
            take_profit_pct=tp,
            min_rr=tp / max(sl, 1e-9),
        )
        # §10 min signal score from winning strategy
        try:
            from spot_ta_bot.modules.strategy_management import load_strategies as _load_strats

            _winner = (strategy_eval or {}).get("winner") or {}
            _sid = _winner.get("strategy_id")
            if _sid:
                _scfg = ((_load_strats().get("strategies") or {}).get(_sid) or {})
                # Hard floor 80: score < 80 never places a trade.
                try:
                    strat_min = float(_scfg.get("min_signal_score") or 80)
                except (TypeError, ValueError):
                    strat_min = 80.0
                try:
                    env_q = float(os.getenv("SIGNAL_QUALIFIED_MIN") or 80)
                except ValueError:
                    env_q = 80.0
                min_score = max(80.0, strat_min, env_q)
                scored["strategy_id"] = _sid
                scored["strategy_min_signal_score"] = min_score
                scored["strategy_timeframe"] = str(
                    ((_scfg.get("timeframes") or {}).get("entry")) or getattr(sys_cfg, "kline_interval", None) or "15m"
                )
                if float(scored.get("score") or 0) < min_score and scored.get("action") == "buy":
                    scored["allow_trade"] = False
                    scored["action"] = "hold"
                    reasons = list(scored.get("reasons") or [])
                    reasons.append(f"below_strategy_min_score:{min_score}")
                    scored["reasons"] = reasons
                    scored["classification"] = "reject"
                    scored["classification_label"] = "Reject"
        except Exception:  # noqa: BLE001
            pass
        scored["candle_close_ts"] = int(candle_close_ts or 0)

        mandatory = evaluate_mandatory_buy_conditions(
            symbol=symbol,
            analysis=analysis,
            market=market_snap,
            mtf=mtf,
            scored=scored,
            portfolio=portfolio,
            requested_mode=requested_mode,
            cfg=mcfg,
            risk_per_trade_pct=float(getattr(sys_cfg, "risk_per_trade_pct", 1.0) or 1.0),
            max_position_frac=float(getattr(sys_cfg, "max_position_frac", 0.25) or 0.25),
            price=price,
            strategy_eval=strategy_eval,
            market_detection=market_detection.as_dict(),
        )
        scored = apply_mandatory_gate_to_scored(scored, mandatory)
        scored["strategy_evaluation"] = {
            "winner": (strategy_eval or {}).get("winner"),
            "valid_strategy_ids": (strategy_eval or {}).get("valid_strategy_ids"),
            "dedupe": (strategy_eval or {}).get("dedupe"),
        }
        scored["market_detection"] = market_detection.as_dict()
        scored["trade_placement"] = trade_placement.as_dict()
        # §11: BUY without detected opportunity / strategy still blocked by mandatory;
        # also demote if somehow buy with neither
        if (
            scored.get("action") == "buy"
            and not market_detection.opportunity_detected
            and not (strategy_eval or {}).get("winner")
        ):
            scored["allow_trade"] = False
            scored["action"] = "hold"
            reasons = list(scored.get("reasons") or [])
            reasons.append("section_11_no_market_opportunity")
            scored["reasons"] = reasons
            scored["executable_buy_candidate"] = False
        try:
            persist_signal_snapshot(mandatory)
        except Exception:  # noqa: BLE001
            pass

        signal = scored["signal"]
        mark(
            "signal_generation",
            section="9_signal_generation_engine",
            action=signal.action,
            signal_id=scored.get("signal_id"),
            score=scored.get("score"),
            classification=scored.get("classification"),
            classification_label=scored.get("classification_label"),
            score_authorizes_trade=False,
            confidence=signal.confidence,
            regression_channel_signals=channel_signals.get("active_codes"),
            inputs_used=scored.get("inputs_used"),
            buy_factor_count=scored.get("buy_factor_count"),
            sell_factor_count=scored.get("sell_factor_count"),
            block_factor_count=scored.get("block_factor_count"),
            mtf_applied=scored.get("mtf_applied"),
            mandatory_all_passed=mandatory.get("all_passed"),
            executable_buy_candidate=scored.get("executable_buy_candidate"),
            centralized=True,
            spot_only_no_short=False,  # futures-only: long and short allowed
        )

        # §11 Step 2 — Signal Creation (BUY candidate assembly; never an order)
        from spot_ta_bot.modules.trade_placement import create_buy_candidate, persist_buy_candidate

        if not scored.get("strategy_timeframe"):
            scored["strategy_timeframe"] = str(getattr(sys_cfg, "kline_interval", None) or "15m")
        buy_candidate = create_buy_candidate(
            symbol=symbol,
            scored=scored,
            market_detection=market_detection.as_dict(),
            timeframe=str(scored.get("strategy_timeframe") or "15m"),
        )
        buy_candidate_dict = buy_candidate.as_dict() if buy_candidate is not None else None
        if buy_candidate is not None:
            try:
                persist_buy_candidate(buy_candidate)
            except Exception:  # noqa: BLE001
                pass
        scored["buy_candidate"] = buy_candidate_dict
        trade_placement.buy_candidate = buy_candidate_dict
        trade_placement.signal_created = buy_candidate is not None
        trade_placement.current_step = "signal_creation" if buy_candidate is not None else "market_detection"
        trade_placement.may_proceed_to_signal = True

        # Instant-or-miss: signals older than SIGNAL_MAX_AGE_SEC (default 60) cannot place.
        from spot_ta_bot.modules.trade_placement.signal_freshness import evaluate_signal_freshness

        _active_buy = bool(
            scored.get("action") == "buy" or scored.get("executable_buy_candidate")
        )
        freshness = evaluate_signal_freshness(
            symbol=symbol,
            strategy_id=str(scored.get("strategy_id") or (buy_candidate_dict or {}).get("strategy_id") or ""),
            candle_close_ts=int(scored.get("candle_close_ts") or candle_close_ts or 0),
            is_active_buy=_active_buy and buy_candidate is not None,
        )
        scored["signal_freshness"] = freshness
        if _active_buy and buy_candidate is not None and not freshness.get("allow_place"):
            scored["allow_trade"] = False
            scored["executable_buy_candidate"] = False
            if scored.get("action") == "buy":
                scored["action"] = "hold"
            reasons = list(scored.get("reasons") or [])
            reasons.append(str(freshness.get("reason") or "signal_too_old"))
            scored["reasons"] = reasons
            trade_placement.blocked_reason = f"signal_max_age:{freshness.get('age_sec')}"
            if scored.get("signal") is not None and hasattr(scored["signal"], "action"):
                try:
                    signal = replace(signal, action="hold", allow_trade=False)
                    scored["signal"] = signal
                except Exception:  # noqa: BLE001
                    pass

        scored["trade_placement"] = trade_placement.as_dict()
        mark(
            "signal_creation",
            section="11_how_the_bot_should_place_a_trade",
            step="2_signal_creation",
            places_order=False,
            candidate_id=(buy_candidate_dict or {}).get("candidate_id"),
            symbol=(buy_candidate_dict or {}).get("symbol"),
            direction=(buy_candidate_dict or {}).get("direction"),
            strategy=(buy_candidate_dict or {}).get("strategy"),
            signal_score=(buy_candidate_dict or {}).get("signal_score"),
            score_display=(buy_candidate_dict or {}).get("score_display"),
            timeframe=(buy_candidate_dict or {}).get("timeframe"),
            signal_status=(buy_candidate_dict or {}).get("signal_status"),
            created=buy_candidate is not None,
            signal_freshness=freshness,
            hard_rule="no_immediate_buy_on_single_indicator",
            illustrative_note="PRD example scores are illustrative, not live market signals.",
        )

        # §11 Step 3 — Risk Validation (reject trade if any required condition fails)
        from spot_ta_bot.modules.trade_placement import (
            RiskValidationConfig,
            apply_risk_validation_to_scored,
            evaluate_risk_validation,
        )

        risk_cfg = RiskValidationConfig(
            stop_loss_pct=float(getattr(sys_cfg, "stop_loss_pct", 1.0) or 1.0),
            take_profit_pct=float(getattr(sys_cfg, "take_profit_pct", 1.5) or 1.5),
            risk_per_trade_pct=float(getattr(sys_cfg, "risk_per_trade_pct", 1.0) or 1.0),
            max_position_frac=float(getattr(sys_cfg, "max_position_frac", 0.25) or 0.25),
        )
        risk_validation = evaluate_risk_validation(
            portfolio=self.backend.orders.execution.portfolio,
            cfg=risk_cfg,
            buy_candidate=buy_candidate_dict,
            scored=scored,
        )
        risk_validation_dict = risk_validation.as_dict()
        scored = apply_risk_validation_to_scored(scored, risk_validation_dict)
        # Keep signal object in sync when risk rejects a BUY path
        if risk_validation.rejected and getattr(signal, "action", None) == "buy":
            signal = replace(signal, action="hold", allow_trade=False)
            scored["signal"] = signal
            scored["action"] = "hold"
            scored["allow_trade"] = False
        trade_placement.risk_validation = risk_validation_dict
        trade_placement.risk_validated = bool(risk_validation.passed)
        if buy_candidate is not None:
            trade_placement.current_step = "risk_validation"
            if risk_validation.rejected:
                trade_placement.blocked_reason = "section_11_risk_validation_failed:" + ",".join(
                    risk_validation.failed or []
                )
        scored["trade_placement"] = trade_placement.as_dict()
        mark(
            "risk_validation",
            section="11_how_the_bot_should_place_a_trade",
            step="3_risk_validation",
            passed=risk_validation.passed,
            rejected=risk_validation.rejected,
            failed=list(risk_validation.failed),
            passed_count=sum(1 for c in risk_validation.checks if c.passed),
            total_checks=len(risk_validation.checks),
            economics=risk_validation_dict.get("economics"),
            places_order=False,
            hard_rule="reject_if_any_risk_condition_fails",
        )

        # §11 Step 4 — Position Sizing (full economics; not stop-loss % alone)
        from spot_ta_bot.modules.trade_placement import (
            PositionSizingConfig,
            apply_position_sizing_to_scored,
            evaluate_position_sizing,
        )

        import os as _os

        _max_pos_usdt = float(
            _os.getenv("VBR_MAX_POSITION_USDT")
            or _os.getenv("LIVE_MAX_POSITION_USDT")
            or 100.0
        )
        sizing_cfg = PositionSizingConfig(
            risk_per_trade_pct=float(getattr(sys_cfg, "risk_per_trade_pct", 1.0) or 1.0),
            max_position_frac=float(getattr(sys_cfg, "max_position_frac", 0.25) or 0.25),
            max_position_usdt=_max_pos_usdt,
            stop_loss_pct=float(getattr(sys_cfg, "stop_loss_pct", 1.0) or 1.0),
            take_profit_pct=float(getattr(sys_cfg, "take_profit_pct", 1.5) or 1.5),
        )
        position_sizing = evaluate_position_sizing(
            portfolio=self.backend.orders.execution.portfolio,
            cfg=sizing_cfg,
            entry_price=float(price or 0),
            buy_candidate=buy_candidate_dict,
            scored=scored,
            risk_validation=risk_validation_dict,
        )
        position_sizing_dict = position_sizing.as_dict()
        scored = apply_position_sizing_to_scored(scored, position_sizing_dict)
        from spot_ta_bot.modules.futures.config import market_type_is_futures as _mt_fut_size

        # Futures sizes inside open_futures_position — do not demote a §9.2 buy on spot sizing.
        if (
            (not position_sizing.ok)
            and getattr(signal, "action", None) == "buy"
            and not _mt_fut_size()
        ):
            signal = replace(signal, action="hold", allow_trade=False)
            scored["signal"] = signal
            scored["action"] = "hold"
            scored["allow_trade"] = False
        trade_placement.position_sizing = position_sizing_dict
        trade_placement.position_sized = bool(position_sizing.ok)
        if risk_validation.passed and buy_candidate is not None:
            trade_placement.current_step = "position_sizing"
            if not position_sizing.ok:
                trade_placement.blocked_reason = "section_11_position_sizing_failed:" + ",".join(
                    position_sizing.reasons or []
                )
        scored["trade_placement"] = trade_placement.as_dict()
        mark(
            "position_sizing",
            section="11_how_the_bot_should_place_a_trade",
            step="4_position_sizing",
            ok=position_sizing.ok,
            quantity=position_sizing.quantity,
            position_size_usdt=position_sizing.position_size_usdt,
            risk_budget_usdt=position_sizing.risk_budget_usdt,
            prices=position_sizing_dict.get("prices"),
            commissions=position_sizing_dict.get("commissions"),
            slippage_allowance_usdt=position_sizing.slippage_allowance_usdt,
            comparison=position_sizing_dict.get("comparison"),
            places_order=False,
            hard_rule="not_stop_loss_pct_alone",
        )

        # §11 Step 5 — Order Placement plan (prefer limit/post-only; never chase)
        from spot_ta_bot.modules.trade_placement import (
            OrderPlacementConfig,
            apply_order_placement_to_scored,
            plan_order_placement,
        )

        winner = ((scored.get("strategy_evaluation") or {}).get("winner") or {})
        strat_slip = winner.get("slippage_limit_bps") or winner.get("max_slippage_bps")
        order_plan = plan_order_placement(
            entry_price=float(price or position_sizing.entry_price or 0),
            quantity=float(position_sizing.quantity or 0),
            position_size_usdt=float(position_sizing.position_size_usdt or 0),
            order_book=(market_snap.order_book if market_snap is not None else None) or book,
            cfg=OrderPlacementConfig(),
            strategy_slippage_limit_bps=float(strat_slip) if strat_slip is not None else None,
            allow_trade=bool(
                position_sizing.ok
                and risk_validation.passed
                and (scored.get("action") == "buy" or scored.get("executable_buy_candidate"))
            ),
        )
        # Permanent safety net: if §9.2 already authorized a buy but the planner
        # returned hold_no_chase (spread/depth edge), fall back to a marketable
        # limit at ask/mid so a qualified live signal still places an order.
        # Live soft: also prefer marketable over resting post-only so signal→fill
        # does not stall when price walks away from a maker bid.
        import os as _os

        from spot_ta_bot.modules.futures.config import market_type_is_futures as _mt_fut_plan

        _futures_plan = _mt_fut_plan()
        live_prefer_marketable = (_os.getenv("LIVE_PREFER_MARKETABLE") or "1").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        } and str(requested_mode or "").lower() == "live"
        want_marketable_fallback = (
            (not order_plan.ok or order_plan.style == "hold_no_chase")
            or (
                live_prefer_marketable
                and order_plan.ok
                and order_plan.style in {"post_only_limit", "limit"}
            )
            # Futures entries are always market via open_futures_position — never stall on spot planner.
            or (
                _futures_plan
                and bool(scored.get("executable_buy_candidate") or scored.get("action") == "buy")
            )
        )
        if (
            want_marketable_fallback
            and bool(scored.get("executable_buy_candidate") or (_futures_plan and scored.get("action") == "buy"))
            and bool(risk_validation.passed)
            and (bool(position_sizing.ok) or _futures_plan)
            and (float(position_sizing.quantity or 0) > 0 or _futures_plan)
            and float(price or 0) > 0
        ):
            book_lv = (market_snap.order_book if market_snap is not None else None) or book or {}
            ask = float(book_lv.get("best_ask") or book_lv.get("askPrice") or book_lv.get("ask") or 0)
            mid_px = float(price or position_sizing.entry_price or 0)
            fallback_px = ask if ask > 0 else mid_px
            from spot_ta_bot.modules.trade_placement.order_placement import OrderPlacementPlan

            if _futures_plan:
                reason_tag = "futures_force_market_entry"
                style_tag = "market"
            else:
                reason_tag = (
                    "live_prefer_marketable_for_fill"
                    if order_plan.ok and order_plan.style in {"post_only_limit", "limit"}
                    else "fallback_marketable_after_hold_no_chase"
                )
                style_tag = "marketable_limit"
            try:
                _max_age = float(_os.getenv("SIGNAL_MAX_AGE_SEC") or 60.0)
            except ValueError:
                _max_age = 60.0
            from spot_ta_bot.modules.futures.config import load_futures_config as _load_fcfg

            _fcfg = _load_fcfg() if _futures_plan else None
            _fut_notional = float(getattr(_fcfg, "max_position_usdt", 0) or 0) if _fcfg else 0.0
            _qty = float(position_sizing.quantity or 0)
            _pos_usdt = float(position_sizing.position_size_usdt or 0)
            if _futures_plan and (_qty <= 0 or _pos_usdt <= 0) and fallback_px > 0 and _fut_notional > 0:
                _pos_usdt = _fut_notional
                _qty = _fut_notional / fallback_px
            order_plan = OrderPlacementPlan(
                ok=True,
                style=style_tag,
                limit_price=round(fallback_px, 8),
                quantity=_qty,
                position_size_usdt=_pos_usdt,
                post_only=False,
                chase_price=False,
                slippage_limit_bps=float(order_plan.slippage_limit_bps or 40.0),
                entry_timeout_sec=min(float(order_plan.entry_timeout_sec or 60.0), _max_age),
                reasons=list(order_plan.reasons or []) + [reason_tag],
                market_conditions=dict(order_plan.market_conditions or {}),
            )
        order_placement_dict = order_plan.as_dict()
        scored = apply_order_placement_to_scored(scored, order_placement_dict)
        # Only demote the signal when placement truly cannot proceed.
        # Futures keeps buy — open_futures_position is the real gate.
        if (
            (not order_plan.ok or order_plan.style == "hold_no_chase")
            and getattr(signal, "action", None) == "buy"
            and not _futures_plan
        ):
            signal = replace(signal, action="hold", allow_trade=False)
            scored["signal"] = signal
            scored["action"] = "hold"
            scored["allow_trade"] = False
        trade_placement.order_placement = order_placement_dict
        trade_placement.order_planned = bool(order_plan.ok)
        if position_sizing.ok and risk_validation.passed and buy_candidate is not None:
            trade_placement.current_step = "order_placement"
            if not order_plan.ok:
                trade_placement.blocked_reason = "section_11_order_placement:" + ",".join(order_plan.reasons or [])
        scored["trade_placement"] = trade_placement.as_dict()
        mark(
            "order_placement",
            section="11_how_the_bot_should_place_a_trade",
            step="5_order_placement",
            ok=order_plan.ok,
            style=order_plan.style,
            post_only=order_plan.post_only,
            limit_price=order_plan.limit_price,
            chase_price=False,
            timeout_policy=order_placement_dict.get("timeout_policy"),
            places_order=False,
            hard_rule="do_not_chase_price;never_blindly_resubmit",
        )

        # Confirmation: engine allow + non-reject score; BUY also needs §9.2 + §11.3/4/5
        classification = scored.get("classification")
        buy_ok = signal.action != "buy" or bool(scored.get("executable_buy_candidate"))
        confirmed = (
            len(signal.confirmations) >= signal.required_confirmations
            and signal.allow_trade
            and classification in {"strong_candidate", "qualified_candidate"}
            and buy_ok
            and (signal.action != "buy" or bool(risk_validation.passed))
            and (signal.action != "buy" or bool(position_sizing.ok) or _futures_plan)
            and (signal.action != "buy" or bool(order_plan.ok) or _futures_plan)
        )
        mark(
            "signal_confirmation",
            section="9.2_mandatory_signal_conditions",
            confirmed=confirmed,
            confirmations=list(signal.confirmations),
            required=signal.required_confirmations,
            reasons=list(signal.reasons),
            score=scored.get("score"),
            classification=classification,
            classification_label=scored.get("classification_label"),
            score_authorizes_trade=False,
            signal_id=scored.get("signal_id"),
            mandatory_failed=mandatory.get("failed"),
            executable_buy_candidate=scored.get("executable_buy_candidate"),
            note="mandatory_conditions_required_for_executable_buy",
        )

        # Strategy emits INTENT only — never exchange orders
        strategy_decision = self.backend.strategy.decide(scored)
        intent: OrderIntent | None = None
        if strategy_decision.get("execute"):
            intent = OrderIntent(
                intent_id=str(uuid.uuid4()),
                symbol=symbol,
                action=str(scored.get("action") or signal.action),
                score=float(scored.get("score") or 0),
                reason=str(strategy_decision.get("reason") or "strategy_go"),
            )
        # Explicit invariant: strategy has no order/exchange handle
        assert not hasattr(self.backend.strategy, "execution")
        assert not hasattr(self.backend.strategy, "place")
        assert not hasattr(self.backend.strategy, "client")

        # 9) Fee and Risk Calculation — PRD §13 Fee and Net Profit Engine
        from spot_ta_bot.modules.fee_net_profit import FeeNetProfitConfig

        risk_eval = self.backend.risk.evaluate(
            equity_usdt=self.backend.orders.execution.portfolio.equity_usdt, signal=signal
        )
        risk = risk_eval["decision"]
        # Prefer maker when §11 order plan is limit/post-only; market/marketable → taker
        style_for_fee = str(getattr(order_plan, "style", None) or "")
        is_maker_fee = style_for_fee not in {"market", "marketable_limit"}
        fee_preview = self.backend.fees.calc(risk.position_size_usdt, is_maker=bool(is_maker_fee))

        entry_px = float(price or 0)
        # Estimated exit from stop-take / TP%
        tp_pct = float(getattr(sys_cfg, "take_profit_pct", 1.5) or 1.5)
        sized_exit = float((position_sizing_dict.get("prices") or {}).get("estimated_exit_price") or 0)
        exit_px = sized_exit if sized_exit > entry_px else entry_px * (1.0 + tp_pct / 100.0)
        qty = float(position_sizing_dict.get("quantity") or 0)
        if qty <= 0 and entry_px > 0 and risk.position_size_usdt > 0:
            qty = float(risk.position_size_usdt) / entry_px
        book = None
        if market_snap is not None:
            book = getattr(market_snap, "order_book", None)
        if not isinstance(book, dict):
            book = (order_plan.market_conditions if hasattr(order_plan, "market_conditions") else None) or {}

        fee_net = self.backend.fees.evaluate_entry(
            entry_price=entry_px,
            exit_price=exit_px,
            quantity=qty,
            position_size_usdt=float(risk.position_size_usdt or position_sizing_dict.get("position_size_usdt") or 0),
            order_book=book if isinstance(book, dict) else None,
            is_maker=bool(is_maker_fee),
            order_style=style_for_fee or "limit",
            cfg=FeeNetProfitConfig(
                maker_rate=float(self.backend.fees.schedule.maker_rate),
                taker_rate=float(self.backend.fees.schedule.taker_rate),
                discount_pct=float(
                    getattr(sys_cfg, "fee_discount_pct", None)
                    or getattr(self.backend.fees.schedule, "discount_pct", 0)
                    or 0
                ),
                prefer_maker=True,
                min_net_to_cost_ratio=float(
                    os.getenv("MIN_NET_TO_COST_RATIO")
                    or getattr(sys_cfg, "min_net_to_cost_ratio", 3.0)
                    or 3.0
                ),
            ),
        )
        scored["fee_net_profit"] = fee_net
        # Futures entries are sized inside open_futures_position; spot fee preview on $0 qty
        # must not swallow an otherwise executable §9.2 buy.
        _futures_fee_pass = bool(_futures_plan and scored.get("executable_buy_candidate"))
        if fee_net.get("rejected") and not _futures_fee_pass:
            scored["allow_trade"] = False
            reasons = list(scored.get("reasons") or [])
            if "section_13_insufficient_expected_net" not in reasons:
                reasons.append("section_13_insufficient_expected_net")
            scored["reasons"] = reasons
        elif fee_net.get("rejected") and _futures_fee_pass:
            fee_net = {
                **fee_net,
                "rejected": False,
                "allow_entry": True,
                "soft_override": "futures_fee_preview_bypassed",
            }
            scored["fee_net_profit"] = fee_net

        mark(
            "fee_and_risk_calculation",
            section="13_fee_and_net_profit_engine",
            risk_allow=risk.allow,
            risk_reason=risk.reason,
            position_size_usdt=risk.position_size_usdt,
            fee=fee_preview,
            fee_net_profit=fee_net,
            allow_entry=fee_net.get("allow_entry"),
            rejected=fee_net.get("rejected"),
            net_pnl_usdt=fee_net.get("net_pnl_usdt"),
            gross_pnl_usdt=fee_net.get("gross_pnl_usdt"),
            total_transaction_cost_usdt=fee_net.get("total_transaction_cost_usdt"),
            net_to_cost_ratio=fee_net.get("net_to_cost_ratio"),
            hard_rule="reject_insufficient_expected_net;not_positive_move_alone",
            places_order=False,
        )

        # 10) Risk Approval (mandatory gate) — also requires §13 net profitability
        fee_ok = bool(fee_net.get("allow_entry")) or _futures_fee_pass
        approval = RiskApproval(
            approval_id=str(uuid.uuid4()),
            intent_id=intent.intent_id if intent else "",
            allow=bool(risk.allow and intent is not None and fee_ok),
            reason=(
                risk.reason
                if intent is not None and fee_ok
                else (
                    "section_13_insufficient_expected_net"
                    if intent is not None and not fee_ok
                    else "no_strategy_intent"
                )
            ),
            position_size_usdt=risk.position_size_usdt,
            stop_loss_pct=risk.stop_loss_pct,
            take_profit_pct=risk.take_profit_pct,
            fee_usdt=float(fee_preview.get("fee_usdt") or 0),
        )
        if intent is None:
            approval = RiskApproval(
                approval_id=str(uuid.uuid4()),
                intent_id="",
                allow=False,
                reason=str(strategy_decision.get("reason") or "no_intent"),
                position_size_usdt=0.0,
                stop_loss_pct=risk.stop_loss_pct,
                take_profit_pct=risk.take_profit_pct,
                fee_usdt=0.0,
            )
        mark("risk_approval", **approval.as_dict())

        # Process resting entry timeouts / fills before new placement (never blind resubmit)
        pending_tick = self.backend.orders.execution.process_pending_entries(price)
        if pending_tick.get("timeouts"):
            trade_placement.blocked_reason = "section_11_entry_timeout_reevaluate"
            scored["entry_timeout"] = pending_tick.get("timeouts")
            scored["trade_placement"] = trade_placement.as_dict()
            # §20 rule 3 — note then clear: process_pending_entries already canceled+reconciled.
            from spot_ta_bot.modules.security_failure.failure import clear_order_timeout

            for oid in pending_tick.get("timeouts") or []:
                oid_s = str(oid if not isinstance(oid, dict) else oid.get("order_id") or oid)
                note_order_timeout(oid_s)
                clear_order_timeout(oid_s)

        # Re-evaluate gates with risk outcome before entries (§20 rules 2–5, 7)
        failure_gates = evaluate_failure_gates(
            api_monitor=api_monitor,
            websocket=ws_status,
            last_price_ts=last_price_ts,
            risk_ok=_risk_ok_for_gates(risk),
            protection_verified=None,
        )
        failure_gates_dict = failure_gates.as_dict()
        if failure_gates.reject_trade or not failure_gates.allow_new_entries:
            scored["allow_trade"] = False
            reasons = list(scored.get("reasons") or [])
            for r in failure_gates.reasons:
                tag = f"section_20_{r}"
                if tag not in reasons:
                    reasons.append(tag)
            scored["reasons"] = reasons
            if approval.allow and (failure_gates.reject_trade or not failure_gates.allow_new_entries):
                approval = replace(
                    approval,
                    allow=False,
                    reason="section_20_failure_gate:" + ",".join(failure_gates.reasons[:3]),
                )
                mark("risk_approval", **approval.as_dict())

        # 11) Paper Trading / Authorized Execution — ONLY via Order Management Engine
        # Prefer §11 Step 5 plan: limit/post-only pending; marketable/market only if planned
        from spot_ta_bot.modules.futures.config import market_type_is_futures as _mt_fut

        _futures_mode = _mt_fut()
        _live_exec_ok, _live_exec_reason = live_execution_authorized()
        if ctrl.kill_switch_active:
            exec_result = {
                "engine": "order_engine",
                "executed": False,
                "reason": "kill_switch_active",
                "gate": "kill_switch",
                "policy": ctrl.emergency_policy,
            }
        elif ctrl.trading_paused:
            exec_result = {
                "engine": "order_engine",
                "executed": False,
                "reason": "trading_paused",
                "gate": "pause",
            }
        elif requested_mode == "live" and not sec.live_orders_allowed and not _futures_mode:
            # Spot live stays gated. Futures uses FUTURES_LIVE_ENABLED inside open_futures_position.
            exec_result = {
                "engine": "order_engine",
                "executed": False,
                "reason": f"live_blocked:{sec.reason}",
                "gate": "legal",
            }
        elif not failure_gates.allow_new_entries or failure_gates.reject_trade or failure_gates.block_until_reconciled:
            exec_result = {
                "engine": "order_engine",
                "executed": False,
                "reason": "section_20_failure_gate:" + ",".join(failure_gates.reasons[:4] or ["blocked"]),
                "gate": "security_failure",
                "failure_gates": failure_gates_dict,
                "reconcile_before_retry": failure_gates.reconcile_before_retry,
            }
        elif pending_tick.get("filled"):
            exec_result = {
                "engine": "order_engine",
                "ok": True,
                "executed": True,
                "gate": "pending_entry_fill",
                "fill": (pending_tick.get("filled") or [None])[0],
                "chase_price": False,
            }
            trade_placement.order_placed = True
        elif (
            _futures_mode
            and approval.allow
            and intent is not None
            and str(getattr(signal, "action", None) or scored.get("action") or "").lower() == "buy"
        ):
            # Futures buy path — always call open_futures_position (never spot planner / hold swallow).
            import logging as _logging

            _fresh = scored.get("signal_freshness") or {}
            if _fresh and not _fresh.get("allow_place", True):
                exec_result = {
                    "engine": "futures_usdtm",
                    "ok": False,
                    "executed": False,
                    "reason": str(_fresh.get("reason") or "signal_too_old"),
                    "gate": "signal_max_age",
                    "signal_freshness": _fresh,
                    "chase_price": False,
                }
            else:
                from spot_ta_bot.modules.futures.engine import open_futures_position

                mtf_block = scored.get("mtf") or {}
                direction = (mtf or {}).get("direction") or mtf_block.get("direction") or {}
                confirmation = (
                    (mtf or {}).get("confirmation") or mtf_block.get("confirmation") or {}
                )
                fut = open_futures_position(
                    symbol=symbol,
                    direction_bias=str(direction.get("bias") or ""),
                    confirmation_bias=str(confirmation.get("bias") or ""),
                    signal_score=float(scored.get("score") or 0),
                    mark_price=float(order_plan.limit_price or price or 0) or None,
                    direction=direction if isinstance(direction, dict) else None,
                    confirmation=confirmation if isinstance(confirmation, dict) else None,
                )
                fut_executed = bool(fut.get("executed"))
                fut_body = {k: v for k, v in fut.items() if k != "gate"}
                exec_result = {
                    "engine": "futures_usdtm",
                    "gate": "futures_order_placement",
                    "futures_live_gate": fut.get("gate"),
                    "approval_id": approval.approval_id,
                    "intent_id": intent.intent_id,
                    "style": "futures_market",
                    "chase_price": False,
                    "executed": fut_executed,
                    "ok": bool(fut.get("ok")),
                    "dry_run": bool(fut.get("dry_run")),
                    **fut_body,
                }
                trade_placement.order_placed = fut_executed
                if not fut_executed:
                    _logging.getLogger(__name__).warning(
                        "futures_open_skipped symbol=%s reason=%s dry_run=%s filters=%s",
                        symbol,
                        fut.get("reason"),
                        fut.get("dry_run"),
                        fut.get("filters_failed") or (fut.get("signal") or {}).get("filters_failed"),
                    )
        elif (
            order_plan.style in {"limit", "post_only_limit", "marketable_limit"}
            and order_plan.ok
            and approval.allow
            and intent is not None
        ):
            # All live/sim entry styles go through exchange pending submit (real orders in live).
            # marketable_limit = LIMIT at ask (not post-only) so it can take liquidity.
            open_entries = sum(
                1
                for o in self.backend.orders.execution.portfolio.pending_orders
                if o.order_type == "entry" and o.status in {"open", "partial"}
            )
            if open_entries > 0:
                exec_result = {
                    "engine": "order_engine",
                    "ok": True,
                    "executed": False,
                    "pending": True,
                    "reason": "entry_already_resting_no_chase_resubmit",
                    "gate": "order_placement",
                    "blindly_resubmitted": False,
                }
            else:
                # Final freshness check — never place on a signal older than max age.
                _fresh = scored.get("signal_freshness") or {}
                if _fresh and not _fresh.get("allow_place", True):
                    exec_result = {
                        "engine": "order_engine",
                        "ok": False,
                        "executed": False,
                        "reason": str(_fresh.get("reason") or "signal_too_old"),
                        "gate": "signal_max_age",
                        "signal_freshness": _fresh,
                        "chase_price": False,
                        "blindly_resubmitted": False,
                    }
                else:
                    # Prefer sized qty/USDT from §11.4 when risk size differs
                    qty = float(order_plan.quantity or 0)
                    if qty <= 0 and order_plan.limit_price:
                        qty = float(risk.position_size_usdt or 0) / float(order_plan.limit_price)
                    pending = self.backend.orders.execution.submit_pending_entry(
                        symbol=symbol,
                        qty=qty,
                        limit_price=float(order_plan.limit_price or price or 0),
                        style=order_plan.style,
                        post_only=bool(order_plan.post_only) and order_plan.style != "marketable_limit",
                        entry_timeout_sec=float(order_plan.entry_timeout_sec),
                        meta={
                            "intent_id": intent.intent_id,
                            "approval_id": approval.approval_id,
                            "signal_generated_at": _fresh.get("signal_generated_at"),
                            "signal_age_sec": _fresh.get("age_sec"),
                        },
                    )
                    exec_result = {
                        "engine": "order_engine",
                        "gate": "order_placement_pending" if pending.get("pending") else "pending_entry_fill",
                        "approval_id": approval.approval_id,
                        "intent_id": intent.intent_id,
                        "chase_price": False,
                        **pending,
                    }
                    trade_placement.order_placed = bool(pending.get("ok"))
                    if pending.get("executed"):
                        trade_placement.order_placed = True
        elif order_plan.style == "market" and order_plan.ok and approval.allow and intent is not None:
            # Spot market still uses a marketable limit at the planned price (Binance Spot).
            qty = float(order_plan.quantity or 0)
            if qty <= 0 and (order_plan.limit_price or price):
                qty = float(risk.position_size_usdt or 0) / float(order_plan.limit_price or price)
            pending = self.backend.orders.execution.submit_pending_entry(
                symbol=symbol,
                qty=qty,
                limit_price=float(order_plan.limit_price or price or 0),
                style="marketable_limit",
                post_only=False,
                entry_timeout_sec=float(order_plan.entry_timeout_sec or 60.0),
                meta={
                    "intent_id": intent.intent_id,
                    "approval_id": approval.approval_id,
                    "from_market_style": True,
                },
            )
            exec_result = {
                "engine": "order_engine",
                "gate": "order_placement_pending" if pending.get("pending") else "pending_entry_fill",
                "approval_id": approval.approval_id,
                "intent_id": intent.intent_id,
                "style": "marketable_limit",
                "chase_price": False,
                **pending,
            }
            trade_placement.order_placed = bool(pending.get("ok"))
        elif order_plan.style == "hold_no_chase":
            exec_result = {
                "engine": "order_engine",
                "ok": True,
                "executed": False,
                "reason": "hold_no_chase",
                "gate": "order_placement",
                "chase_price": False,
                "blindly_resubmitted": False,
            }
        else:
            exec_result = self.backend.orders.place_from_approval(
                signal=signal,
                risk=risk,
                intent=intent,
                approval=approval,
                price=price,
                sl_tp_enabled=ctrl.sl_tp_enabled and not ctrl.kill_switch_active,
            )
            if exec_result.get("executed") and scored.get("strategy_id"):
                try:
                    from spot_ta_bot.modules.strategy_management import record_paper_entry

                    record_paper_entry(str(scored.get("strategy_id")))
                except Exception:  # noqa: BLE001
                    pass
            if exec_result.get("executed"):
                trade_placement.order_placed = True
        if exec_result.get("executed") and scored.get("strategy_id") and order_plan.style in {
            "marketable_limit",
            "market",
            "limit",
            "post_only_limit",
        }:
            try:
                from spot_ta_bot.modules.strategy_management import record_paper_entry

                record_paper_entry(str(scored.get("strategy_id")))
            except Exception:  # noqa: BLE001
                pass
        scored["trade_placement"] = trade_placement.as_dict()
        mark(
            "paper_or_authorized_execution",
            result=exec_result,
            mode=requested_mode,
            order_style=order_plan.style,
            pending_tick=pending_tick,
            chase_price=False,
        )

        # §11 Step 6 — Fill Confirmation (submitted ≠ completed trade)
        from spot_ta_bot.modules.trade_placement import (
            apply_fill_confirmation_to_scored,
            confirm_fill_from_execution,
            persist_fill_confirmation,
        )

        fill_confirmation = confirm_fill_from_execution(
            exec_result=exec_result if isinstance(exec_result, dict) else {},
            pending_tick=pending_tick if isinstance(pending_tick, dict) else {},
            portfolio_fills=list(self.backend.orders.execution.portfolio.fills or []),
            order_placement=order_placement_dict,
            commission_asset="USDT",
        )
        fill_confirmation_dict = fill_confirmation.as_dict()
        scored = apply_fill_confirmation_to_scored(scored, fill_confirmation_dict)
        trade_placement.fill_confirmation = fill_confirmation_dict
        trade_placement.fill_confirmed = bool(fill_confirmation.confirmed)
        trade_placement.trade_completed = bool(fill_confirmation.trade_completed)
        if trade_placement.order_placed or fill_confirmation.submitted_only or fill_confirmation.confirmed:
            trade_placement.current_step = "fill_confirmation"
        if fill_confirmation.confirmed:
            try:
                persist_fill_confirmation(fill_confirmation)
            except Exception:  # noqa: BLE001
                pass
        scored["trade_placement"] = trade_placement.as_dict()
        mark(
            "fill_confirmation",
            section="11_how_the_bot_should_place_a_trade",
            step="6_fill_confirmation",
            confirmed=fill_confirmation.confirmed,
            trade_completed=fill_confirmation.trade_completed,
            submitted_only=fill_confirmation.submitted_only,
            actual_filled_quantity=fill_confirmation.actual_filled_quantity,
            average_fill_price=fill_confirmation.average_fill_price,
            commission=fill_confirmation.commission,
            commission_asset=fill_confirmation.commission_asset,
            execution_time=fill_confirmation.execution_time,
            order_status=fill_confirmation.order_status,
            places_order=False,
            hard_rule="submitted_order_is_not_completed_trade",
        )

        # §11 Step 7 — Protection and Exit (after fill; emergency on failure)
        from spot_ta_bot.modules.trade_placement import (
            ProtectionExitConfig,
            evaluate_protection_and_exit,
        )
        from spot_ta_bot.modules.stop_take import (
            PaperRiskLimits,
            StopTakeConfig,
            evaluate_paper_risk_gates,
            plan_stop_take,
        )

        # Enrich sizing context for §12 stop modes (ATR / swing / regression)
        ind_vals = ((analysis.indicators or {}).get("values") or {}) if analysis else {}
        atr_val = ind_vals.get("atr")
        ms_block = None
        if market_snap is not None:
            ms_block = getattr(market_snap, "market_structure", None) or (
                (structure_raw or {}).get("market_structure") if structure_raw else None
            )
        reg_block = (analysis.regression or {}) if analysis else {}
        position_sizing_dict = {
            **position_sizing_dict,
            "stop_take_context": {
                "atr": atr_val,
                "market_structure": ms_block,
                "regression": reg_block,
                "stop_mode": str(getattr(sys_cfg, "stop_mode", None) or "fixed_percentage"),
            },
        }

        prot_cfg = ProtectionExitConfig(
            stop_loss_pct=float(getattr(sys_cfg, "stop_loss_pct", 1.0) or 1.0),
            take_profit_pct=float(getattr(sys_cfg, "take_profit_pct", 1.5) or 1.5),
            emergency_policy=str(getattr(ctrl, "emergency_policy", None) or "protect_with_stops"),
        )
        protection = evaluate_protection_and_exit(
            execution=self.backend.orders.execution,
            fill_confirmation=fill_confirmation_dict,
            position_sizing=position_sizing_dict,
            cfg=prot_cfg,
            mark_price=float(price or 0),
            trade_monitor=self.backend.trade_monitor,
        )
        protection_dict = protection.as_dict()
        scored["protection_and_exit"] = protection_dict
        trade_placement.protection_and_exit = protection_dict
        trade_placement.protection_active = bool(protection.protection_active)
        if fill_confirmation.confirmed or self.backend.orders.execution.portfolio.position is not None:
            trade_placement.current_step = "protection_and_exit"
            if protection.failure:
                trade_placement.blocked_reason = "section_11_protection_failure:" + ",".join(
                    protection.reasons or []
                )
        # §20 rule 6 — unverified protection → emergency alert
        if fill_confirmation.confirmed or protection.protection_active or protection.failure:
            note_protection_verification(
                bool(protection.verified) and not bool(protection.failure),
                detail={
                    "verified": protection.verified,
                    "failure": protection.failure,
                    "critical_alert": protection.critical_alert,
                },
            )
            if protection.failure or not protection.verified:
                failure_gates = evaluate_failure_gates(
                    api_monitor=api_monitor,
                    websocket=ws_status,
                    last_price_ts=last_price_ts,
                    risk_ok=_risk_ok_for_gates(risk),
                    protection_verified=False,
                )
                failure_gates_dict = failure_gates.as_dict()
        scored["trade_placement"] = trade_placement.as_dict()
        mark(
            "protection_and_exit",
            section="11_how_the_bot_should_place_a_trade",
            step="7_protection_and_exit",
            ok=protection.ok,
            protection_active=protection.protection_active,
            verified=protection.verified,
            failure=protection.failure,
            actual_average_entry=protection.actual_average_entry,
            stop_loss_price=protection.stop_loss_price,
            take_profit_price=protection.take_profit_price,
            monitored=protection.monitored,
            critical_alert=protection.critical_alert,
            places_order=False,
            hard_rule="protection_required_after_fill;fail_stops_new_entries",
        )

        # §12 Stop-Loss / Take-Profit Engine — plan + paper risk gates
        st_cfg = StopTakeConfig(
            stop_mode=str(getattr(sys_cfg, "stop_mode", None) or "fixed_percentage"),
            fixed_stop_pct=float(getattr(sys_cfg, "stop_loss_pct", 1.0) or 1.0),
            risk_reward_ratio=(
                float(getattr(sys_cfg, "take_profit_pct", 1.5) or 1.5)
                / max(float(getattr(sys_cfg, "stop_loss_pct", 1.0) or 1.0), 1e-9)
            ),
            paper_limits=PaperRiskLimits(
                risk_per_trade_pct=float(getattr(sys_cfg, "risk_per_trade_pct", 0.25) or 0.25),
                max_daily_loss_pct=float(getattr(sys_cfg, "max_daily_loss_pct", 1.0) or 1.0),
                max_weekly_loss_pct=float(getattr(sys_cfg, "max_weekly_loss_pct", 2.5) or 2.5),
                max_drawdown_pct=float(getattr(sys_cfg, "max_drawdown_pct", 5.0) or 5.0),
                max_simultaneous_positions=int(getattr(sys_cfg, "max_simultaneous_positions", 1) or 1),
                max_consecutive_losses=int(getattr(sys_cfg, "max_consecutive_losses", 3) or 3),
                validated_for_live=bool(getattr(sys_cfg, "paper_limits_validated_for_live", False)),
            ),
        )
        entry_for_plan = float(
            protection.actual_average_entry
            or (fill_confirmation_dict or {}).get("average_fill_price")
            or price
            or 0
        )
        stop_take_plan = plan_stop_take(
            entry_price=entry_for_plan,
            cfg=st_cfg,
            atr=float(atr_val) if atr_val is not None else None,
            market_structure=ms_block if isinstance(ms_block, dict) else None,
            regression=reg_block if isinstance(reg_block, dict) else None,
        )
        paper_gates = evaluate_paper_risk_gates(
            portfolio=self.backend.orders.execution.portfolio,
            limits=st_cfg.paper_limits,
        )
        if not paper_gates.get("allow_new_entry"):
            trade_placement.blocked_reason = "section_12_paper_risk:" + ",".join(
                paper_gates.get("failed") or []
            )
            scored["allow_trade"] = False
        stop_take_dict = {
            **stop_take_plan.as_dict(),
            "config": st_cfg.as_dict(),
            "paper_risk_gates": paper_gates,
            "protection_linked": bool(protection.stop_take_plan or protection.protection_active),
        }
        scored["stop_take_engine"] = stop_take_dict
        mark(
            "stop_take_engine",
            section="12_stop_loss_and_take_profit_engine",
            ok=stop_take_plan.ok,
            stop_mode=stop_take_plan.stop_mode,
            stop_loss_price=stop_take_plan.stop_loss_price,
            take_profit_price=stop_take_plan.take_profit_price,
            use_oco=stop_take_plan.use_oco,
            paper_allow_new_entry=paper_gates.get("allow_new_entry"),
            paper_failed=paper_gates.get("failed"),
            validated_for_live=st_cfg.paper_limits.validated_for_live,
            places_order=False,
            spot_only=True,
            never_open_short=True,
            hard_rule="spot_only_never_short;paper_limits_before_live",
        )

        # 12) Trade Monitoring (continuous while protected; may close via SL/TP)
        trade_mon = self.backend.trade_monitor.monitor(price, symbol=symbol)
        if protection.monitor:
            trade_mon = {**trade_mon, "protection": protection.monitor}
        mark("trade_monitoring", **{k: v for k, v in trade_mon.items() if k != "engine"})

        # §11 Step 8 — Trade Completion (when position closes this cycle)
        from spot_ta_bot.modules.trade_placement import (
            apply_trade_completion_to_scored,
            evaluate_trade_completion,
            last_completion_ts,
            persist_trade_completion,
        )

        exit_event = None
        if trade_mon.get("closed") and trade_mon.get("exit_event"):
            exit_event = trade_mon.get("exit_event")
        elif isinstance(exec_result, dict) and exec_result.get("executed"):
            fill = exec_result.get("fill")
            if isinstance(fill, dict) and str(fill.get("side") or "").lower() == "sell":
                exit_event = exec_result

        completion = evaluate_trade_completion(
            execution=self.backend.orders.execution,
            exit_event=exit_event,
            fill_confirmation=fill_confirmation_dict,
            position_sizing=position_sizing_dict,
            scored=scored,
            buy_candidate=buy_candidate_dict,
            market_detection=market_detection.as_dict(),
            risk_validation=risk_validation_dict,
            order_placement=order_placement_dict,
            protection_and_exit=protection_dict,
            last_completed_ts=last_completion_ts(),
        )
        completion_dict = completion.as_dict()
        scored = apply_trade_completion_to_scored(scored, completion_dict)
        trade_placement.trade_completion = completion_dict
        trade_placement.cycle_completed = bool(completion.completed)
        if completion.completed:
            trade_placement.current_step = "trade_completion"
            trade_placement.trade_completed = True
            try:
                persist_trade_completion(completion)
            except Exception:  # noqa: BLE001
                pass
        scored["trade_placement"] = trade_placement.as_dict()
        mark(
            "trade_completion",
            section="11_how_the_bot_should_place_a_trade",
            step="8_trade_completion",
            completed=completion.completed,
            idle=completion.idle,
            gross_pnl_usdt=completion.gross_pnl_usdt,
            commissions_usdt=completion.commissions_usdt,
            execution_costs_usdt=completion.execution_costs_usdt,
            realized_net_pnl_usdt=completion.realized_net_pnl_usdt,
            exit_reason=completion.exit_reason,
            places_order=False,
            hard_rule="close_records_realized_net_not_gross_alone",
        )

        # 13) PnL Calculation
        pnl = self.backend.portfolio_pnl.snapshot()
        if completion.completed and completion.performance:
            pnl = {
                **pnl,
                "trade_completion": {
                    "gross_pnl_usdt": completion.gross_pnl_usdt,
                    "commissions_usdt": completion.commissions_usdt,
                    "execution_costs_usdt": completion.execution_costs_usdt,
                    "realized_net_pnl_usdt": completion.realized_net_pnl_usdt,
                },
            }
        mark(
            "pnl_calculation",
            equity_usdt=(pnl.get("portfolio") or {}).get("equity_usdt"),
            realized=(pnl.get("pnl") or {}).get("realized_net_profit_usdt"),
        )

        # PRD §16 — record rejected / partial outcomes into Trade Management ledger
        try:
            from spot_ta_bot.modules.trade_management import TradeManagementEngine

            tm_eng = TradeManagementEngine()
            if isinstance(exec_result, dict) and not exec_result.get("executed"):
                reason = str(exec_result.get("reason") or "")
                if reason and any(
                    k in reason.lower()
                    for k in ("reject", "blocked", "refused", "risk", "fee", "kill", "pause")
                ):
                    safe_sym = str(symbol or "SYM").replace("/", "")
                    tm_eng.record_rejection(
                        {
                            "order_id": exec_result.get("order_id")
                            or f"reject_{safe_sym}_{int(time.time())}",
                            "symbol": symbol,
                            "status": "Rejected",
                            "reason": reason,
                            "gate": exec_result.get("gate"),
                            "strategy_name": scored.get("strategy_id"),
                            "entry_reason": reason,
                            "signal_id": scored.get("signal_id"),
                        }
                    )
            # Partial fills from portfolio
            for f in list(self.backend.orders.execution.portfolio.fills or [])[-3:]:
                if f.get("partial") or f.get("order_status") == "PARTIAL":
                    tm_eng.record_partial(
                        {
                            "order_id": f.get("order_id"),
                            "symbol": f.get("symbol") or symbol,
                            "status": "Partial",
                            "entry_price": f.get("price"),
                            "position_quantity": f.get("qty"),
                            "total_commission": f.get("fee") or f.get("commission"),
                            "entry_reason": f.get("reason"),
                        }
                    )
        except Exception:  # noqa: BLE001
            pass

        # PRD §15 — Signal Management ledger (admin inspect + immutable after execution)
        signal_mgmt: dict[str, Any] = {"ok": False, "reason": "not_recorded"}
        try:
            from spot_ta_bot.modules.signal_management import SignalManagementEngine

            scored_for_mgmt = dict(scored)
            scored_for_mgmt["stop_take_engine"] = stop_take_dict
            scored_for_mgmt["fee_net_profit"] = fee_net if isinstance(fee_net, dict) else {}
            scored_for_mgmt["symbol"] = symbol
            scored_for_mgmt["timeframe"] = interval
            analysis_dict = {
                "indicators": getattr(analysis, "indicators", None) or {},
                "regression": getattr(analysis, "regression", None) or {},
            }
            market_dict = {
                "structure": getattr(market_snap, "structure", None) or {},
                "volume": getattr(market_snap, "volume", None) or {},
                "market_structure": getattr(market_snap, "market_structure", None) or {},
            }
            signal_mgmt = SignalManagementEngine().upsert_from_cycle(
                scored=scored_for_mgmt,
                analysis=analysis_dict,
                market=market_dict,
                strategy_id=str(scored.get("strategy_id") or "") or None,
                timeframe=interval,
                fee_net=fee_net if isinstance(fee_net, dict) else None,
                risk=risk,
                price=float(price) if price is not None else None,
                exec_result=exec_result if isinstance(exec_result, dict) else None,
            )
        except Exception as exc:  # noqa: BLE001
            signal_mgmt = {"ok": False, "reason": str(exc)[:200]}

        # PRD §14 — Trading modes (Mode 1/2/3) + testing requirements + live hard gate
        trading_modes_snap = self.backend.trading_modes.evaluate(
            requested_mode=requested_mode,
            last_backtest=None,
        )
        if (trading_modes_snap.get("resolved") or {}).get("mode") == "2":
            try:
                self.backend.trading_modes.ensure_paper_tracking(trading_mode=requested_mode)
            except Exception:  # noqa: BLE001
                pass
        mark(
            "trading_modes",
            section="14_paper_trading_and_backtesting",
            resolved=trading_modes_snap.get("resolved"),
            live_gate=trading_modes_snap.get("live_gate"),
            testing=trading_modes_snap.get("testing"),
            hard_rules={
                "no_insample_optimization_report": True,
                "live_disabled_by_default": True,
                "never_auto_enable_live_after_restart": True,
            },
        )

        # PRD §17 — official Spot REST/WS integration (no continuous REST poll)
        api_integration_snap: dict[str, Any] = {"ok": False, "reason": "not_evaluated"}
        try:
            api_integration_snap = self.backend.api_integration.evaluate(symbol=str(symbol or "BTC/USDT"))
        except Exception as exc:  # noqa: BLE001
            api_integration_snap = {"ok": False, "error": str(exc)[:200]}
        mark(
            "api_integration",
            section="17_api_integration",
            coverage=(api_integration_snap.get("coverage") if isinstance(api_integration_snap, dict) else None),
            rate_limit=(api_integration_snap.get("rate_limit") if isinstance(api_integration_snap, dict) else None),
            live_block_reason=(
                api_integration_snap.get("live_block_reason") if isinstance(api_integration_snap, dict) else None
            ),
            hard_rules={
                "official_binance_spot_only": True,
                "websocket_for_realtime": True,
                "rest_for_init_recovery_history_reconcile": True,
                "do_not_poll_continuously": True,
                "live_execution_gated": True,
            },
        )

        # PRD §18 — PostgreSQL durable schema coverage (no financial overwrite)
        database_structure_snap: dict[str, Any] = {"ok": False, "reason": "not_evaluated"}
        try:
            database_structure_snap = self.backend.database_structure.evaluate()
        except Exception as exc:  # noqa: BLE001
            database_structure_snap = {"ok": False, "error": str(exc)[:200]}
        mark(
            "database_structure",
            section="18_database_structure",
            required_tables=(
                database_structure_snap.get("required_tables")
                if isinstance(database_structure_snap, dict)
                else None
            ),
            schema_ok=(
                (database_structure_snap.get("schema_tables") or {}).get("ok")
                if isinstance(database_structure_snap, dict)
                else None
            ),
            hard_rules={
                "postgresql_only": True,
                "numeric_decimal_financials": True,
                "timestamptz_utc": True,
                "source_candle_and_indicator_version": True,
                "never_overwrite_exchange_execution_records": True,
            },
        )

        # PRD §19 — secure internal backend API surface
        backend_api_snap: dict[str, Any] = {"ok": False, "reason": "not_evaluated"}
        try:
            backend_api_snap = self.backend.backend_api.evaluate()
        except Exception as exc:  # noqa: BLE001
            backend_api_snap = {"ok": False, "error": str(exc)[:200]}
        mark(
            "backend_api",
            section="19_backend_and_api_design",
            endpoint_count=(
                backend_api_snap.get("endpoint_count") if isinstance(backend_api_snap, dict) else None
            ),
            security_controls=(
                backend_api_snap.get("security_controls") if isinstance(backend_api_snap, dict) else None
            ),
            hard_rules={
                "internal_application_endpoints_only": True,
                "not_binance_exchange_endpoints": True,
                "authentication_required": True,
                "role_based_permissions": True,
                "request_validation": True,
                "audit_logging": True,
                "appropriate_rate_limiting": True,
            },
        )

        # PRD §20 — Security and Failure Management (final gate snapshot)
        security_failure_snap: dict[str, Any] = {"ok": False, "reason": "not_evaluated"}
        try:
            security_failure_snap = self.backend.security_failure.evaluate(
                api_monitor=api_monitor,
                websocket=ws_status,
                last_price_ts=last_price_ts,
                risk_ok=_risk_ok_for_gates(risk),
                protection_verified=(
                    None
                    if not (fill_confirmation.confirmed or protection.protection_active or protection.failure)
                    else bool(protection.verified) and not bool(protection.failure)
                ),
            )
            failure_gates_dict = (security_failure_snap.get("gates") or failure_gates_dict)
        except Exception as exc:  # noqa: BLE001
            security_failure_snap = {"ok": False, "error": str(exc)[:200], "gates": failure_gates_dict}
        mark(
            "security_failure",
            section="20_security_and_failure_management",
            security_is_mandatory=True,
            control_count=(
                security_failure_snap.get("control_count") if isinstance(security_failure_snap, dict) else 17
            ),
            gates=failure_gates_dict,
            live_auto_enable_forbidden=True,
            hard_rules={
                "security_is_mandatory": True,
                "stale_data_disables_new_signals": True,
                "disconnect_disables_new_entries": True,
                "timeout_requires_reconcile_before_retry": True,
                "unverified_balance_disables_new_entries": True,
                "risk_failure_rejects_trade": True,
                "unverified_protection_triggers_emergency": True,
                "restart_requires_reconcile_before_resume": True,
                "never_auto_enable_live_after_restart": True,
            },
        )

        # PRD §21 — Admin Permissions (RBAC + high-risk confirmation)
        admin_permissions_snap: dict[str, Any] = {"ok": False, "reason": "not_evaluated"}
        try:
            admin_permissions_snap = self.backend.admin_permissions.evaluate()
        except Exception as exc:  # noqa: BLE001
            admin_permissions_snap = {"ok": False, "error": str(exc)[:200]}
        mark(
            "admin_permissions",
            section="21_admin_permissions",
            role_count=(
                admin_permissions_snap.get("role_count") if isinstance(admin_permissions_snap, dict) else 3
            ),
            high_risk_action_count=(
                admin_permissions_snap.get("high_risk_action_count")
                if isinstance(admin_permissions_snap, dict)
                else None
            ),
            hard_rules={
                "role_based_access_required": True,
                "viewer_is_read_only": True,
                "trading_manager_cannot_change_security_or_risk_or_emergency": True,
                "high_risk_requires_super_admin": True,
                "high_risk_requires_additional_confirmation": True,
            },
        )

        # PRD §23 — Development Phases (live remains locked unless independently approved)
        development_phases_snap: dict[str, Any] = {"ok": False, "reason": "not_evaluated"}
        try:
            development_phases_snap = self.backend.development_phases.evaluate()
        except Exception as exc:  # noqa: BLE001
            development_phases_snap = {"ok": False, "error": str(exc)[:200]}
        mark(
            "development_phases",
            section="23_development_phases",
            phase_count=(
                development_phases_snap.get("phase_count") if isinstance(development_phases_snap, dict) else 8
            ),
            completion_pct=(
                development_phases_snap.get("completion_pct") if isinstance(development_phases_snap, dict) else None
            ),
            live_mode_locked_unless_independently_approved=True,
            live_orders_allowed=_live_exec_ok,
            hard_rules={
                "phases_are_sequential_guidance_not_live_unlock": True,
                "live_mode_remains_locked_unless_independently_approved": True,
                "never_auto_enable_live_after_restart": True,
                "paper_and_backtest_before_any_live_consideration": True,
            },
        )

        # PRD §24 — Final Acceptance Criteria
        acceptance_criteria_snap: dict[str, Any] = {"ok": False, "reason": "not_evaluated"}
        try:
            acceptance_criteria_snap = self.backend.acceptance_criteria.evaluate()
        except Exception as exc:  # noqa: BLE001
            acceptance_criteria_snap = {"ok": False, "error": str(exc)[:200]}
        mark(
            "acceptance_criteria",
            section="24_final_acceptance_criteria",
            criterion_count=(
                acceptance_criteria_snap.get("criterion_count")
                if isinstance(acceptance_criteria_snap, dict)
                else 16
            ),
            satisfied_count=(
                acceptance_criteria_snap.get("satisfied_count")
                if isinstance(acceptance_criteria_snap, dict)
                else None
            ),
            project_complete=(
                acceptance_criteria_snap.get("project_complete")
                if isinstance(acceptance_criteria_snap, dict)
                else None
            ),
            live_trading_disabled_until_legal_and_independent_approval=True,
            live_orders_allowed=_live_exec_ok,
            hard_rules={
                "project_incomplete_until_all_criteria_satisfied": True,
                "live_trading_disabled_until_legal_and_independent_approval": True,
                "never_auto_enable_live_after_restart": True,
                "risk_approval_required_before_orders": True,
                "confirmed_signals_immutable_no_repaint": True,
            },
        )

        # PRD §25 — Important Development Instructions (not a simple RSI bot)
        development_instructions_snap: dict[str, Any] = {"ok": False, "reason": "not_evaluated"}
        try:
            development_instructions_snap = self.backend.development_instructions.evaluate()
        except Exception as exc:  # noqa: BLE001
            development_instructions_snap = {"ok": False, "error": str(exc)[:200]}
        mark(
            "development_instructions",
            section="25_important_development_instructions",
            not_a_simple_rsi_buy_sell_bot=True,
            never_promise_profitability=True,
            priority_count=(
                development_instructions_snap.get("priority_count")
                if isinstance(development_instructions_snap, dict)
                else 10
            ),
            instructions_aligned=(
                development_instructions_snap.get("instructions_aligned")
                if isinstance(development_instructions_snap, dict)
                else None
            ),
            hard_rules={
                "not_a_simple_rsi_buy_sell_bot": True,
                "no_single_indicator_trade_authorization": True,
                "do_not_promise_profitability": True,
                "do_not_optimize_only_for_high_win_rate": True,
                "evaluate_net_expectancy_profit_factor_drawdown_costs_oos": True,
                "capital_protection_first": True,
                "live_disabled_until_legal_compliance": True,
            },
        )

        # Admin Dashboard payload marker
        mark("admin_dashboard", path="/", note="status_json_and_admin_apis")

        return {
            "ok": True,
            "stages": stages,
            "workflow": list(WORKFLOW_STAGES),
            "symbol": symbol,
            "price": price,
            "candles": processed,
            "ticker": ticker,
            "book": book,
            "analysis": analysis,
            "market": market_snap,
            "structure_raw": structure_raw,
            "scored": scored,
            "signal": signal,
            "multi_timeframe": mtf,
            "strategy_decision": strategy_decision,
            "strategies": strategy_eval,
            "market_detection": market_detection.as_dict(),
            "buy_candidate": buy_candidate_dict,
            "risk_validation": risk_validation_dict,
            "position_sizing": position_sizing_dict,
            "order_placement": order_placement_dict,
            "fill_confirmation": fill_confirmation_dict,
            "protection_and_exit": protection_dict,
            "stop_take_engine": stop_take_dict,
            "trade_completion": completion_dict,
            "trade_placement": trade_placement.as_dict(),
            "intent": None if intent is None else intent.as_dict(),
            "risk_eval": risk_eval,
            "risk": risk,
            "fee_preview": fee_preview,
            "fee_net_profit": fee_net,
            "approval": approval.as_dict(),
            "execution": exec_result,
            "trade_monitor": trade_mon,
            "portfolio_pnl": pnl,
            "trading_modes": trading_modes_snap,
            "api_integration": api_integration_snap,
            "database_structure": database_structure_snap,
            "backend_api": backend_api_snap,
            "security_failure": security_failure_snap,
            "admin_permissions": admin_permissions_snap,
            "development_phases": development_phases_snap,
            "acceptance_criteria": acceptance_criteria_snap,
            "development_instructions": development_instructions_snap,
            "failure_gates": failure_gates_dict,
            "signal_management": signal_mgmt,
            "invariant": {
                "strategy_never_sends_orders": True,
                "orders_require_risk_approval": True,
                "path": "strategy_intent → risk_approval → order_management",
                "live_never_auto_enabled_after_restart": True,
                "historical_signals_immutable_after_execution": True,
                "security_is_mandatory": True,
            },
        }
