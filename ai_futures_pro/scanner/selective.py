"""Phase 5 / Step 5.1 — Market-Wide AI Scanner.

1) Scan eligible USDT-M futures pairs
2) Apply 10 filters (volume → RR)
3) Select Top 5–10 watchlist + trade candidates

Two-pass resource-aware: light evaluate → deep futures on shortlist.
Scan ≠ take trades; idle days valid.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from ai_futures_pro.analysis.candle_engine import CandleReport, analyze_symbol
from ai_futures_pro.candles.engine import CandleEngine
from ai_futures_pro.decision.engine import AIDecisionEngine
from ai_futures_pro.futures_intel.engine import FuturesIntelligenceEngine
from ai_futures_pro.market_data.binance_public import BinancePublicClient
from ai_futures_pro.market_data.engine import MarketDataEngine
from ai_futures_pro.scanner.filters import (
    FILTER_NAMES,
    evaluate_pair_filters,
    summarize_filter_board,
)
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
    eligible_pairs: int = 0
    filter_board: dict[str, Any] = field(default_factory=dict)
    filtered_out: int = 0
    phase: int = 5
    step: str = "5.1"


class SelectiveScanner:
    name = "ai_market_wide_scanner_v1"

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
        filter_cfg: dict[str, Any] | None = None,
    ):
        self.client = client
        self.universe_size = universe_size
        self.watchlist_size = max(5, min(100, watchlist_size))
        self.min_quote = min_quote
        self.min_confirmations = min_confirmations
        self.timeframe = timeframe
        self.market_data = market_data
        self.decision = decision
        self.futures_intel = futures_intel
        self.candle = CandleEngine()
        self.deep_multiplier = max(1, deep_multiplier)
        self.max_trade_candidates = max_trade_candidates
        self.filter_cfg = {"min_quote_volume_usdt": min_quote, **(filter_cfg or {})}

    def _ticker_row(self, row: dict[str, Any], *, reason: str, pass_name: str) -> dict[str, Any]:
        """Lightweight pair row from 24h ticker — no klines / no fat filter blob."""
        qv = float(row.get("quote_volume") or 0)
        return {
            "symbol": row.get("symbol"),
            "decision": "WAIT",
            "score": 0.0,
            "priority": round(qv / 1e9, 6),
            "last_close": float(row.get("last") or 0),
            "quote_volume": row.get("quote_volume"),
            "change_pct": row.get("change_pct"),
            "reasons": [reason],
            "confirmations": [],
            "trade_ready": False,
            "should_trade": False,
            "selected_for_trade": False,
            "pass": pass_name,
            "filter_passed": False,
            "watchlist_soft_fill": True,
            "trade_worthiness": {
                "should_trade": False,
                "priority": 0.0,
                "why_not": [reason],
            },
        }

    def run(self) -> ScanResult:
        # --- Eligible futures pairs (USDT-M universe) ---
        try:
            if self.market_data:
                universe = self.market_data.universe(self.universe_size, self.min_quote)
            else:
                universe = self.client.top_usdt_perp_by_quote_volume(
                    self.universe_size, self.min_quote
                )
        except Exception as exc:  # noqa: BLE001
            # Rate-limit / IP ban: still return empty-but-ok scan shape for UI
            return ScanResult(
                watchlist=[],
                universe_size=0,
                scanned=0,
                trade_candidates=[],
                selection={
                    "idle": True,
                    "error": f"universe_unavailable:{type(exc).__name__}",
                    "step": "5.1",
                },
                deep_scanned=0,
                eligible_pairs=0,
                filter_board={},
                filtered_out=0,
            )
        eligible_pairs = len(universe)
        # Always seed full watchlist from ticker first (1–2 REST calls total).
        seed = [
            self._ticker_row(row, reason="ticker_seed", pass_name="ticker_seed")
            for row in universe[: self.watchlist_size]
        ]
        # Analyze the full top watchlist (spot/data-api klines when fapi banned).
        light_cap = min(len(universe), self.watchlist_size)
        light_universe = universe[:light_cap]

        # --- Pass 1: light scan for every top-N crypto pair ---
        light_rows: list[dict[str, Any]] = list(seed)
        by_sym = {r["symbol"]: i for i, r in enumerate(light_rows)}
        analyzed_n = 0
        for idx, row in enumerate(light_universe):
            sym = row["symbol"]
            try:
                kl = self._klines(sym)
                if not kl or len(kl) < 30:
                    soft = self._ticker_row(
                        row, reason="klines_unavailable_rate_limited", pass_name="light_ticker_only"
                    )
                    if sym in by_sym:
                        light_rows[by_sym[sym]] = soft
                    continue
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
                item["candle_source"] = getattr(
                    getattr(self.market_data, "client", None), "last_klines_source", None
                ) or getattr(self.client, "last_klines_source", None)
                item = self._attach_filters(item)
                filters = item.get("market_filters") or {}
                item["filter_summary"] = {
                    "passed": bool(item.get("filter_passed")),
                    "hard_failed": list(filters.get("hard_failed") or [])[:5],
                    "soft_passed": filters.get("soft_passed"),
                }
                # Drop fat nested blobs before watchlist storage.
                # Keep slim market_filters — soft-fill / non-deep rows still need
                # hard_failed for trade_pool gating and UI consistency.
                item.pop("layers", None)
                item.pop("ai_models", None)
                item.pop("model_prediction", None)
                item.pop("scoring", None)
                if sym in by_sym:
                    light_rows[by_sym[sym]] = item
                else:
                    by_sym[sym] = len(light_rows)
                    light_rows.append(item)
                analyzed_n += 1
                # Gentle pacing so spot/data-api stays healthy for all 50
                if idx < len(light_universe) - 1:
                    time.sleep(0.04)
            except Exception as exc:  # noqa: BLE001
                err = self._ticker_row(
                    row, reason=f"scan_error:{type(exc).__name__}", pass_name="light_error"
                )
                if sym in by_sym:
                    light_rows[by_sym[sym]] = err

        # Prefer filter-passed + actionable for deep shortlist
        light_rows.sort(
            key=lambda r: (
                0 if r.get("filter_passed") else 1,
                0 if r.get("decision") in {"LONG", "SHORT"} else 1,
                -float(r.get("score") or r.get("setup_score") or 0),
                -float(r.get("priority") or 0),
            )
        )
        # Deep futures intel only on top actionable lights (weight-sensitive endpoints)
        ranked_for_deep = [
            r
            for r in light_rows
            if r.get("pass") == "light" and r.get("decision") in {"LONG", "SHORT"}
        ]
        ranked_for_deep.sort(
            key=lambda r: (
                0 if r.get("filter_passed") else 1,
                -float(r.get("score") or r.get("setup_score") or 0),
                -float(r.get("priority") or 0),
            )
        )
        # Deep enough of the actionable lights so ≥70 setups are not missed
        deep_syms = {r["symbol"] for r in ranked_for_deep[:12]}

        # --- Pass 2: deep futures intel on shortlist ---
        deep_rows: list[dict[str, Any]] = []
        deep_scanned = 0
        for row in light_rows:
            sym = row["symbol"]
            if sym not in deep_syms or not self.futures_intel or not self.decision:
                deep_rows.append(row)
                continue
            try:
                kl = self._klines(sym)
                if not kl or len(kl) < 30:
                    deep_rows.append(row)
                    continue
                series = self.candle.parse(sym, self.timeframe, kl)
                intel = self.futures_intel.snapshot(sym)
                rep = self.decision.evaluate(series, futures_intel=intel)
                item = self._from_dict(rep, pass_name="deep")
                item["quote_volume"] = row.get("quote_volume")
                item["change_pct"] = row.get("change_pct")
                item = self._attach_filters(item)
                filters = item.get("market_filters") or {}
                item["filter_summary"] = {
                    "passed": bool(item.get("filter_passed")),
                    "hard_failed": list(filters.get("hard_failed") or [])[:5],
                    "soft_passed": filters.get("soft_passed"),
                }
                item.pop("layers", None)
                # keep slim market_filters (hard_failed) for trade_pool gating
                item.pop("ai_models", None)
                item.pop("model_prediction", None)
                item.pop("scoring", None)
                deep_rows.append(item)
                deep_scanned += 1
            except Exception as exc:  # noqa: BLE001
                row = dict(row)
                row["reasons"] = list(row.get("reasons") or []) + [
                    f"deep_error:{type(exc).__name__}"
                ]
                row["should_trade"] = False
                row["pass"] = "deep_failed"
                deep_rows.append(row)

        # --- Filter then Top 5–10 ---
        passed = [r for r in deep_rows if r.get("filter_passed")]
        failed = [r for r in deep_rows if not r.get("filter_passed")]
        passed.sort(
            key=lambda r: (
                -float(r.get("score") or r.get("setup_score") or 0),
                0 if r.get("should_trade") else 1,
                0 if r.get("decision") in {"LONG", "SHORT"} else 1,
                -float(r.get("priority") or 0),
            )
        )
        # If too few passed, fill watchlist with best soft-fails (still tagged)
        if len(passed) < self.watchlist_size:
            failed_sorted = sorted(
                failed,
                key=lambda r: (
                    -float(r.get("score") or r.get("setup_score") or 0),
                    -float(r.get("priority") or 0),
                ),
            )
            for r in failed_sorted:
                if len(passed) >= self.watchlist_size:
                    break
                r = dict(r)
                r["watchlist_soft_fill"] = True
                passed.append(r)

        watchlist = passed[: self.watchlist_size]
        # Light/deep scanner scores are NOT live trade signals.
        # Promoting score≥70 → should_trade here caused 2–3s fake Signals
        # until Adaptive/EDE deep refresh demoted them. Mark provisional only;
        # CoreOrchestrator deep path is the sole should_trade authority.
        from ai_futures_pro.scanner.rank import MIN_TRADE_SCORE

        provisional: list[dict[str, Any]] = []
        for i, r in enumerate(watchlist):
            r = dict(r)
            hard_failed = list((r.get("market_filters") or {}).get("hard_failed") or [])
            score = float(r.get("score") or r.get("setup_score") or 0)
            sided = r.get("decision") in {"LONG", "SHORT"}
            score_ok = score >= MIN_TRADE_SCORE and sided and not hard_failed
            pass_name = str(r.get("pass") or "")
            deep_enough = pass_name == "deep" and bool(
                ((r.get("candle_entry") or {}).get("gates") or {}).get("pullback_zone")
            ) and bool(
                ((r.get("candle_entry") or {}).get("gates") or {}).get("candle_confirm")
            )
            if score_ok and not deep_enough:
                r["provisional_setup"] = True
                r["should_trade"] = False
                r["selected_for_trade"] = False
                r["trade_ready"] = False
                provisional.append(r)
            elif not deep_enough:
                r["provisional_setup"] = False
                r["should_trade"] = False
                r["selected_for_trade"] = False
                r["trade_ready"] = False
            watchlist[i] = r

        # Scanner does not emit trade_candidates — empty until deep confirm.
        selection = select_trade_candidates([], max_candidates=self.max_trade_candidates)
        selection["provisional_setups"] = [
            {
                "symbol": p.get("symbol"),
                "decision": p.get("decision"),
                "score": p.get("score") or p.get("setup_score"),
                "pass": p.get("pass"),
                "note": "score_bias_only_awaiting_pullback_confirm",
            }
            for p in provisional[: self.max_trade_candidates * 4]
        ]

        board = summarize_filter_board(deep_rows)
        selection = {
            **selection,
            "step": "5.1",
            "scoring_step": "5.2",
            "filters": FILTER_NAMES,
            "filter_board": board,
            "eligible_pairs": eligible_pairs,
            "filtered_out": len(failed),
            "light_analyzed": analyzed_n,
            "universe_source": getattr(self.client, "last_universe_source", None),
            "rule": "crypto_top_n_full_light_scan_no_fake_trade_signals",
            "scoring": "ai_scoring_model_v1_engineering_weights",
        }

        return ScanResult(
            watchlist=watchlist,
            universe_size=len(universe),
            scanned=analyzed_n or len(light_rows),
            trade_candidates=[],
            selection=selection,
            deep_scanned=deep_scanned,
            eligible_pairs=eligible_pairs,
            filter_board=board,
            filtered_out=len(failed),
            phase=5,
            step="5.1",
        )

    def _attach_filters(self, item: dict[str, Any]) -> dict[str, Any]:
        fr = evaluate_pair_filters(
            symbol=str(item.get("symbol") or ""),
            quote_volume=_to_float(item.get("quote_volume")),
            last_close=_to_float(item.get("last_close")),
            order_book=(item.get("futures_intel") or {}).get("order_book"),
            report=item,
            futures_intel=item.get("futures_intel") or {},
            cfg=self.filter_cfg,
        )
        item["market_filters"] = {
            "passed": fr.get("passed"),
            "hard_failed": list(fr.get("hard_failed") or []),
            "soft_passed": fr.get("soft_passed"),
            "soft_needed": fr.get("soft_needed"),
            "score_boost": fr.get("score_boost"),
        }
        item["filter_passed"] = bool(fr.get("passed"))
        # Blend filter boost into priority for ranking
        base_pri = float(item.get("priority") or item.get("score") or 0)
        item["priority"] = round(base_pri + float(fr.get("score_boost") or 0), 3)
        hard = list(fr.get("hard_failed") or [])
        score = float(item.get("score") or 0)
        from ai_futures_pro.scanner.rank import MIN_TRADE_SCORE

        if not fr.get("passed"):
            tw = dict(item.get("trade_worthiness") or {})
            reasons = list(tw.get("why_not") or [])
            for name in hard:
                reasons.append(f"filter_fail:{name}")
            if fr.get("soft_passed", 0) < fr.get("soft_needed", 0):
                reasons.append(
                    f"soft_filters={fr.get('soft_passed')}<{fr.get('soft_needed')}"
                )
            # Hard filter miss always blocks. Soft-only miss keeps ≥70 tradeable.
            if hard or score < MIN_TRADE_SCORE:
                item["should_trade"] = False
                item["trade_ready"] = False
                tw["should_trade"] = False
            else:
                item["filter_soft_only_fail"] = True
                # Soft miss alone must not veto a Qualified ≥70 LONG/SHORT
                if item.get("decision") in {"LONG", "SHORT"}:
                    item["should_trade"] = True
                    item["trade_ready"] = True
                    tw["should_trade"] = True
                    why = list(tw.get("why") or [])
                    why.append("soft_filter_miss_score_ge_75_keeps_trade")
                    tw["why"] = why
            tw["why_not"] = reasons
            item["trade_worthiness"] = tw
        return item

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
            "technical": getattr(r, "technical", None),
            "pass": pass_name,
            "phase": 5,
            "step": "5.1",
        }
        tw = score_trade_worthiness(d)
        d["trade_worthiness"] = tw
        # Ranking hint only — never a live trade signal from scanner pass
        d["should_trade"] = False
        d["priority"] = tw["priority"]
        d["trade_ready"] = False
        d["provisional_setup"] = bool(tw.get("should_trade"))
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
            "technical": r.get("technical") or layers.get("technical"),
            "volume": r.get("volume"),
            "volatility": r.get("volatility"),
            "zones": r.get("zones"),
            "futures_intel": r.get("futures_intel") or layers.get("futures_intel"),
            "liquidity": layers.get("liquidity") or r.get("liquidity"),
            "order_flow": layers.get("order_flow"),
            "multi_timeframe": r.get("multi_timeframe") or layers.get("multi_timeframe"),
            "special_signals": r.get("special_signals") or layers.get("special_signals"),
            "data_quality": r.get("data_quality") or layers.get("data_quality"),
            "liquidation_heatmap": r.get("liquidation_heatmap")
            or layers.get("liquidation_heatmap"),
            "risk_class": r.get("risk_class"),
            "risk_size_mult": r.get("risk_size_mult"),
            "signal_cancelled": r.get("signal_cancelled"),
            "anatomy": r.get("anatomy")
            or (layers.get("candle_behavior") or {}).get("anatomy"),
            "patterns": r.get("patterns")
            or (layers.get("candle_behavior") or {}).get("patterns")
            or [],
            "pattern_context": r.get("pattern_context")
            or (layers.get("candle_behavior") or {}).get("pattern_context"),
            "psychology": r.get("psychology"),
            "ai_score": r.get("ai_score") or r.get("scoring"),
            "scoring": r.get("scoring") or r.get("ai_score"),
            "confirm_score": r.get("confirm_score"),
            "trade_decision": r.get("trade_decision"),
            "setup_score": r.get("setup_score"),
            "classification": r.get("classification"),
            "classification_label": r.get("classification_label"),
            "market_trend": r.get("market_trend"),
            "entry_confirmation": r.get("entry_confirmation"),
            "risk_reward": r.get("risk_reward"),
            "invalidation": r.get("invalidation"),
            "ai_models": r.get("ai_models"),
            "model_prediction": r.get("model_prediction"),
            "raw_probability": r.get("raw_probability"),
            "calibrated_probability": r.get("calibrated_probability"),
            "probability_calibrated": r.get("probability_calibrated"),
            "layers": layers,
            "step": "5.4",
            "pass": pass_name,
            "phase": 5,
        }
        tw = score_trade_worthiness(d)
        d["trade_worthiness"] = tw
        # Light/deep scanner evaluate ≠ Adaptive/EDE place authority
        d["should_trade"] = False
        d["priority"] = tw["priority"]
        d["trade_ready"] = False
        d["provisional_setup"] = bool(tw.get("should_trade"))
        return d


def _to_float(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0
