"""Futures Intelligence — 4.1 collection · 4.2 signals · 4.4 data quality.

Collects OI, funding, L/S, taker, CVD, book, basis; interprets special signals;
tracks per-source data quality. Never invents missing critical futures data —
cancels signal when critical sources are down. Interval / select only.
"""

from __future__ import annotations

import time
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
from ai_futures_pro.futures_intel.quality import (
    apply_fallback_presence,
    evaluate_data_quality,
    record_source_fetch,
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
        force_orders_fn=None,
    ):
        self.client = client
        self.cache = cache
        self.coinglass_api_key = coinglass_api_key
        self.ttl_sec = ttl_sec
        self.period = period
        # Optional free @forceOrder buffer from BinanceFuturesWS
        self.force_orders_fn = force_orders_fn

    def snapshot(self, symbol: str) -> dict[str, Any]:
        key = f"fi:{symbol}:4.4"
        hit = self.cache.get(key)
        if hit is not None:
            # Refresh liquidations from live WS buffer even on cache hit
            force_rows: list[dict[str, Any]] = []
            if callable(self.force_orders_fn):
                try:
                    force_rows = list(self.force_orders_fn(symbol) or [])
                except Exception:  # noqa: BLE001
                    force_rows = []
            if force_rows:
                hit = dict(hit)
                liq = summarize_liquidations(force_orders=force_rows)
                fields = dict(hit.get("fields") or {})
                fields["liquidations"] = liq
                hit["fields"] = fields
                hit["liquidations"] = liq
                collected = list(hit.get("collected") or [])
                if "liquidations" not in collected:
                    collected.append("liquidations")
                hit["collected"] = collected
                src = dict(hit.get("sources") or hit.get("source_rows") or {})
                src["force_order_ws"] = record_source_fetch(
                    name="force_order_ws",
                    ok=True,
                    fetched_at_ms=int(time.time() * 1000),
                )
                hit["sources"] = src
            return hit

        errors: dict[str, str] = {}
        source_rows: dict[str, dict[str, Any]] = {}
        raw_ok: dict[str, bool] = {}
        raw_payload: dict[str, Any] = {}

        def _try(label: str, fn, *, payload_ts_ms: int | None = None):
            t0 = int(time.time() * 1000)
            try:
                val = fn()
                ok = val is not None and val != {} and val != []
                # empty list/dict still "fetched" but may be missing content
                fetched = True
                raw_ok[label] = bool(ok)
                raw_payload[label] = val
                missing = [] if ok else ["empty_payload"]
                source_rows[label] = record_source_fetch(
                    name=label,
                    ok=fetched and ok,
                    fetched_at_ms=t0,
                    payload_ts_ms=payload_ts_ms,
                    missing_fields=missing if not ok else None,
                )
                return val
            except Exception as exc:  # noqa: BLE001
                err = f"{type(exc).__name__}: {exc}"[:160]
                errors[label] = err
                raw_ok[label] = False
                raw_payload[label] = None
                source_rows[label] = record_source_fetch(
                    name=label,
                    ok=False,
                    fetched_at_ms=t0,
                    error=err,
                )
                return None

        # Parallel public REST — serial round-trips made Analysis feel stuck
        from concurrent.futures import ThreadPoolExecutor, as_completed

        jobs = {
            "premium_index": lambda: self.client.premium_index(symbol),
            "open_interest": lambda: self.client.open_interest(symbol),
            "open_interest_hist": lambda: self.client.open_interest_hist(
                symbol, self.period, 30
            ),
            "funding_rate_hist": lambda: self.client.funding_rate_hist(symbol, 20),
            "global_ls": lambda: self.client.global_long_short_ratio(
                symbol, self.period, 30
            ),
            "top_ls_account": lambda: self.client.top_long_short_account_ratio(
                symbol, self.period, 30
            ),
            "top_ls_position": lambda: self.client.top_long_short_position_ratio(
                symbol, self.period, 30
            ),
            "taker_ls": lambda: self.client.taker_long_short_ratio(
                symbol, self.period, 30
            ),
            "depth": lambda: self.client.depth(symbol, 20),
            "agg_trades": lambda: self.client.agg_trades(symbol, 500),
            "spot_price": lambda: self.client.spot_price(symbol),
            "klines_price": lambda: self.client.klines(symbol, self.period, 12),
        }
        fetched: dict[str, Any] = {}
        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = {pool.submit(fn): name for name, fn in jobs.items()}
            for fut in as_completed(futs):
                name = futs[fut]
                fetched[name] = _try(name, lambda f=fut: f.result())

        prem = fetched.get("premium_index") or {}
        oi_cur = fetched.get("open_interest") or {}
        oi_hist = fetched.get("open_interest_hist") or []
        fund_hist = fetched.get("funding_rate_hist") or []
        gls = fetched.get("global_ls") or []
        top_acct = fetched.get("top_ls_account") or []
        top_pos = fetched.get("top_ls_position") or []
        taker_rows = fetched.get("taker_ls") or []
        depth = fetched.get("depth") or {}
        trades = fetched.get("agg_trades") or []
        spot = fetched.get("spot_price") or {}
        spot_px = float(spot.get("price") or 0) if spot else 0.0
        klines = fetched.get("klines_price") or []

        # Fallbacks (real alternate endpoints — never invented numbers)
        oi_fb = apply_fallback_presence(
            "open_interest",
            raw_ok.get("open_interest", False),
            "open_interest_hist",
            bool(oi_hist),
        )
        if oi_fb and source_rows.get("open_interest"):
            source_rows["open_interest"] = record_source_fetch(
                name="open_interest",
                ok=True,
                used_fallback=oi_fb,
                missing_fields=None,
            )
            # Reconstruct current OI from hist last point only when primary missing
            if not oi_cur and oi_hist:
                last = oi_hist[-1]
                oi_cur = {
                    "openInterest": last.get("sumOpenInterest") or last.get("openInterest"),
                    "symbol": symbol,
                    "fallback": "open_interest_hist",
                }

        prem_fb = apply_fallback_presence(
            "premium_index",
            raw_ok.get("premium_index", False),
            "funding_rate_hist",
            bool(fund_hist),
        )
        if prem_fb and not prem and fund_hist:
            last_f = fund_hist[-1]
            prem = {
                "lastFundingRate": last_f.get("fundingRate"),
                "markPrice": 0,
                "indexPrice": 0,
                "fallback": "funding_rate_hist",
            }
            source_rows["premium_index"] = record_source_fetch(
                name="premium_index",
                ok=True,
                used_fallback=prem_fb,
            )

        ls_fb = apply_fallback_presence(
            "global_ls",
            raw_ok.get("global_ls", False),
            "top_ls_account",
            raw_ok.get("top_ls_account", False),
        )
        if ls_fb and source_rows.get("global_ls"):
            source_rows["global_ls"] = record_source_fetch(
                name="global_ls",
                ok=True,
                used_fallback=ls_fb,
            )

        # Step 8.6 — CoinGlass paid forbidden; Binance @forceOrder WS is primary free liq feed
        coinglass = {
            "status": "unused_free_policy",
            "paid_plan_required": False,
            "note": (
                "Free-only: Binance public REST + @forceOrder WS + data-api.binance.vision; "
                "no paid CoinGlass heatmap."
            ),
        }
        source_rows["coinglass"] = record_source_fetch(
            name="coinglass",
            ok=False,
            error="unused_free_policy",
            missing_fields=["liquidation_heatmap"],
        )
        force_rows: list[dict[str, Any]] = []
        if callable(self.force_orders_fn):
            try:
                force_rows = list(self.force_orders_fn(symbol) or [])
            except Exception as exc:  # noqa: BLE001
                source_rows["force_order_ws"] = record_source_fetch(
                    name="force_order_ws",
                    ok=False,
                    error=f"{type(exc).__name__}: {exc}"[:160],
                    missing_fields=["liquidations"],
                )
        if force_rows:
            source_rows["force_order_ws"] = record_source_fetch(
                name="force_order_ws",
                ok=True,
                fetched_at_ms=int(time.time() * 1000),
            )
        elif "force_order_ws" not in source_rows:
            source_rows["force_order_ws"] = record_source_fetch(
                name="force_order_ws",
                ok=False,
                error="buffer_empty_waiting_prints",
                missing_fields=["liquidations"],
            )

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
        liquidations = summarize_liquidations(
            coinglass=coinglass,
            force_orders=force_rows,
        )

        # Refine missing flags from summarized payloads
        if source_rows.get("open_interest") and not oi.get("open_interest"):
            source_rows["open_interest"]["missing"] = True
            source_rows["open_interest"]["missing_data"] = ["open_interest"]
            source_rows["open_interest"]["api_availability"] = "down"
        if source_rows.get("premium_index") and funding.get("last_funding_rate") is None and not funding.get("mark_price"):
            source_rows["premium_index"]["missing"] = True
            source_rows["premium_index"]["missing_data"] = ["funding_rate", "mark_price"]
        if source_rows.get("klines_price") and not klines:
            source_rows["klines_price"]["missing"] = True
            source_rows["klines_price"]["missing_data"] = ["price"]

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
        if long_short.get("global") or long_short.get("top_accounts") or long_short.get("top_positions"):
            collected.append("long_short_ratio")
        if liquidations.get("status") not in {
            None,
            "deferred_ws_or_coinglass",
            "waiting_force_order_prints",
            "empty",
        }:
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
        # Only use OI-hist price proxy when klines missing — still real hist values, not invented;
        # but mark special-signal price_dir quality separately.
        if price_dir == "unknown" and oi_hist:
            price_dir = price_direction_from_oi_hist(oi_hist)
        oi_dir = oi.get("direction") or "unknown"

        # Do not invent OI/funding for special signals when missing
        funding_for_signal = funding.get("last_funding_rate")
        if not oi.get("open_interest"):
            oi_dir = "unknown"
        special = detect_special_signals(
            price_dir=price_dir,
            oi_dir=oi_dir,
            funding_rate=funding_for_signal,
            context={
                "oi_change_pct": oi.get("oi_change_pct"),
                "mark_price": funding.get("mark_price"),
                "period": self.period,
            },
        )

        quality = evaluate_data_quality(
            source_rows,
            collected_fields=sorted(set(collected)),
            errors=errors,
        )

        # If critical missing: strip invented-looking optional interpretations
        if quality.get("cancel_signal"):
            special = {
                **special,
                "signals": [],
                "primary": None,
                "cancelled": True,
                "cancel_reason": "missing_critical_futures_data",
                "places_trade": False,
            }

        data: dict[str, Any] = {
            "symbol": symbol,
            "step": "4.4",
            "steps": ["4.1", "4.2", "4.4"],
            "engine": "futures_intelligence_v3",
            "source": "binance_public",
            "period": self.period,
            "meanings": FIELD_MEANINGS,
            "fields": fields,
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
            "data_quality": quality,
            "coinglass": coinglass,
            "collected": sorted(set(collected)),
            "errors": errors,
            "status": (
                "cancel"
                if quality.get("cancel_signal")
                else ("ok" if not errors else ("partial" if collected else "error"))
            ),
            "cancel_signal": bool(quality.get("cancel_signal")),
            "rule": "interval_or_select_never_every_tick",
            "signal_rule": "special_signals_are_context_not_entry",
            "quality_rule": "missing_critical_futures_data_cancels_signal",
            "fill_missing_with_estimates": False,
        }
        self.cache.set(key, data, ttl_sec=self.ttl_sec)
        return data
