"""Selective 5–10 coin scanner — idle days valid; scan ≠ take trades."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ai_futures_pro.analysis.candle_engine import CandleReport, analyze_symbol
from ai_futures_pro.market_data.binance_public import BinancePublicClient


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
    ):
        self.client = client
        self.universe_size = universe_size
        self.watchlist_size = watchlist_size
        self.min_quote = min_quote
        self.min_confirmations = min_confirmations
        self.timeframe = timeframe

    def run(self) -> ScanResult:
        universe = self.client.top_usdt_perp_by_quote_volume(
            self.universe_size, self.min_quote
        )
        reports: list[CandleReport] = []
        for row in universe:
            sym = row["symbol"]
            try:
                kl = self.client.klines(sym, self.timeframe, limit=120)
                # Liquidity/vol already filtered via universe quote volume
                # Volatility/trend handled inside analyze_symbol confirms
                rep = analyze_symbol(
                    sym,
                    kl,
                    timeframe=self.timeframe,
                    min_confirmations=self.min_confirmations,
                )
                reports.append(rep)
            except Exception as exc:  # noqa: BLE001 — keep scan resilient
                reports.append(
                    CandleReport(
                        symbol=sym,
                        timeframe=self.timeframe,
                        last_close=float(row.get("last") or 0),
                        decision="WAIT",
                        score=0.0,
                        reasons=[f"scan_error:{type(exc).__name__}"],
                    )
                )

        # Rank: actionable first by score, then WAIT by score
        actionable = [r for r in reports if r.decision in {"LONG", "SHORT"}]
        waiting = [r for r in reports if r.decision == "WAIT"]
        actionable.sort(key=lambda r: r.score, reverse=True)
        waiting.sort(key=lambda r: r.score, reverse=True)
        ranked = actionable + waiting
        top = ranked[: self.watchlist_size]
        watchlist = []
        for r in top:
            watchlist.append(
                {
                    "symbol": r.symbol,
                    "decision": r.decision,
                    "score": r.score,
                    "last_close": r.last_close,
                    "reasons": r.reasons,
                    "confirmations": [
                        {"name": c.name, "ok": c.ok, "detail": c.detail}
                        for c in r.confirmations
                    ],
                    "structure": r.structure,
                    "momentum": r.momentum,
                    "volume": r.volume,
                    "volatility": r.volatility,
                    "zones": r.zones,
                    "futures_intel": r.futures_intel,
                    "anatomy": r.anatomy,
                    "psychology": r.psychology,
                    "trade_ready": r.decision in {"LONG", "SHORT"}
                    and r.score >= 70,
                }
            )
        return ScanResult(
            watchlist=watchlist,
            universe_size=len(universe),
            scanned=len(reports),
        )
