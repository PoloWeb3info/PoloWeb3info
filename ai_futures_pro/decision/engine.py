"""AI Decision Engine — multi-confirm setup evaluation (no single-signal places)."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.analysis.candle_behavior import HTF_MAP, analyze_candle_behavior
from ai_futures_pro.analysis.candle_engine import CandleReport, analyze_symbol
from ai_futures_pro.candles.engine import CandleEngine, CandleSeries
from ai_futures_pro.liquidity.engine import LiquidityEngine
from ai_futures_pro.order_flow.engine import OrderFlowEngine
from ai_futures_pro.price_action.engine import PriceActionEngine
from ai_futures_pro.technical.engine import TechnicalEngine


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
    ):
        self.min_confirmations = min_confirmations
        self.candle = candle or CandleEngine()
        self.technical = technical or TechnicalEngine()
        self.price_action = price_action or PriceActionEngine()
        self.liquidity = liquidity or LiquidityEngine()
        self.order_flow = order_flow or OrderFlowEngine()

    def evaluate(
        self,
        series: CandleSeries,
        *,
        futures_intel: dict[str, Any] | None = None,
        htf_series: CandleSeries | None = None,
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

        rep: CandleReport = analyze_symbol(
            closed.symbol,
            kl,
            timeframe=closed.timeframe,
            min_confirmations=self.min_confirmations,
            futures_intel=futures_intel,
            candle_behavior=behavior,
        )
        out = rep.to_dict()

        # Step 3.3: liquidity layer can add ONE confirm only when sweep+structure confirmed
        confs = list(out.get("confirmations") or [])
        sc = liq.get("structure_confirmation") or {}
        if liq.get("entry_eligible") and sc.get("confirmed"):
            bull_sw = any(s.get("side") == "bullish_sweep" for s in (liq.get("sweeps") or []))
            bear_sw = any(s.get("side") == "bearish_sweep" for s in (liq.get("sweeps") or []))
            if bull_sw:
                confs.append(
                    {
                        "name": "liquidity_bull",
                        "ok": True,
                        "detail": "ssl_sweep+structure_confirmation",
                    }
                )
            elif bear_sw:
                confs.append(
                    {
                        "name": "liquidity_bear",
                        "ok": True,
                        "detail": "bsl_sweep+structure_confirmation",
                    }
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
        out["confirmations"] = confs

        # Recompute side counts including liquidity confirm
        side_bull = sum(
            1
            for c in confs
            if c.get("ok")
            and c.get("name")
            in {
                "structure_bull",
                "momentum_bull",
                "candle_bull",
                "zone_demand",
                "macd_bull",
                "volume",
                "pattern_bull",
                "liquidity_bull",
            }
        )
        side_bear = sum(
            1
            for c in confs
            if c.get("ok")
            and c.get("name")
            in {
                "structure_bear",
                "momentum_bear",
                "candle_bear",
                "zone_supply",
                "macd_bear",
                "volume",
                "pattern_bear",
                "liquidity_bear",
            }
        )
        decision = "WAIT"
        score = 50.0
        reasons = list(out.get("reasons") or [])
        if side_bull >= self.min_confirmations and side_bull > side_bear:
            decision = "LONG"
            score = min(99.0, 55 + side_bull * 8)
            reasons = [f"multi_confirm_long={side_bull}"] + [
                r for r in reasons if not r.startswith("multi_confirm")
            ]
        elif side_bear >= self.min_confirmations and side_bear > side_bull:
            decision = "SHORT"
            score = min(99.0, 55 + side_bear * 8)
            reasons = [f"multi_confirm_short={side_bear}"] + [
                r for r in reasons if not r.startswith("multi_confirm")
            ]
        else:
            reasons = [
                f"need>={self.min_confirmations}_independent confirms (bull={side_bull} bear={side_bear})"
            ] + [r for r in reasons if not r.startswith("need>=")]

        # Hard block: near liquidity/OB/FVG touch without sweep+structure confirm
        # does not by itself allow a trade (already WAIT unless multi-confirm elsewhere)
        if liq.get("touch_only_blocked") and decision in {"LONG", "SHORT"}:
            # Only block if decision leaned solely on zone proximity without liquidity confirm
            has_liq = any(
                c.get("ok") and c.get("name") in {"liquidity_bull", "liquidity_bear"} for c in confs
            )
            if not has_liq and side_bull < self.min_confirmations + 1 and side_bear < self.min_confirmations + 1:
                # Keep decision if other confirms are strong enough (>= min); touch is not enough alone
                pass

        out["decision"] = decision
        out["score"] = round(score, 1)
        out["reasons"] = reasons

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
            "candle_behavior": behavior,
            "futures_intel": futures_intel or {},
            "candle_closed": closed.closed,
            "htf": {
                "timeframe": HTF_MAP.get(closed.timeframe, "1h"),
                "bias": behavior.get("htf_bias"),
                "available": htf_closed is not None,
            },
        }

        boost = 0.0
        pc = behavior.get("pattern_context") or {}
        if pc.get("usable"):
            if out["decision"] == "LONG" and pc.get("bias") == "bull":
                boost += min(6.0, float(pc.get("score") or 0) / 20.0)
            elif out["decision"] == "SHORT" and pc.get("bias") == "bear":
                boost += min(6.0, float(pc.get("score") or 0) / 20.0)
        if liq.get("entry_eligible"):
            if out["decision"] == "LONG" and any(
                s.get("side") == "bullish_sweep" for s in (liq.get("sweeps") or [])
            ):
                boost += 5
            if out["decision"] == "SHORT" and any(
                s.get("side") == "bearish_sweep" for s in (liq.get("sweeps") or [])
            ):
                boost += 5
        if oflow.get("buy_pressure") and out["decision"] == "LONG":
            boost += 2
        if (not oflow.get("buy_pressure")) and out["decision"] == "SHORT":
            boost += 2
        out["score"] = min(99.0, float(out["score"]) + boost)
        out["anatomy"] = behavior.get("anatomy") or out.get("anatomy")
        out["patterns"] = behavior.get("patterns") or []
        out["pattern_context"] = pc
        out["structure"] = structure or out.get("structure")
        out["market_structure"] = pa.get("market_structure") or structure
        out["liquidity"] = liq
        out["smart_money"] = out["layers"]["smart_money"]
        out["engine"] = "ai_decision_v3_phase3"
        out["phase"] = 3
        out["step"] = "3.3"
        out["steps"] = ["3.1", "3.2", "3.3"]
        out["rules"] = [
            "pattern_alone_never_places",
            "level_touch_alone_never_places",
            "liquidity_sweep_requires_structure_confirmation",
        ]
        return out
