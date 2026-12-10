"""AI Decision Engine — multi-confirm setup evaluation (no single-signal places)."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.analysis.candle_behavior import HTF_MAP, analyze_candle_behavior
from ai_futures_pro.analysis.candle_engine import CandleReport, analyze_symbol
from ai_futures_pro.analysis.multi_timeframe import analyze_multi_timeframe
from ai_futures_pro.candles.engine import CandleEngine, CandleSeries
from ai_futures_pro.futures_intel.heatmap import build_liquidation_heatmap
from ai_futures_pro.liquidity.engine import LiquidityEngine
from ai_futures_pro.order_flow.engine import OrderFlowEngine
from ai_futures_pro.price_action.engine import PriceActionEngine
from ai_futures_pro.technical.engine import TechnicalEngine


_BULL = {
    "structure_bull",
    "candle_bull",
    "zone_demand",
    "volume",
    "pattern_bull",
    "liquidity_bull",
    "tech_trend_bull",
    "tech_momentum_bull",
    "tech_volume_price_bull",
    "mtf_align_long",
    "spot_freq_surge_bull",
}
_BEAR = {
    "structure_bear",
    "candle_bear",
    "zone_supply",
    "volume",
    "pattern_bear",
    "liquidity_bear",
    "tech_trend_bear",
    "tech_momentum_bear",
    "tech_volume_price_bear",
    "mtf_align_short",
    "spot_freq_surge_bear",
}
# Raw TA confirms replaced by feature-selected tech_* families
_DROP_WHEN_TECH = {
    "momentum_bull",
    "momentum_bear",
    "macd_bull",
    "macd_bear",
}


class AIDecisionEngine:
    name = "ai_decision_engine"

    def __init__(
        self,
        *,
        min_confirmations: int = 3,
        candle: CandleEngine | None = None,
        technical: TechnicalEngine | None = None,
        price_action: PriceActionEngine | None = None,
        liquidity: LiquidityEngine | None = None,
        order_flow: OrderFlowEngine | None = None,
        ai_models: Any | None = None,
    ):
        self.min_confirmations = min_confirmations
        self.candle = candle or CandleEngine()
        self.technical = technical or TechnicalEngine()
        self.price_action = price_action or PriceActionEngine()
        self.liquidity = liquidity or LiquidityEngine()
        self.order_flow = order_flow or OrderFlowEngine()
        self.ai_models = ai_models

    def evaluate(
        self,
        series: CandleSeries,
        *,
        futures_intel: dict[str, Any] | None = None,
        htf_series: CandleSeries | None = None,
        mtf_series: dict[str, CandleSeries] | None = None,
        spot_trade_freq: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        closed = self.candle.closed_bars(series)
        htf_closed = self.candle.closed_bars(htf_series) if htf_series is not None else None
        kl = self.candle.to_klines(closed)
        tech = self.technical.compute(closed)
        pa = self.price_action.analyze(closed, htf_series=htf_closed)
        structure = pa.get("structure") or {}
        liq = self.liquidity.detect(closed, structure=structure)
        oflow = self.order_flow.compute(closed)
        behavior = analyze_candle_behavior(closed, htf_series=htf_closed)
        stf = spot_trade_freq if isinstance(spot_trade_freq, dict) else {}
        mtf_map: dict[str, CandleSeries] = {}
        if mtf_series:
            for tf, s in mtf_series.items():
                mtf_map[tf] = self.candle.closed_bars(s)
        # Prefer explicit MTF stack; fall back so primary/htf still feed hierarchy slots
        if closed.timeframe not in mtf_map:
            mtf_map[closed.timeframe] = closed
        if htf_closed is not None and htf_closed.timeframe not in mtf_map:
            mtf_map[htf_closed.timeframe] = htf_closed
        mtf = analyze_multi_timeframe(mtf_map)

        rep: CandleReport = analyze_symbol(
            closed.symbol,
            kl,
            timeframe=closed.timeframe,
            min_confirmations=self.min_confirmations,
            futures_intel=futures_intel,
            candle_behavior=behavior,
        )
        out = rep.to_dict()
        # Advanced entry: analysis already dropped forming bars
        out["analysis_on_closed_bars"] = True
        out["primary_candle_closed"] = True
        out["entry_candle_closed"] = any(
            str(tf).lower() == "5m" for tf in mtf_map.keys()
        )
        out["primary_open_time"] = (
            closed.open_times[-1] if closed.open_times else None
        )
        for tf, s in mtf_map.items():
            if str(tf).lower() == "5m" and s.open_times:
                out["entry_open_time"] = s.open_times[-1]
                break
        confs: list[dict[str, Any]] = [
            c if isinstance(c, dict) else {"name": getattr(c, "name", ""), "ok": getattr(c, "ok", False), "detail": getattr(c, "detail", "")}
            for c in (out.get("confirmations") or [])
        ]

        # Drop raw correlated TA — Step 3.4 families replace them
        confs = [c for c in confs if c.get("name") not in _DROP_WHEN_TECH]

        # Step 3.4 feature-selected technical families (one vote each)
        fs = tech.get("feature_selection") or {}
        for fam, fv in (fs.get("family_votes") or {}).items():
            if fam == "volatility":
                continue
            if fv.get("side") == "bull":
                confs.append(
                    {"name": f"tech_{fam}_bull", "ok": True, "detail": f"primary={fv.get('primary')}"}
                )
            elif fv.get("side") == "bear":
                confs.append(
                    {"name": f"tech_{fam}_bear", "ok": True, "detail": f"primary={fv.get('primary')}"}
                )

        # Step 3.3 liquidity confirm only after sweep + structure
        sc = liq.get("structure_confirmation") or {}
        if liq.get("entry_eligible") and sc.get("confirmed"):
            bull_sw = any(s.get("side") == "bullish_sweep" for s in (liq.get("sweeps") or []))
            bear_sw = any(s.get("side") == "bearish_sweep" for s in (liq.get("sweeps") or []))
            if bull_sw:
                confs.append(
                    {"name": "liquidity_bull", "ok": True, "detail": "ssl_sweep+structure_confirmation"}
                )
            elif bear_sw:
                confs.append(
                    {"name": "liquidity_bear", "ok": True, "detail": "bsl_sweep+structure_confirmation"}
                )
        else:
            confs.append(
                {
                    "name": "liquidity",
                    "ok": False,
                    "detail": "level_touch_alone_never_places"
                    if liq.get("touch_only_blocked")
                    else str((sc.get("reasons") or ["no_confirmed_sweep"])[:2]),
                }
            )

        # Step 3.5 multi-timeframe alignment (one confirmation; counter-trend flagged)
        mtf_cls = mtf.get("classification") or {}
        if mtf_cls.get("alignment") == "aligned_trend" and mtf_cls.get("opportunity") == "LONG":
            confs.append(
                {
                    "name": "mtf_align_long",
                    "ok": True,
                    "detail": " · ".join(mtf_cls.get("narrative") or ["1D→5M aligned"]),
                }
            )
        elif mtf_cls.get("alignment") == "aligned_trend" and mtf_cls.get("opportunity") == "SHORT":
            confs.append(
                {
                    "name": "mtf_align_short",
                    "ok": True,
                    "detail": " · ".join(mtf_cls.get("narrative") or ["1D→5M aligned"]),
                }
            )
        elif mtf_cls.get("counter_trend"):
            confs.append(
                {
                    "name": "mtf_counter_trend",
                    "ok": False,
                    "detail": f"risk_class={mtf_cls.get('risk_class')} · "
                    + " · ".join(mtf_cls.get("narrative") or []),
                }
            )
        else:
            confs.append(
                {
                    "name": "mtf",
                    "ok": False,
                    "detail": f"alignment={mtf_cls.get('alignment')} opportunity={mtf_cls.get('opportunity')}",
                }
            )

        # Spot trade-frequency (≥3× baseline) — breakout tape confirm (not alone).
        # Directional aggressor only before side pick; mixed applied after decision.
        stf_surge = bool(stf.get("surge"))
        stf_aggr = str(stf.get("aggressor") or "")
        stf_detail = (
            f"spot_tps={stf.get('current_tps')} "
            f"base={stf.get('baseline_tps')} "
            f"x{stf.get('ratio')} aggr={stf_aggr}"
        )
        if stf_surge and stf_aggr == "buyers":
            confs.append(
                {"name": "spot_freq_surge_bull", "ok": True, "detail": stf_detail}
            )
        elif stf_surge and stf_aggr == "sellers":
            confs.append(
                {"name": "spot_freq_surge_bear", "ok": True, "detail": stf_detail}
            )
        elif stf.get("ok") and not stf_surge:
            confs.append(
                {
                    "name": "spot_freq_surge",
                    "ok": False,
                    "detail": (
                        f"no_surge tps={stf.get('current_tps')} "
                        f"base={stf.get('baseline_tps')} x{stf.get('ratio')}"
                    ),
                }
            )

        side_bull = sum(1 for c in confs if c.get("ok") and c.get("name") in _BULL)
        side_bear = sum(1 for c in confs if c.get("ok") and c.get("name") in _BEAR)
        if side_bull >= self.min_confirmations and side_bull > side_bear:
            decision, score = "LONG", min(99.0, 55 + side_bull * 8)
            reasons = [f"multi_confirm_long={side_bull}", "feature_selected_technicals", "mtf_hierarchy"]
        elif side_bear >= self.min_confirmations and side_bear > side_bull:
            decision, score = "SHORT", min(99.0, 55 + side_bear * 8)
            reasons = [f"multi_confirm_short={side_bear}", "feature_selected_technicals", "mtf_hierarchy"]
        else:
            decision, score = "WAIT", 50.0
            reasons = [
                f"need>={self.min_confirmations}_independent confirms (bull={side_bull} bear={side_bear})",
                "feature_selected_technicals",
                "mtf_hierarchy",
            ]

        # Higher timeframe conflict → WAIT (user entry filter; not a reverse signal).
        if (
            mtf_cls.get("counter_trend")
            or mtf_cls.get("alignment") in {"counter_trend", "ltf_against_htf", "conflict"}
        ) and decision in {"LONG", "SHORT"}:
            reasons.append("htf_conflict_wait")
            reasons.append(f"mtf_alignment={mtf_cls.get('alignment')}")
            decision, score = "WAIT", min(float(score), 55.0)

        boost = 0.0
        pc = behavior.get("pattern_context") or {}
        if pc.get("usable"):
            if decision == "LONG" and pc.get("bias") == "bull":
                boost += min(6.0, float(pc.get("score") or 0) / 20.0)
            elif decision == "SHORT" and pc.get("bias") == "bear":
                boost += min(6.0, float(pc.get("score") or 0) / 20.0)
        if liq.get("entry_eligible"):
            if decision == "LONG" and any(s.get("side") == "bullish_sweep" for s in (liq.get("sweeps") or [])):
                boost += 5
            if decision == "SHORT" and any(s.get("side") == "bearish_sweep" for s in (liq.get("sweeps") or [])):
                boost += 5
        if oflow.get("buy_pressure") and decision == "LONG":
            boost += 2
        if (not oflow.get("buy_pressure")) and decision == "SHORT":
            boost += 2
        if stf_surge and decision == "LONG" and stf_aggr in {"buyers", "mixed", ""}:
            boost += 5
            reasons.append("spot_trade_freq_surge_confirm")
            if stf_aggr == "mixed" and not any(
                c.get("name") == "spot_freq_surge_bull" for c in confs
            ):
                confs.append(
                    {
                        "name": "spot_freq_surge_bull",
                        "ok": True,
                        "detail": stf_detail + " · mixed_after_side",
                    }
                )
        if stf_surge and decision == "SHORT" and stf_aggr in {"sellers", "mixed", ""}:
            boost += 5
            reasons.append("spot_trade_freq_surge_confirm")
            if stf_aggr == "mixed" and not any(
                c.get("name") == "spot_freq_surge_bear" for c in confs
            ):
                confs.append(
                    {
                        "name": "spot_freq_surge_bear",
                        "ok": True,
                        "detail": stf_detail + " · mixed_after_side",
                    }
                )
        # Mild boost from selected tech family majority (not raw indicator pile-on)
        ts = tech.get("tech_score") or {}
        if decision == "LONG" and ts.get("bias") == "bull":
            boost += min(4.0, float(ts.get("bull_families") or 0))
        if decision == "SHORT" and ts.get("bias") == "bear":
            boost += min(4.0, float(ts.get("bear_families") or 0))
        if decision == "LONG" and mtf_cls.get("alignment") == "aligned_trend" and mtf_cls.get("opportunity") == "LONG":
            boost += 4
        if decision == "SHORT" and mtf_cls.get("alignment") == "aligned_trend" and mtf_cls.get("opportunity") == "SHORT":
            boost += 4

        # Step 4.1 futures data — soft score only (collection step; never places alone)
        fi = futures_intel or {}
        taker = fi.get("taker_buy_sell") or {}
        cvd_fi = fi.get("cvd") or {}
        book = fi.get("order_book") or {}
        special = fi.get("special_signals") or {}
        if decision == "LONG":
            if taker.get("aggressor") == "buyers":
                boost += 2
            if cvd_fi.get("bias") == "buy":
                boost += 2
            if book.get("side") == "bid_heavy":
                boost += 1
        if decision == "SHORT":
            if taker.get("aggressor") == "sellers":
                boost += 2
            if cvd_fi.get("bias") == "sell":
                boost += 2
            if book.get("side") == "ask_heavy":
                boost += 1
        dq = fi.get("data_quality") or {}
        confs.append(
            {
                "name": "futures_data",
                "ok": bool(fi.get("collected")) and not dq.get("cancel_signal"),
                "detail": f"collected={len(fi.get('collected') or [])} status={fi.get('status')}",
            }
        )
        # Step 4.4 data quality — missing critical futures data cancels signal (no inventing)
        if dq.get("cancel_signal") or fi.get("cancel_signal"):
            confs.append(
                {
                    "name": "data_quality",
                    "ok": False,
                    "detail": "missing_critical="
                    + ",".join(dq.get("missing_critical") or ["unknown"])
                    + " · no_estimate_fill",
                }
            )
        else:
            confs.append(
                {
                    "name": "data_quality",
                    "ok": True,
                    "detail": f"sources_up={sum(1 for s in (dq.get('sources') or {}).values() if s.get('api_availability')=='up')}",
                }
            )
        # Step 4.2 special signals — context only; never a place confirmation
        primary_sig = special.get("primary") or {}
        crowd = special.get("crowding_risks") or []
        if primary_sig:
            confs.append(
                {
                    "name": "special_signal_context",
                    "ok": False,
                    "detail": f"{primary_sig.get('condition')} → {primary_sig.get('interpretation')} (context_not_entry)",
                }
            )
        else:
            confs.append(
                {
                    "name": "special_signal_context",
                    "ok": False,
                    "detail": "no_active_price_oi_or_funding_combo",
                }
            )
        # Crowding soft demote when fighting crowded side
        if decision == "LONG" and "long_crowding" in crowd:
            boost -= 4
            reasons.append("long_crowding_risk_context")
        if decision == "SHORT" and "short_crowding" in crowd:
            boost -= 4
            reasons.append("short_crowding_risk_context")
        # Supportive context mild boost (still not a place vote)
        if decision == "LONG" and primary_sig.get("id") == "price_up_oi_up":
            boost += 2
            reasons.append("price_oi_trend_support_context")
        if decision == "SHORT" and primary_sig.get("id") == "price_down_oi_up":
            boost += 2
            reasons.append("price_oi_new_shorts_context")

        # Step 4.3 liquidation heatmap — estimated magnets; never places alone
        atr_now = float(
            (tech.get("indicators") or {}).get("atr14")
            or (tech.get("atr") if isinstance(tech.get("atr"), (int, float)) else 0)
            or (closed.closes[-1] * 0.01 if closed.closes else 0)
        )
        fund_rate = None
        if isinstance(fi.get("funding"), dict):
            fund_rate = fi["funding"].get("last_funding_rate")
        heatmap = build_liquidation_heatmap(
            float(closed.closes[-1]) if closed.closes else 0.0,
            atr=atr_now,
            highs=list(closed.highs),
            lows=list(closed.lows),
            bsl_level=(liq.get("buy_side_liquidity") or {}).get("level"),
            ssl_level=(liq.get("sell_side_liquidity") or {}).get("level"),
            structure=structure,
            special_signals=special,
            funding_rate=fund_rate,
            sweeps=liq.get("sweeps") or [],
            structure_confirmation=sc,
            coinglass_heatmap=(fi.get("coinglass") or {}).get("liquidation_heatmap")
            if isinstance(fi.get("coinglass"), dict)
            else None,
        )
        assess = heatmap.get("assessment") or {}
        rev = heatmap.get("reversal") or {}
        confs.append(
            {
                "name": "liquidation_heatmap",
                "ok": False,
                "detail": (
                    f"dir={assess.get('likely_direction')} "
                    f"sweep_p={assess.get('sweep_probability')} "
                    f"reversal_ready={rev.get('reversal_ready')} "
                    f"(estimated_not_real_book)"
                ),
            }
        )
        # Soft context only when already sided + reversal ready after sweep
        if decision == "LONG" and rev.get("reversal_ready") and any(
            s.get("side") == "bullish_sweep" for s in (liq.get("sweeps") or [])
        ):
            boost += 3
            reasons.append("heatmap_ssl_sweep_reversal_context")
        if decision == "SHORT" and rev.get("reversal_ready") and any(
            s.get("side") == "bearish_sweep" for s in (liq.get("sweeps") or [])
        ):
            boost += 3
            reasons.append("heatmap_bsl_sweep_reversal_context")

        # Hard cancel: never place / keep LONG|SHORT when critical futures data missing
        signal_cancelled = bool(dq.get("cancel_signal") or fi.get("cancel_signal"))
        if signal_cancelled and decision in {"LONG", "SHORT"}:
            decision = "WAIT"
            score = 40.0
            boost = 0.0
            reasons = [
                "signal_cancelled_missing_critical_futures_data",
                f"missing={dq.get('missing_critical')}",
                "no_estimate_fill",
            ]

        out["confirmations"] = confs
        out["decision"] = decision
        out["score"] = min(99.0, float(score) + boost)
        out["reasons"] = reasons
        out["signal_cancelled"] = signal_cancelled
        out["layers"] = {
            "technical": tech,
            "price_action": pa,
            "liquidity": liq,
            "smart_money": {
                "buy_side_liquidity": liq.get("buy_side_liquidity"),
                "sell_side_liquidity": liq.get("sell_side_liquidity"),
                "order_blocks": liq.get("order_blocks"),
                "fair_value_gaps": liq.get("fair_value_gaps"),
                "imbalances": liq.get("imbalances"),
                "supply_zone": liq.get("supply_zone"),
                "demand_zone": liq.get("demand_zone"),
                "premium_discount": liq.get("premium_discount"),
                "structure_confirmation": sc,
                "entry_eligible": liq.get("entry_eligible"),
            },
            "order_flow": oflow,
            "spot_trade_freq": stf,
            "candle_behavior": behavior,
            "multi_timeframe": mtf,
            "futures_intel": fi,
            "futures_data": fi.get("fields") or {},
            "special_signals": special,
            "liquidation_heatmap": heatmap,
            "data_quality": dq,
            "candle_closed": closed.closed,
            "htf": {
                "timeframe": HTF_MAP.get(closed.timeframe, "1h"),
                "bias": behavior.get("htf_bias"),
                "available": htf_closed is not None,
            },
        }
        out["anatomy"] = behavior.get("anatomy") or out.get("anatomy")
        out["patterns"] = behavior.get("patterns") or []
        out["pattern_context"] = pc
        out["structure"] = structure or out.get("structure")
        out["market_structure"] = pa.get("market_structure") or structure
        out["liquidity"] = liq
        out["smart_money"] = out["layers"]["smart_money"]
        out["technical"] = tech
        out["multi_timeframe"] = mtf
        out["order_flow"] = oflow
        out["spot_trade_freq"] = stf
        out["futures_intel"] = fi
        out["futures_data"] = fi.get("fields") or {}
        out["special_signals"] = special
        out["liquidation_heatmap"] = heatmap
        out["data_quality"] = dq
        out["risk_class"] = mtf_cls.get("risk_class")
        out["risk_size_mult"] = mtf_cls.get("risk_size_mult", 1.0)

        # Confirm-derived score kept for audit; Step 5.2 AI model becomes primary score
        confirm_score = min(99.0, float(score) + boost)
        out["confirm_score"] = confirm_score
        out["decision"] = decision
        out["signal_cancelled"] = signal_cancelled

        from ai_futures_pro.decision.scoring import compute_ai_score

        ai_score = compute_ai_score(out, decision=decision)
        out["ai_score"] = ai_score
        out["scoring"] = ai_score
        out["score"] = float(ai_score["total"])

        # Step 5.3 — classify setup + structured trade decision output
        from ai_futures_pro.decision.trade_decision import build_trade_decision

        trade_decision = build_trade_decision(out)
        out["trade_decision"] = trade_decision
        out["setup_score"] = trade_decision.get("setup_score")
        out["classification"] = trade_decision.get("classification")
        out["classification_label"] = trade_decision.get("classification_label")
        out["market_trend"] = trade_decision.get("market_trend")
        out["entry_confirmation"] = trade_decision.get("entry_confirmation")
        out["risk_reward"] = trade_decision.get("risk_reward")
        out["invalidation"] = trade_decision.get("invalidation")
        # Merge human reasons (keep engine reasons too)
        td_reasons = list(trade_decision.get("reasons") or [])
        for r in td_reasons:
            if r not in reasons:
                reasons.append(r)
        out["reasons"] = reasons

        # Phase 5 — attach trade-worthiness for scanner selection
        from ai_futures_pro.scanner.rank import score_trade_worthiness

        worth = score_trade_worthiness(
            {
                "decision": decision,
                "score": out["score"],
                "confirm_score": confirm_score,
                "ai_score": ai_score,
                "trade_decision": trade_decision,
                "signal_cancelled": signal_cancelled,
                "risk_class": mtf_cls.get("risk_class"),
                "multi_timeframe": mtf,
                "confirmations": confs,
                "data_quality": dq,
                "futures_intel": fi,
                "special_signals": special,
            }
        )
        # 5.3 classification is authoritative for should_trade when present
        if trade_decision.get("should_trade") is not None:
            worth = dict(worth)
            worth["should_trade"] = bool(trade_decision["should_trade"])
            worth["classification"] = trade_decision.get("classification")
            if trade_decision["should_trade"]:
                why = list(worth.get("why") or [])
                why.append(f"classification_{trade_decision.get('classification')}")
                worth["why"] = why
            else:
                why_not = list(worth.get("why_not") or [])
                why_not.append(
                    f"classification_{trade_decision.get('classification')}_not_tradeable"
                )
                worth["why_not"] = why_not
        out["trade_worthiness"] = worth
        out["should_trade"] = worth.get("should_trade")

        # Step 5.4 — Rule / ML / Ensemble + calibrated probability
        if self.ai_models is not None:
            model_out = self.ai_models.predict(out)
        else:
            from ai_futures_pro.models.engine import AIModelEngine

            model_out = AIModelEngine().predict(out)
        out["ai_models"] = model_out
        out["model_prediction"] = model_out.get("primary")
        out["raw_probability"] = (model_out.get("primary") or {}).get("raw_probability")
        out["calibrated_probability"] = (model_out.get("primary") or {}).get(
            "calibrated_probability"
        )
        out["probability_calibrated"] = bool(
            (model_out.get("primary") or {}).get("calibrated")
        )

        out["engine"] = "ai_decision_v5_phase5"
        out["phase"] = 5
        out["step"] = "5.4"
        out["steps"] = [
            "3.1",
            "3.2",
            "3.3",
            "3.4",
            "3.5",
            "4.1",
            "4.2",
            "4.3",
            "4.4",
            "5",
            "5.1",
            "5.2",
            "5.3",
            "5.4",
        ]
        out["rules"] = [
            "pattern_alone_never_places",
            "level_touch_alone_never_places",
            "liquidity_sweep_requires_structure_confirmation",
            "correlated_indicators_count_once_per_family",
            "all_indicators_together_do_not_increase_accuracy",
            "counter_trend_gets_separate_risk_class",
            "mtf_hierarchy_1d_4h_1h_15m_5m",
            "futures_data_alone_never_places",
            "special_signals_are_context_not_entry",
            "heatmap_estimated_not_real_liq_book",
            "missing_critical_futures_data_cancels_signal",
            "no_estimate_fill_for_missing_futures_data",
            "scan_ne_take_trades_idle_days_valid",
            "interval_or_select_never_every_tick",
            "engineering_weights_pending_oos_training",
            "classification_thresholds_pending_backtest",
            "score_is_not_win_probability",
            "calibrated_probability_requires_historical_outcomes",
        ]
        return out
