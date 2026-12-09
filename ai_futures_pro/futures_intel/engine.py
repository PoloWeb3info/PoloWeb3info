"""Futures Intelligence — Step 4.1 data collection + Step 4.2 special signals.

Collects OI, OI change, funding, L/S ratio, liquidations, taker buy/sell,
CVD (aggTrades), order book, and basis; then interprets Price+OI / Funding
crowding as context-only signals (never place alone). Interval / select only.
"""

from __future__ import annotations

from typing import Any

from ai_futures_pro.futures_intel.collect import (
    FIELD_MEANINGS,
    summarize_basis,
    summarize_cvd_from_agg,
    summarize_funding,
    summarize_liquidations,
    summarize_long_short,
    summarize_oi,
    summarize_order_book,
    summarize_taker,
)
from ai_futures_pro.futures_intel.signals import (
    detect_special_signals,
    price_direction_from_closes,
    price_direction_from_oi_hist,
)
from ai_futures_pro.market_data.binance_public import BinancePublicClient
from ai_futures_pro.storage.cache import MemoryCache, RedisCache


class FuturesIntelligenceEngine:
    name = "futures_intelligence"

    def __init__(
        self,
        client: BinancePublicClient,
        cache: MemoryCache | RedisCache,
        *,
        coinglass_api_key: str = "",
        ttl_sec: float = 90.0,
        period: str = "15m",
    ):
        self.client = client
        self.cache = cache
        self.coinglass_api_key = coinglass_api_key
        self.ttl_sec = ttl_sec
        self.period = period

    def snapshot(self, symbol: str) -> dict[str, Any]:
        key = f"fi:{symbol}:4.2"
        hit = self.cache.get(key)
        if hit is not None:
            return hit

        errors: dict[str, str] = {}
        prem: dict[str, Any] = {}
        oi_cur: dict[str, Any] = {}
        oi_hist: list[dict[str, Any]] = []
        fund_hist: list[dict[str, Any]] = []
        gls: list[dict[str, Any]] = []
        top_acct: list[dict[str, Any]] = []
        top_pos: list[dict[str, Any]] = []
        taker_rows: list[dict[str, Any]] = []
        depth: dict[str, Any] = {}
        trades: list[dict[str, Any]] = []
        spot_px = 0.0

        def _try(label: str, fn):
            try:
                return fn()
            except Exception as exc:  # noqa: BLE001
                errors[label] = f"{type(exc).__name__}: {exc}"[:160]
                return None

        prem = _try("premium_index", lambda: self.client.premium_index(symbol)) or {}
        oi_cur = _try("open_interest", lambda: self.client.open_interest(symbol)) or {}
        oi_hist = _try(
            "open_interest_hist",
            lambda: self.client.open_interest_hist(symbol, self.period, 30),
        ) or []
        fund_hist = _try(
            "funding_rate_hist",
            lambda: self.client.funding_rate_hist(symbol, 20),
        ) or []
        gls = _try(
            "global_ls",
            lambda: self.client.global_long_short_ratio(symbol, self.period, 30),
        ) or []
        top_acct = _try(
            "top_ls_account",
            lambda: self.client.top_long_short_account_ratio(symbol, self.period, 30),
        ) or []
        top_pos = _try(
            "top_ls_position",
            lambda: self.client.top_long_short_position_ratio(symbol, self.period, 30),
        ) or []
        taker_rows = _try(
            "taker_ls",
            lambda: self.client.taker_long_short_ratio(symbol, self.period, 30),
        ) or []
        depth = _try("depth", lambda: self.client.depth(symbol, 20)) or {}
        trades = _try("agg_trades", lambda: self.client.agg_trades(symbol, 500)) or []
        spot = _try("spot_price", lambda: self.client.spot_price(symbol)) or {}
        spot_px = float(spot.get("price") or 0) if spot else 0.0
        klines = _try(
            "klines_price",
            lambda: self.client.klines(symbol, self.period, 12),
        ) or []

        if self.coinglass_api_key:
            coinglass = {
                "status": "key_present_not_wired",
                "note": "Live CoinGlass HTTP wiring lands in a later step",
            }
        else:
            coinglass = {
                "status": "stub",
                "note": "Set COINGLASS_API_KEY for derivatives enrichment",
            }

        oi = summarize_oi(oi_cur, oi_hist)
        funding = summarize_funding(prem, fund_hist)
        long_short = summarize_long_short(gls, top_acct, top_pos)
        taker = summarize_taker(taker_rows)
        cvd = summarize_cvd_from_agg(trades)
        order_book = summarize_order_book(depth, levels=10)
        basis = summarize_basis(
            funding.get("mark_price"),
            funding.get("index_price"),
            spot_px,
        )
        liquidations = summarize_liquidations(coinglass=coinglass)

        oi_change = {
            "value": oi.get("oi_change"),
            "pct": oi.get("oi_change_pct"),
            "direction": oi.get("direction"),
            "meaning": FIELD_MEANINGS["oi_change"],
        }
        fields = {
            "open_interest": oi,
            "oi_change": oi_change,
            "funding_rate": funding,
            "long_short_ratio": long_short,
            "liquidations": liquidations,
            "taker_buy_sell": taker,
            "cvd": cvd,
            "order_book": order_book,
            "basis": basis,
        }

        collected: list[str] = []
        if oi.get("open_interest"):
            collected.append("open_interest")
        if oi.get("oi_change") is not None:
            collected.append("oi_change")
        if funding.get("mark_price") or funding.get("last_funding_rate") is not None:
            collected.append("funding_rate")
        if (long_short.get("global") or long_short.get("top_accounts") or long_short.get("top_positions")):
            collected.append("long_short_ratio")
        if liquidations.get("status") not in {None, "deferred_ws_or_coinglass", "empty"}:
            collected.append("liquidations")
        if taker.get("status") != "empty" and taker.get("buy_sell_ratio") is not None:
            collected.append("taker_buy_sell")
        if cvd.get("status") != "empty" and cvd.get("trade_count"):
            collected.append("cvd")
        if order_book.get("best_bid") is not None:
            collected.append("order_book")
        if basis.get("basis") is not None:
            collected.append("basis")

        closes = []
        for row in klines:
            try:
                closes.append(float(row[4]))
            except (TypeError, ValueError, IndexError):
                continue
        price_dir = price_direction_from_closes(closes)
        if price_dir == "unknown":
            price_dir = price_direction_from_oi_hist(oi_hist)
        oi_dir = oi.get("direction") or "unknown"
        special = detect_special_signals(
            price_dir=price_dir,
            oi_dir=oi_dir,
            funding_rate=funding.get("last_funding_rate"),
            context={
                "oi_change_pct": oi.get("oi_change_pct"),
                "mark_price": funding.get("mark_price"),
                "period": self.period,
            },
        )

        data: dict[str, Any] = {
            "symbol": symbol,
            "step": "4.2",
            "steps": ["4.1", "4.2"],
            "engine": "futures_intelligence_v2",
            "source": "binance_public",
            "period": self.period,
            "meanings": FIELD_MEANINGS,
            "fields": fields,
            # Back-compat aliases used by older decision/UI paths
            "oi": oi,
            "funding": funding,
            "mark_price": funding.get("mark_price"),
            "liquidations": liquidations,
            "long_short_ratio": long_short,
            "taker_buy_sell": taker,
            "cvd": cvd,
            "order_book": order_book,
            "basis": basis,
            "special_signals": special,
            "coinglass": coinglass,
            "collected": sorted(set(collected)),
            "errors": errors,
            "status": "ok" if not errors else ("partial" if collected else "error"),
            "rule": "interval_or_select_never_every_tick",
            "signal_rule": "special_signals_are_context_not_entry",
        }
        self.cache.set(key, data, ttl_sec=self.ttl_sec)
        return data
