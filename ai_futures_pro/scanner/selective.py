"""Phase 5 — AI Selective Scanner & Decision ranking.

Two-pass, resource-aware:
  Pass 1 — light: primary candles + decision (no futures intel) across universe
  Pass 2 — deep: futures intel re-eval on top shortlist

Outputs watchlist + trade_candidates (which coins should be traded).
Scan ≠ take trades; idle / empty candidates are valid.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ai_futures_pro.analysis.candle_engine import CandleReport, analyze_symbol
from ai_futures_pro.candles.engine import CandleEngine
from ai_futures_pro.decision.engine import AIDecisionEngine
from ai_futures_pro.futures_intel.engine import FuturesIntelligenceEngine
from ai_futures_pro.market_data.binance_public import BinancePublicClient
from ai_futures_pro.market_data.engine import MarketDataEngine
from ai_futures_pro.scanner.rank import (
    MAX_TRADE_CANDIDATES,
    score_trade_worthiness,
    select_trade_candidates,
)


@dataclass
class ScanResult:
    watchlist: list[dict[str, Any]]
    universe_size: int
    scanned: int
    trade_candidates: list[dict[str, Any]] = field(default_factory=list)
    selection: dict[str, Any] = field(default_factory=dict)
    deep_scanned: int = 0
    phase: int = 5


class SelectiveScanner:
    name = "ai_selective_scanner_v1"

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
        deep_multiplier: int = 2,
        max_trade_candidates: int = MAX_TRADE_CANDIDATES,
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
        self.deep_multiplier = max(1, deep_multiplier)
        self.max_trade_candidates = max_trade_candidates

    def run(self) -> ScanResult:
        if self.market_data:
            universe = self.market_data.universe(self.universe_size, self.min_quote)
        else:
            universe = self.client.top_usdt_perp_by_quote_volume(
                self.universe_size, self.min_quote
            )

        # --- Pass 1: light scan (no futures intel / no MTF stack) ---
        light_rows: list[dict[str, Any]] = []
        for row in universe:
            sym = row["symbol"]
            try:
                kl = self._klines(sym)
                series = self.candle.parse(sym, self.timeframe, kl)
                if self.decision:
                    rep = self.decision.evaluate(series, futures_intel=None)
                    item = self._from_dict(rep, pass_name="light")
                else:
                    rep_obj = analyze_symbol(
                        sym,
                        kl,
                        timeframe=self.timeframe,
                        min_confirmations=self.min_confirmations,
                    )
                    item = self._from_report(rep_obj, pass_name="light")
                item["quote_volume"] = row.get("quote_volume")
                item["change_pct"] = row.get("change_pct")
                light_rows.append(item)
            except Exception as exc:  # noqa: BLE001
                light_rows.append(
                    {
                        "symbol": sym,
                        "decision": "WAIT",
                        "score": 0.0,
                        "last_close": float(row.get("last") or 0),
                        "reasons": [f"scan_error:{type(exc).__name__}"],
                        "confirmations": [],
                        "trade_ready": False,
                        "should_trade": False,
                        "pass": "light",
                        "trade_worthiness": {
                            "should_trade": False,
                            "priority": 0.0,
                            "why_not": [f"scan_error:{type(exc).__name__}"],
                        },
                    }
                )

        light_rows.sort(
            key=lambda r: (
                0 if r.get("decision") in {"LONG", "SHORT"} else 1,
                -float(r.get("score") or 0),
            )
        )
        deep_n = min(len(light_rows), max(self.watchlist_size * self.deep_multiplier, self.watchlist_size))
        deep_syms = {r["symbol"] for r in light_rows[:deep_n]}

        # --- Pass 2: deep futures intel on shortlist only ---
        deep_rows: list[dict[str, Any]] = []
        deep_scanned = 0
        for row in light_rows:
            sym = row["symbol"]
            if sym not in deep_syms or not self.futures_intel or not self.decision:
                # Keep light result; still attach worthiness
                tw = score_trade_worthiness(row)
                row["trade_worthiness"] = tw
                row["should_trade"] = tw["should_trade"]
                row["priority"] = tw["priority"]
                deep_rows.append(row)
                continue
            try:
                kl = self._klines(sym)
                series = self.candle.parse(sym, self.timeframe, kl)
                intel = self.futures_intel.snapshot(sym)
                rep = self.decision.evaluate(series, futures_intel=intel)
                item = self._from_dict(rep, pass_name="deep")
                item["quote_volume"] = row.get("quote_volume")
                item["change_pct"] = row.get("change_pct")
                deep_rows.append(item)
                deep_scanned += 1
            except Exception as exc:  # noqa: BLE001
                row = dict(row)
                row["reasons"] = list(row.get("reasons") or []) + [f"deep_error:{type(exc).__name__}"]
                tw = score_trade_worthiness(row)
                row["trade_worthiness"] = tw
                row["should_trade"] = False
                row["priority"] = tw["priority"]
                row["pass"] = "deep_failed"
                deep_rows.append(row)

        deep_rows.sort(
            key=lambda r: (
                0 if r.get("should_trade") else 1,
                0 if r.get("decision") in {"LONG", "SHORT"} else 1,
                -float(r.get("priority") or r.get("score") or 0),
            )
        )
        watchlist = deep_rows[: self.watchlist_size]
        selection = select_trade_candidates(
            deep_rows, max_candidates=self.max_trade_candidates
        )
        # Annotate watchlist with selection flags
        trade_set = {c["symbol"] for c in selection.get("trade_candidates") or []}
        for w in watchlist:
            w["selected_for_trade"] = w.get("symbol") in trade_set

        return ScanResult(
            watchlist=watchlist,
            universe_size=len(universe),
            scanned=len(light_rows),
            trade_candidates=list(selection.get("trade_candidates") or []),
            selection=selection,
            deep_scanned=deep_scanned,
            phase=5,
        )

    def _klines(self, symbol: str) -> list:
        if self.market_data:
            return self.market_data.klines(symbol, self.timeframe, 120)
        return self.client.klines(symbol, self.timeframe, limit=120)

    def _from_report(self, r: CandleReport, *, pass_name: str) -> dict[str, Any]:
        d = {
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
            "pass": pass_name,
            "phase": 5,
        }
        tw = score_trade_worthiness(d)
        d["trade_worthiness"] = tw
        d["should_trade"] = tw["should_trade"]
        d["priority"] = tw["priority"]
        d["trade_ready"] = tw["should_trade"]
        return d

    def _from_dict(self, r: dict[str, Any], *, pass_name: str) -> dict[str, Any]:
        layers = r.get("layers") or {}
        d = {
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
            "liquidity": layers.get("liquidity") or r.get("liquidity"),
            "order_flow": layers.get("order_flow"),
            "multi_timeframe": r.get("multi_timeframe") or layers.get("multi_timeframe"),
            "special_signals": r.get("special_signals") or layers.get("special_signals"),
            "data_quality": r.get("data_quality") or layers.get("data_quality"),
            "liquidation_heatmap": r.get("liquidation_heatmap") or layers.get("liquidation_heatmap"),
            "risk_class": r.get("risk_class"),
            "risk_size_mult": r.get("risk_size_mult"),
            "signal_cancelled": r.get("signal_cancelled"),
            "anatomy": r.get("anatomy") or (layers.get("candle_behavior") or {}).get("anatomy"),
            "patterns": r.get("patterns")
            or (layers.get("candle_behavior") or {}).get("patterns")
            or [],
            "pattern_context": r.get("pattern_context")
            or (layers.get("candle_behavior") or {}).get("pattern_context"),
            "psychology": r.get("psychology"),
            "layers": layers,
            "step": r.get("step"),
            "pass": pass_name,
            "phase": 5,
        }
        tw = score_trade_worthiness(d)
        d["trade_worthiness"] = tw
        d["should_trade"] = tw["should_trade"]
        d["priority"] = tw["priority"]
        d["trade_ready"] = tw["should_trade"]
        return d
