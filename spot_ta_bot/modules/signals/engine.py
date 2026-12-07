"""PRD §9 — Centralized Signal Generation Engine.

Every strategy sends its analysis here. The engine combines:
  Regression Trend · EMA · RSI · MACD · Bollinger Bands · Volume · ADX · ATR ·
  VWAP · Market Structure · Multi-Timeframe Trend · Liquidity · Spread

Spot-only: never opens shorts. Sell = exit / reduce only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.analysis.indicators import (
    TREND_SCORE_FAMILY,
    TREND_SCORE_PRIORITY,
    IndicatorConfig,
)
from spot_ta_bot.modules.market.engine import MarketSnapshot

SIGNAL_INPUT_FACTORS: tuple[str, ...] = (
    "regression_trend",
    "ema",
    "rsi",
    "macd",
    "bollinger_bands",
    "volume",
    "adx",
    "atr",
    "vwap",
    "market_structure",
    "multi_timeframe_trend",
    "liquidity",
    "spread",
)

FACTOR_PURPOSE: dict[str, str] = {
    "regression_trend": "Channel / slope classification and reclaim signals",
    "ema": "Trend direction and pullback alignment",
    "rsi": "Momentum recovery / exhaustion",
    "macd": "Momentum histogram confirmation",
    "bollinger_bands": "Volatility extension / mean reversion edges",
    "volume": "Participation confirmation",
    "adx": "Trend strength vs sideways filter",
    "atr": "Volatility / risk distance filter",
    "vwap": "Intraday fair-value bias",
    "market_structure": "HH/HL/LH/LL · BOS/CHoCH context",
    "multi_timeframe_trend": "1h/15m/5m confluence and HTF veto",
    "liquidity": "Order-book depth adequacy",
    "spread": "Execution cost / tradability gate",
}


@dataclass(frozen=True)
class TradeSignal:
    action: str  # hold | buy | sell
    symbol: str
    confidence: float
    reasons: tuple[str, ...]
    allow_trade: bool
    confirmations: tuple[str, ...] = ()
    required_confirmations: int = 3
    factor_breakdown: tuple[dict[str, Any], ...] = ()
    inputs_used: tuple[str, ...] = ()
    section: str = "9_signal_generation_engine"
    signal_id: str = ""


@dataclass
class FactorContribution:
    factor: str
    side: str  # buy | sell | neutral | block
    weight: float
    code: str
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "factor": self.factor,
            "side": self.side,
            "weight": self.weight,
            "code": self.code,
            "detail": self.detail,
            "purpose": FACTOR_PURPOSE.get(self.factor, ""),
        }


@dataclass
class StrategySubmission:
    """Packet a strategy sends into the centralized Signal Engine."""

    strategy_id: str
    symbol: str
    contributions: list[FactorContribution] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)
    priority: float = 1.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "symbol": self.symbol,
            "priority": self.priority,
            "contributions": [c.as_dict() for c in self.contributions],
            "meta": self.meta,
        }


class SignalEngine:
    """Central Signal Generation Engine — all strategies feed here (§9)."""

    name = "Signal Generation Engine"
    engine_id = "signal_generation_engine"
    section = "9_signal_generation_engine"

    def __init__(
        self,
        indicator_cfg: IndicatorConfig | None = None,
        min_confirmations: int = 3,
        *,
        max_spread_bps: float | None = None,
        min_liquidity_quote: float | None = None,
        max_atr_pct: float = 4.0,
    ) -> None:
        import os

        self.indicator_cfg = indicator_cfg or IndicatorConfig()
        self.min_confirmations = max(2, int(min_confirmations))
        if max_spread_bps is None:
            try:
                max_spread_bps = float(
                    os.getenv("VBR_MAX_SPREAD_BPS") or os.getenv("MAX_SPREAD_BPS") or 50.0
                )
            except ValueError:
                max_spread_bps = 50.0
        self.max_spread_bps = float(max_spread_bps)
        if min_liquidity_quote is None:
            try:
                min_liquidity_quote = float(os.getenv("MIN_LIQUIDITY_QUOTE") or 2_000.0)
            except ValueError:
                min_liquidity_quote = 2_000.0
        self.min_liquidity_quote = float(min_liquidity_quote)
        self.max_atr_pct = float(max_atr_pct)
        self._submissions: list[StrategySubmission] = []

    def clear_submissions(self) -> None:
        self._submissions.clear()

    def submit(self, submission: StrategySubmission) -> StrategySubmission:
        """Strategy → Signal Engine ingress. Every strategy must call this."""
        if not submission.strategy_id:
            raise ValueError("strategy_id required")
        self._submissions.append(submission)
        return submission

    def pending_submissions(self) -> list[dict[str, Any]]:
        return [s.as_dict() for s in self._submissions]

    def input_catalog(self) -> list[dict[str, str]]:
        return [{"id": f, "purpose": FACTOR_PURPOSE.get(f, "")} for f in SIGNAL_INPUT_FACTORS]

    def _weight(self, iid: str) -> float:
        weights = getattr(self.indicator_cfg, "weights", None) or {}
        return float(weights.get(iid, 1.0))

    def _enabled(self, iid: str) -> bool:
        cfg = self.indicator_cfg
        return cfg.is_enabled(iid) if hasattr(cfg, "is_enabled") else True

    def collect_core_contributions(
        self,
        *,
        analysis: AnalysisSnapshot,
        market: MarketSnapshot,
        mtf: dict[str, Any] | None = None,
    ) -> list[FactorContribution]:
        """Evaluate every §9 input factor from live analysis snapshots."""
        vals = (analysis.indicators or {}).get("values") or {}
        reg = analysis.regression or {}
        cfg = self.indicator_cfg
        out: list[FactorContribution] = []
        anti = bool(getattr(cfg, "anti_redundancy", True))
        secondary_scale = float(getattr(cfg, "trend_family_secondary_weight_scale", 0.25) or 0.25)
        trend_buy_used: set[str] = set()
        trend_sell_used: set[str] = set()

        def add(factor: str, side: str, code: str, weight: float | None = None, detail: str = "", iid: str | None = None) -> None:
            w = float(weight if weight is not None else self._weight(iid or factor))
            ind_id = iid or factor
            if anti and ind_id in TREND_SCORE_FAMILY and side in {"buy", "sell"}:
                used = trend_buy_used if side == "buy" else trend_sell_used
                if used:
                    w *= secondary_scale
                    code = f"{code}_corr_scaled"
                used.add(ind_id)
            out.append(FactorContribution(factor=factor, side=side, weight=w, code=code, detail=detail))

        # ── Regression Trend ───────────────────────────────────────────
        reg_signals_on = reg.get("signals_enabled", True) is not False
        if reg_signals_on:
            classification = (
                reg.get("classification")
                or (reg.get("trend_analysis") or {}).get("classification")
                or ""
            )
            legacy = reg.get("trend")
            bullish = classification == "bullish" or legacy == "up"
            bearish = classification == "bearish" or legacy == "down"
            if bullish:
                add("regression_trend", "buy", "regression_bullish", 1.0, classification or str(legacy))
            elif bearish:
                add("regression_trend", "sell", "regression_bearish", 1.0, classification or str(legacy))
            if bullish and reg.get("near_lower"):
                add("regression_trend", "buy", "reg_near_lower_uptrend", 1.0)
            if bearish and reg.get("near_upper"):
                add("regression_trend", "sell", "reg_near_upper_downtrend", 1.0)
            channel = reg.get("channel_signals") or {}
            for code in channel.get("buy_candidates") or []:
                add("regression_trend", "buy", f"reg5_4_{code}", 1.0)
            for code in channel.get("exit_candidates") or []:
                add("regression_trend", "sell", f"reg5_4_{code}", 1.0)
            for code in channel.get("breakout_candidates") or []:
                side = "buy" if (str(code).endswith("_up") or "breakout_up" in str(code)) else "sell"
                add("regression_trend", side, f"reg5_4_{code}", 1.0)
            for code in channel.get("warnings") or []:
                add("regression_trend", "sell", f"reg5_4_{code}", 1.0)

        # ── EMA ────────────────────────────────────────────────────────
        # Full buy/sell only on true cross events; alignment is context (cuts false stacks).
        ema_f = vals.get("ema_9", vals.get("ema_fast"))
        ema_s = vals.get("ema_20", vals.get("ema_slow"))
        if self._enabled("ema") and ema_f is not None and ema_s is not None:
            if vals.get("ema_crossover_bullish"):
                add("ema", "buy", "ema_crossover_bullish", iid="ema", detail=f"ema9={ema_f:.6g}>ema20={ema_s:.6g}")
            elif vals.get("ema_crossover_bearish"):
                add("ema", "sell", "ema_crossover_bearish", iid="ema", detail=f"ema9={ema_f:.6g}<ema20={ema_s:.6g}")
            elif vals.get("ema_aligned_bullish") or ema_f > ema_s:
                add("ema", "neutral", "ema_aligned_bullish", 0.35, iid="ema", detail=f"aligned ema9>ema20")
            elif vals.get("ema_aligned_bearish") or ema_f < ema_s:
                add("ema", "neutral", "ema_aligned_bearish", 0.35, iid="ema", detail=f"aligned ema9<ema20")
            if vals.get("ema_pullback_near_20") and vals.get("ema_trend") == "bullish":
                add("ema", "buy", "ema_pullback_support", 0.8, iid="ema")

        # ── RSI ────────────────────────────────────────────────────────
        # PRD §11: RSI crossing oversold alone must NOT authorize a BUY.
        rsi = vals.get("rsi")
        if self._enabled("rsi") and rsi is not None:
            if rsi <= cfg.rsi_buy_below:
                add(
                    "rsi",
                    "neutral",
                    "rsi_oversold_context_only",
                    0.3,
                    detail=f"rsi={rsi:.2f};not_a_buy_alone",
                )
            elif rsi >= cfg.rsi_sell_above:
                add("rsi", "sell", "rsi_overbought", detail=f"rsi={rsi:.2f}")
            # Bullish recovery zone (PRD §8 / §11 — recovery, not raw cross)
            elif 30 < float(rsi) <= 55 and float(vals.get("macd_hist") or 0) >= 0:
                add("rsi", "buy", "rsi_bullish_recovery", 0.85, detail=f"rsi={rsi:.2f}")
        if self._enabled("rsi") and vals.get("rsi_divergence") == "bullish":
            add("rsi", "buy", "rsi_bullish_divergence")
        elif self._enabled("rsi") and vals.get("rsi_divergence") == "bearish":
            add("rsi", "sell", "rsi_bearish_divergence")

        # ── MACD ───────────────────────────────────────────────────────
        hist = vals.get("macd_hist")
        if self._enabled("macd") and hist is not None:
            if vals.get("macd_hist_cross_up"):
                add("macd", "buy", "macd_hist_cross_up", iid="macd", detail=f"hist_flip+={hist:.6g}")
            elif vals.get("macd_hist_cross_down"):
                add("macd", "sell", "macd_hist_cross_down", iid="macd", detail=f"hist_flip-={hist:.6g}")
            elif hist > 0:
                add("macd", "neutral", "macd_hist_pos", 0.35, iid="macd", detail=f"hist={hist:.6g}")
            elif hist < 0:
                add("macd", "neutral", "macd_hist_neg", 0.35, iid="macd", detail=f"hist={hist:.6g}")

        # Optional Supertrend (trend family; not a §9 listed factor but kept for anti-redundancy stack)
        if self._enabled("supertrend"):
            st_dir = vals.get("supertrend_direction")
            if st_dir == 1:
                add("ema", "buy", "supertrend_bullish", iid="supertrend")  # maps into trend family via iid
            elif st_dir == -1:
                add("ema", "sell", "supertrend_bearish", iid="supertrend")

        # ── Bollinger Bands ────────────────────────────────────────────
        close = vals.get("close")
        bb_u, bb_l = vals.get("bb_upper"), vals.get("bb_lower")
        regime = vals.get("adx_regime")
        if self._enabled("bollinger") and close is not None:
            if bb_l is not None and close <= bb_l:
                if regime == "sideways":
                    add("bollinger_bands", "buy", "close_lte_bb_lower_sideways", iid="bollinger")
                else:
                    add("bollinger_bands", "neutral", "close_lte_bb_lower_trend_context", 0.2, iid="bollinger")
            if bb_u is not None and close >= bb_u:
                add("bollinger_bands", "sell", "close_gte_bb_upper", iid="bollinger")

        # ── Volume ─────────────────────────────────────────────────────
        # Only breakout-grade volume (≥ indicator breakout ratio, default 1.5×) votes.
        vol_ratio = vals.get("volume_ratio") or (market.volume or {}).get("ratio") or 0
        breakout_thr = float(getattr(cfg, "volume_breakout_ratio", None) or 1.5)
        if self._enabled("volume") and (
            bool(vals.get("volume_breakout")) or float(vol_ratio or 0) >= breakout_thr
        ):
            side_hint = "buy" if float(vals.get("macd_hist") or 0) >= 0 else "sell"
            add("volume", side_hint, "volume_breakout", detail=f"ratio={float(vol_ratio):.2f}")

        # ── ADX ────────────────────────────────────────────────────────
        if self._enabled("adx"):
            if regime == "trending":
                if (vals.get("plus_di") or 0) > (vals.get("minus_di") or 0):
                    add("adx", "buy", "adx_trending_plus_di", detail=f"adx={vals.get('adx')}")
                elif (vals.get("minus_di") or 0) > (vals.get("plus_di") or 0):
                    add("adx", "sell", "adx_trending_minus_di", detail=f"adx={vals.get('adx')}")
            elif regime == "sideways":
                add("adx", "neutral", "adx_sideways", 0.0, detail="await_non_trend_confirmation")

        # ── ATR ────────────────────────────────────────────────────────
        atr = vals.get("atr")
        atr_pct = None
        if atr is not None and close:
            atr_pct = float(atr) / float(close) * 100.0
        elif (market.volatility or {}).get("atr_pct") is not None:
            atr_pct = float((market.volatility or {}).get("atr_pct") or 0)
        if self._enabled("atr") and atr_pct is not None:
            if atr_pct > self.max_atr_pct:
                add("atr", "block", "atr_volatility_too_high", 0.0, detail=f"atr_pct={atr_pct:.3f}")
            elif atr_pct > 0:
                # Healthy volatility supports stop distance — mild buy when trending up
                add("atr", "neutral", "atr_stop_distance_ok", 0.25, detail=f"atr_pct={atr_pct:.3f}")

        # ── VWAP ───────────────────────────────────────────────────────
        # Confirm with ADX trend only — bare above/below VWAP flooded false buys.
        if self._enabled("vwap"):
            plus_di = float(vals.get("plus_di") or 0)
            minus_di = float(vals.get("minus_di") or 0)
            if vals.get("price_vs_vwap") == "above":
                if regime == "trending" and plus_di > minus_di:
                    add("vwap", "buy", "price_above_vwap_trend_confirm", 0.7)
                else:
                    add("vwap", "neutral", "price_above_vwap", 0.25)
            elif vals.get("price_vs_vwap") == "below":
                if regime == "trending" and minus_di > plus_di:
                    add("vwap", "sell", "price_below_vwap_trend_confirm", 0.7)
                else:
                    add("vwap", "neutral", "price_below_vwap", 0.25)

        # ── Market Structure ───────────────────────────────────────────
        structure = (market.structure or {}).get("trend")
        ms = market.market_structure or {}
        if structure == "uptrend":
            add("market_structure", "buy", "structure_uptrend", 1.0)
        elif structure == "downtrend":
            add("market_structure", "sell", "structure_downtrend", 1.0)
        elif structure == "range":
            add("market_structure", "neutral", "structure_range", 0.0)
        if ms.get("bos"):
            last_bos = (ms.get("bos") or [])[-1]
            direction = (last_bos or {}).get("direction") if isinstance(last_bos, dict) else None
            if direction == "bullish":
                add("market_structure", "buy", "bos_bullish", 0.75)
            elif direction == "bearish":
                add("market_structure", "sell", "bos_bearish", 0.75)
        if ms.get("choch"):
            last_ch = (ms.get("choch") or [])[-1]
            direction = (last_ch or {}).get("direction") if isinstance(last_ch, dict) else None
            if direction == "bullish":
                add("market_structure", "buy", "choch_bullish", 0.85)
            elif direction == "bearish":
                add("market_structure", "sell", "choch_bearish", 0.85)

        # ── Multi-Timeframe Trend ──────────────────────────────────────
        if mtf and mtf.get("ready"):
            conf = mtf.get("confluence") or {}
            direction = mtf.get("direction") or {}
            d_bias = direction.get("bias") if isinstance(direction, dict) else None
            if conf.get("veto"):
                add(
                    "multi_timeframe_trend",
                    "block",
                    f"mtf_veto:{conf.get('veto_reason') or 'htf'}",
                    0.0,
                    detail=str(conf.get("veto_reason") or ""),
                )
            elif conf.get("buy_candidate"):
                add(
                    "multi_timeframe_trend",
                    "buy",
                    "mtf_buy_confluence",
                    1.5,
                    detail=f"score={conf.get('score')}",
                )
            elif d_bias == "bullish":
                add("multi_timeframe_trend", "buy", "mtf_direction_bullish", 1.0)
            elif d_bias == "bearish":
                scale = float(conf.get("score_scale") or 1.0)
                if scale < 1.0:
                    add(
                        "multi_timeframe_trend",
                        "sell",
                        "mtf_htf_conflict_scaled",
                        1.0,
                        detail=f"scale={scale}",
                    )
                else:
                    add("multi_timeframe_trend", "sell", "mtf_direction_bearish", 1.0)
            entry = mtf.get("entry") or {}
            e_bias = entry.get("bias") if isinstance(entry, dict) else None
            if e_bias == "bullish" and (entry.get("pullback") if isinstance(entry, dict) else False):
                add("multi_timeframe_trend", "buy", "mtf_5m_pullback", 0.8)

        # ── Liquidity ──────────────────────────────────────────────────
        book = market.order_book or {}
        depth = float(book.get("depth_quote") or book.get("liquidity_quote") or 0)
        bid_d = float(book.get("bid_depth_quote") or 0)
        ask_d = float(book.get("ask_depth_quote") or 0)
        if depth <= 0 and (bid_d or ask_d):
            depth = bid_d + ask_d
        if depth > 0 and depth < self.min_liquidity_quote:
            add("liquidity", "block", "liquidity_too_thin", 0.0, detail=f"depth_quote={depth:.2f}")
        elif depth >= self.min_liquidity_quote:
            add("liquidity", "neutral", "liquidity_ok", 0.35, detail=f"depth_quote={depth:.2f}")
        else:
            # Unknown depth — do not block; mark neutral audit
            add("liquidity", "neutral", "liquidity_unknown", 0.0, detail="depth_unavailable")

        # ── Spread ─────────────────────────────────────────────────────
        spread = float(book.get("spread_bps") or 0)
        if spread > self.max_spread_bps:
            add("spread", "block", "spread_too_wide", 0.0, detail=f"spread_bps={spread:.1f}")
        elif spread > 0:
            add("spread", "neutral", "spread_ok", 0.25, detail=f"spread_bps={spread:.1f}")

        _ = TREND_SCORE_PRIORITY  # retained for anti-redundancy tooling
        return out

    def _merge_submissions(self, base: list[FactorContribution], symbol: str) -> list[FactorContribution]:
        merged = list(base)
        for sub in self._submissions:
            if sub.symbol and sub.symbol != symbol:
                continue
            for c in sub.contributions:
                w = float(c.weight) * float(sub.priority or 1.0)
                merged.append(
                    FactorContribution(
                        factor=c.factor,
                        side=c.side,
                        weight=w,
                        code=f"strategy:{sub.strategy_id}:{c.code}",
                        detail=c.detail or f"from:{sub.strategy_id}",
                    )
                )
        return merged

    def combine(
        self,
        *,
        symbol: str,
        contributions: list[FactorContribution],
        strategy_enabled: bool = True,
    ) -> TradeSignal:
        """Combine factor contributions into a single TradeSignal."""
        if not strategy_enabled:
            return TradeSignal(
                action="hold",
                symbol=symbol,
                confidence=0.0,
                reasons=("strategy_disabled_manual",),
                allow_trade=False,
                factor_breakdown=tuple(c.as_dict() for c in contributions),
                inputs_used=tuple(SIGNAL_INPUT_FACTORS),
            )

        blocks = [c for c in contributions if c.side == "block"]
        if blocks:
            return TradeSignal(
                action="hold",
                symbol=symbol,
                confidence=0.0,
                reasons=tuple(c.code for c in blocks),
                allow_trade=False,
                confirmations=tuple(c.code for c in contributions if c.side in {"buy", "sell", "neutral"}),
                required_confirmations=self.min_confirmations,
                factor_breakdown=tuple(c.as_dict() for c in contributions),
                inputs_used=tuple(sorted({c.factor for c in contributions})),
            )

        # ADX sideways filter: need non-trend confirmations
        sideways = any(c.factor == "adx" and c.code == "adx_sideways" for c in contributions)
        if sideways:
            non_trend = [
                c
                for c in contributions
                if c.side in {"buy", "sell"}
                and c.factor not in {"ema", "macd", "adx"}
                and not any(t in c.code for t in ("ema_", "macd_", "supertrend_"))
            ]
            if len([c for c in non_trend if c.side == "buy"]) < 2 and len(
                [c for c in non_trend if c.side == "sell"]
            ) < 2:
                return TradeSignal(
                    action="hold",
                    symbol=symbol,
                    confidence=0.0,
                    reasons=("adx_sideways_filter", "await_non_trend_confirmation"),
                    allow_trade=False,
                    confirmations=tuple(c.code for c in contributions if c.side in {"buy", "sell"}),
                    required_confirmations=self.min_confirmations,
                    factor_breakdown=tuple(c.as_dict() for c in contributions),
                    inputs_used=tuple(sorted({c.factor for c in contributions})),
                )

        buy_votes = [c for c in contributions if c.side == "buy"]
        sell_votes = [c for c in contributions if c.side == "sell"]
        buy_weight = sum(c.weight for c in buy_votes)
        sell_weight = sum(c.weight for c in sell_votes)
        buy_codes = [c.code for c in buy_votes]
        sell_codes = [c.code for c in sell_votes]
        factors_used = tuple(sorted({c.factor for c in contributions}))
        breakdown = tuple(c.as_dict() for c in contributions)

        if len(buy_votes) >= self.min_confirmations and buy_weight > sell_weight:
            conf = min(1.0, buy_weight / 8.0)
            return TradeSignal(
                action="buy",
                symbol=symbol,
                confidence=conf,
                reasons=tuple(buy_codes),
                allow_trade=True,
                confirmations=tuple(buy_codes),
                required_confirmations=self.min_confirmations,
                factor_breakdown=breakdown,
                inputs_used=factors_used,
            )
        if len(sell_votes) >= self.min_confirmations and sell_weight > buy_weight:
            conf = min(1.0, sell_weight / 8.0)
            return TradeSignal(
                action="sell",
                symbol=symbol,
                confidence=conf,
                reasons=tuple(sell_codes),
                allow_trade=True,
                confirmations=tuple(sell_codes),
                required_confirmations=self.min_confirmations,
                factor_breakdown=breakdown,
                inputs_used=factors_used,
            )
        return TradeSignal(
            action="hold",
            symbol=symbol,
            confidence=0.0,
            reasons=(
                "insufficient_multi_confirmations",
                f"buy={len(buy_votes)}",
                f"sell={len(sell_votes)}",
            ),
            allow_trade=False,
            confirmations=tuple(sorted(set(buy_codes + sell_codes))),
            required_confirmations=self.min_confirmations,
            factor_breakdown=breakdown,
            inputs_used=factors_used,
        )

    def generate(
        self,
        *,
        symbol: str,
        analysis: AnalysisSnapshot,
        market: MarketSnapshot,
        strategy_enabled: bool = True,
        mtf: dict[str, Any] | None = None,
        clear_queue: bool = True,
    ) -> TradeSignal:
        """Central entry: build factor votes from analysis + strategy submissions."""
        if not strategy_enabled:
            sig = TradeSignal(
                action="hold",
                symbol=symbol,
                confidence=0.0,
                reasons=("strategy_disabled_manual",),
                allow_trade=False,
                inputs_used=SIGNAL_INPUT_FACTORS,
            )
            if clear_queue:
                self.clear_submissions()
            return sig
        if not analysis.ready or not market.ready:
            sig = TradeSignal(
                action="hold",
                symbol=symbol,
                confidence=0.0,
                reasons=("analysis_or_market_not_ready",),
                allow_trade=False,
                required_confirmations=self.min_confirmations,
                inputs_used=SIGNAL_INPUT_FACTORS,
            )
            if clear_queue:
                self.clear_submissions()
            return sig

        core = self.collect_core_contributions(analysis=analysis, market=market, mtf=mtf)
        merged = self._merge_submissions(core, symbol)
        signal = self.combine(symbol=symbol, contributions=merged, strategy_enabled=True)
        if clear_queue:
            self.clear_submissions()
        return signal
