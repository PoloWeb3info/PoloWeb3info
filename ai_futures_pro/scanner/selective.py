"""Selective 5–10 coin scanner — idle days valid; scan ≠ take trades."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ai_futures_pro.analysis.candle_engine import CandleReport, analyze_symbol
from ai_futures_pro.candles.engine import CandleEngine
from ai_futures_pro.decision.engine import AIDecisionEngine
from ai_futures_pro.futures_intel.engine import FuturesIntelligenceEngine
from ai_futures_pro.market_data.binance_public import BinancePublicClient
from ai_futures_pro.market_data.engine import MarketDataEngine


@dataclass
class ScanResult:
    watchlist: list[dict[str, Any]]
    universe_size: int
    scanned: int


class SelectiveScanner:
    def __init__(
        self,
        client: BinancePublicClient,
        *,
        universe_size: int = 40,
        watchlist_size: int = 8,
        min_quote: float = 1_000_000.0,
        min_confirmations: int = 3,
        timeframe: str = "15m",
        market_data: MarketDataEngine | None = None,
        decision: AIDecisionEngine | None = None,
        futures_intel: FuturesIntelligenceEngine | None = None,
    ):
        self.client = client
        self.universe_size = universe_size
        self.watchlist_size = watchlist_size
        self.min_quote = min_quote
        self.min_confirmations = min_confirmations
        self.timeframe = timeframe
        self.market_data = market_data
        self.decision = decision
        self.futures_intel = futures_intel
        self.candle = CandleEngine()

    def run(self) -> ScanResult:
        if self.market_data:
            universe = self.market_data.universe(self.universe_size, self.min_quote)
        else:
            universe = self.client.top_usdt_perp_by_quote_volume(
                self.universe_size, self.min_quote
            )
        rows_out: list[dict[str, Any]] = []
        for row in universe:
            sym = row["symbol"]
            try:
                if self.market_data:
                    kl = self.market_data.klines(sym, self.timeframe, 120)
                else:
                    kl = self.client.klines(sym, self.timeframe, limit=120)
                intel = None
                if self.futures_intel:
                    intel = self.futures_intel.snapshot(sym)
                if self.decision:
                    series = self.candle.parse(sym, self.timeframe, kl)
                    rep_dict = self.decision.evaluate(series, futures_intel=intel)
                    rows_out.append(self._from_dict(rep_dict))
                else:
                    rep = analyze_symbol(
                        sym,
                        kl,
                        timeframe=self.timeframe,
                        min_confirmations=self.min_confirmations,
                        futures_intel=intel,
                    )
                    rows_out.append(self._from_report(rep))
            except Exception as exc:  # noqa: BLE001 — keep scan resilient
                rows_out.append(
                    {
                        "symbol": sym,
                        "decision": "WAIT",
                        "score": 0.0,
                        "last_close": float(row.get("last") or 0),
                        "reasons": [f"scan_error:{type(exc).__name__}"],
                        "confirmations": [],
                        "trade_ready": False,
                    }
                )

        actionable = [r for r in rows_out if r.get("decision") in {"LONG", "SHORT"}]
        waiting = [r for r in rows_out if r.get("decision") == "WAIT"]
        actionable.sort(key=lambda r: float(r.get("score") or 0), reverse=True)
        waiting.sort(key=lambda r: float(r.get("score") or 0), reverse=True)
        ranked = actionable + waiting
        top = ranked[: self.watchlist_size]
        return ScanResult(
            watchlist=top,
            universe_size=len(universe),
            scanned=len(rows_out),
        )

    def _from_report(self, r: CandleReport) -> dict[str, Any]:
        return {
            "symbol": r.symbol,
            "decision": r.decision,
            "score": r.score,
            "last_close": r.last_close,
            "reasons": r.reasons,
            "confirmations": [
                {"name": c.name, "ok": c.ok, "detail": c.detail} for c in r.confirmations
            ],
            "structure": r.structure,
            "momentum": r.momentum,
            "volume": r.volume,
            "volatility": r.volatility,
            "zones": r.zones,
            "futures_intel": r.futures_intel,
            "anatomy": r.anatomy,
            "psychology": r.psychology,
            "trade_ready": r.decision in {"LONG", "SHORT"} and r.score >= 70,
        }

    def _from_dict(self, r: dict[str, Any]) -> dict[str, Any]:
        layers = r.get("layers") or {}
        return {
            "symbol": r.get("symbol"),
            "decision": r.get("decision"),
            "score": r.get("score"),
            "last_close": r.get("last_close"),
            "reasons": r.get("reasons") or [],
            "confirmations": r.get("confirmations") or [],
            "structure": r.get("structure")
            or r.get("market_structure")
            or (layers.get("price_action") or {}).get("structure"),
            "market_structure": r.get("market_structure")
            or (layers.get("price_action") or {}).get("market_structure"),
            "momentum": r.get("momentum") or layers.get("technical"),
            "volume": r.get("volume"),
            "volatility": r.get("volatility"),
            "zones": r.get("zones"),
            "futures_intel": r.get("futures_intel") or layers.get("futures_intel"),
            "liquidity": layers.get("liquidity"),
            "order_flow": layers.get("order_flow"),
            "anatomy": r.get("anatomy") or (layers.get("candle_behavior") or {}).get("anatomy"),
            "patterns": r.get("patterns")
            or (layers.get("candle_behavior") or {}).get("patterns")
            or [],
            "pattern_context": r.get("pattern_context")
            or (layers.get("candle_behavior") or {}).get("pattern_context"),
            "psychology": r.get("psychology"),
            "layers": layers,
            "trade_ready": r.get("decision") in {"LONG", "SHORT"}
            and float(r.get("score") or 0) >= 70,
        }
