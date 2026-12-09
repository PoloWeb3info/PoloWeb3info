"""AI Decision Engine — multi-confirm setup evaluation (no single-signal places)."""

from __future__ import annotations

from typing import Any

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
    ) -> dict[str, Any]:
        closed = self.candle.closed_bars(series)
        kl = self.candle.to_klines(closed)
        tech = self.technical.compute(closed)
        pa = self.price_action.analyze(closed)
        liq = self.liquidity.detect(closed)
        oflow = self.order_flow.compute(closed)

        rep: CandleReport = analyze_symbol(
            closed.symbol,
            kl,
            timeframe=closed.timeframe,
            min_confirmations=self.min_confirmations,
            futures_intel=futures_intel,
        )
        # Enrich with dedicated engines (audit-friendly layers)
        out = rep.to_dict()
        out["layers"] = {
            "technical": tech,
            "price_action": pa,
            "liquidity": liq,
            "order_flow": oflow,
            "futures_intel": futures_intel or {},
            "candle_closed": closed.closed,
        }
        # Soft boost when liquidity sweep aligns with decision
        boost = 0.0
        for s in liq.get("sweeps") or []:
            if out["decision"] == "LONG" and s.get("side") == "bullish_sweep":
                boost += 3
            if out["decision"] == "SHORT" and s.get("side") == "bearish_sweep":
                boost += 3
        if oflow.get("buy_pressure") and out["decision"] == "LONG":
            boost += 2
        if (not oflow.get("buy_pressure")) and out["decision"] == "SHORT":
            boost += 2
        out["score"] = min(99.0, float(out["score"]) + boost)
        out["engine"] = "ai_decision_v2_phase2"
        return out
