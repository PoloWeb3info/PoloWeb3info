"""Multi-indicator confirmed Buy/Sell signals (PRD §2 #5, #6)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.analysis.indicators import (
    TREND_SCORE_FAMILY,
    TREND_SCORE_PRIORITY,
    IndicatorConfig,
)
from spot_ta_bot.modules.market.engine import MarketSnapshot


@dataclass(frozen=True)
class TradeSignal:
    action: str  # hold | buy | sell
    symbol: str
    confidence: float
    reasons: tuple[str, ...]
    allow_trade: bool
    confirmations: tuple[str, ...] = ()
    required_confirmations: int = 3


class SignalEngine:
    name = "signals"

    def __init__(self, indicator_cfg: IndicatorConfig | None = None, min_confirmations: int = 3) -> None:
        self.indicator_cfg = indicator_cfg or IndicatorConfig()
        self.min_confirmations = max(2, int(min_confirmations))

    def generate(
        self,
        *,
        symbol: str,
        analysis: AnalysisSnapshot,
        market: MarketSnapshot,
        strategy_enabled: bool = True,
    ) -> TradeSignal:
        if not strategy_enabled:
            return TradeSignal(
                action="hold",
                symbol=symbol,
                confidence=0.0,
                reasons=("strategy_disabled_manual",),
                allow_trade=False,
            )
        if not analysis.ready or not market.ready:
            return TradeSignal(
                action="hold",
                symbol=symbol,
                confidence=0.0,
                reasons=("analysis_or_market_not_ready",),
                allow_trade=False,
                required_confirmations=self.min_confirmations,
            )

        vals = (analysis.indicators or {}).get("values") or {}
        reg = analysis.regression or {}
        cfg = self.indicator_cfg
        buy_votes: list[str] = []
        sell_votes: list[str] = []
        buy_weight = 0.0
        sell_weight = 0.0
        # Track which trend-family members already contributed (anti-redundancy §6.1)
        trend_buy_used: set[str] = set()
        trend_sell_used: set[str] = set()
        anti = bool(getattr(cfg, "anti_redundancy", True))
        secondary_scale = float(getattr(cfg, "trend_family_secondary_weight_scale", 0.25) or 0.25)

        def _on(iid: str) -> bool:
            return cfg.is_enabled(iid) if hasattr(cfg, "is_enabled") else True

        def _w(iid: str) -> float:
            weights = getattr(cfg, "weights", None) or {}
            return float(weights.get(iid, 1.0))

        def _add_vote(side: str, iid: str, code: str) -> None:
            nonlocal buy_weight, sell_weight
            w = _w(iid)
            if anti and iid in TREND_SCORE_FAMILY:
                used = trend_buy_used if side == "buy" else trend_sell_used
                if used:
                    # Correlated trend vote — keep reason for audit, scale weight down
                    w *= secondary_scale
                    code = f"{code}_corr_scaled"
                used.add(iid)
            if side == "buy":
                buy_votes.append(code)
                buy_weight += w
            else:
                sell_votes.append(code)
                sell_weight += w

        # Prefer EMA as primary trend vote when multiple trend-family signals fire
        ema_f = vals.get("ema_9", vals.get("ema_fast"))
        ema_s = vals.get("ema_20", vals.get("ema_slow"))
        if _on("ema") and ema_f is not None and ema_s is not None:
            if ema_f > ema_s:
                _add_vote("buy", "ema", "ema_crossover_bullish")
            elif ema_f < ema_s:
                _add_vote("sell", "ema", "ema_crossover_bearish")

        rsi = vals.get("rsi")
        if _on("rsi") and rsi is not None:
            if rsi <= cfg.rsi_buy_below:
                _add_vote("buy", "rsi", "rsi_oversold")
            elif rsi >= cfg.rsi_sell_above:
                _add_vote("sell", "rsi", "rsi_overbought")
        if _on("rsi") and vals.get("rsi_divergence") == "bullish":
            _add_vote("buy", "rsi", "rsi_bullish_divergence")
        elif _on("rsi") and vals.get("rsi_divergence") == "bearish":
            _add_vote("sell", "rsi", "rsi_bearish_divergence")

        hist = vals.get("macd_hist")
        if _on("macd") and hist is not None:
            if hist > 0:
                _add_vote("buy", "macd", "macd_hist_pos")
            elif hist < 0:
                _add_vote("sell", "macd", "macd_hist_neg")

        # Optional Supertrend — same trend family as EMA/MACD
        if _on("supertrend"):
            st_dir = vals.get("supertrend_direction")
            if st_dir == 1:
                _add_vote("buy", "supertrend", "supertrend_bullish")
            elif st_dir == -1:
                _add_vote("sell", "supertrend", "supertrend_bearish")

        close = vals.get("close")
        bb_u, bb_l = vals.get("bb_upper"), vals.get("bb_lower")
        if _on("bollinger") and close is not None:
            if bb_l is not None and close <= bb_l:
                _add_vote("buy", "bollinger", "close_lte_bb_lower")
            if bb_u is not None and close >= bb_u:
                _add_vote("sell", "bollinger", "close_gte_bb_upper")

        if _on("adx") and vals.get("adx_regime") == "trending":
            if (vals.get("plus_di") or 0) > (vals.get("minus_di") or 0):
                _add_vote("buy", "adx", "adx_trending_plus_di")
            elif (vals.get("minus_di") or 0) > (vals.get("plus_di") or 0):
                _add_vote("sell", "adx", "adx_trending_minus_di")

        if _on("vwap"):
            if vals.get("price_vs_vwap") == "above":
                _add_vote("buy", "vwap", "price_above_vwap")
            elif vals.get("price_vs_vwap") == "below":
                _add_vote("sell", "vwap", "price_below_vwap")

        # §5.2–§5.4 regression signals (Spot-only: exits never open shorts)
        reg_signals_on = reg.get("signals_enabled", True)
        channel_signals = reg.get("channel_signals") or {}
        if reg_signals_on is not False:
            classification = (reg.get("classification") or (reg.get("trend_analysis") or {}).get("classification") or "")
            legacy = reg.get("trend")
            bullish = classification == "bullish" or legacy == "up"
            bearish = classification == "bearish" or legacy == "down"
            if bullish and reg.get("near_lower"):
                buy_votes.append("reg_near_lower_uptrend")
                buy_weight += 1.0
            if bearish and reg.get("near_upper"):
                sell_votes.append("reg_near_upper_downtrend")
                sell_weight += 1.0

            for code in channel_signals.get("buy_candidates") or []:
                buy_votes.append(f"reg5_4_{code}")
                buy_weight += 1.0
            for code in channel_signals.get("exit_candidates") or []:
                sell_votes.append(f"reg5_4_{code}")
                sell_weight += 1.0
            for code in channel_signals.get("breakout_candidates") or []:
                if code.endswith("_up") or "breakout_up" in code:
                    buy_votes.append(f"reg5_4_{code}")
                    buy_weight += 1.0
                else:
                    sell_votes.append(f"reg5_4_{code}")
                    sell_weight += 1.0
            for code in channel_signals.get("warnings") or []:
                sell_votes.append(f"reg5_4_{code}")
                sell_weight += 1.0

        structure = (market.structure or {}).get("trend")
        if structure == "uptrend":
            buy_votes.append("structure_uptrend")
            buy_weight += 1.0
        elif structure == "downtrend":
            sell_votes.append("structure_downtrend")
            sell_weight += 1.0

        vol_ratio = vals.get("volume_ratio") or (market.volume or {}).get("ratio") or 0
        if _on("volume") and vol_ratio >= 1.2:
            if buy_weight >= sell_weight:
                _add_vote("buy", "volume", "volume_expansion")
            else:
                _add_vote("sell", "volume", "volume_expansion")

        # ADX sideways filter: when sideways, require extra confirmations (don't trust trend family alone)
        if _on("adx") and vals.get("adx_regime") == "sideways":
            # Zero out scaled trend-family dominance by requiring non-trend confirmations
            non_trend_buy = [v for v in buy_votes if not any(t in v for t in ("ema_", "macd_", "supertrend_"))]
            non_trend_sell = [v for v in sell_votes if not any(t in v for t in ("ema_", "macd_", "supertrend_"))]
            if len(non_trend_buy) < 2 and len(non_trend_sell) < 2:
                return TradeSignal(
                    action="hold",
                    symbol=symbol,
                    confidence=0.0,
                    reasons=("adx_sideways_filter", "await_non_trend_confirmation"),
                    allow_trade=False,
                    confirmations=tuple(sorted(set(buy_votes + sell_votes))),
                    required_confirmations=self.min_confirmations,
                )

        spread = (market.order_book or {}).get("spread_bps") or 0
        if spread > 25:
            return TradeSignal(
                action="hold",
                symbol=symbol,
                confidence=0.0,
                reasons=("spread_too_wide", f"spread_bps={spread:.1f}"),
                allow_trade=False,
                required_confirmations=self.min_confirmations,
            )

        use_weights = True
        buy_leads = buy_weight > sell_weight
        sell_leads = sell_weight > buy_weight
        # Silence unused import warning helpers
        _ = TREND_SCORE_PRIORITY

        if len(buy_votes) >= self.min_confirmations and buy_leads:
            conf = min(1.0, (buy_weight if use_weights else float(len(buy_votes))) / 6.0)
            return TradeSignal(
                action="buy",
                symbol=symbol,
                confidence=conf,
                reasons=tuple(buy_votes),
                allow_trade=True,
                confirmations=tuple(buy_votes),
                required_confirmations=self.min_confirmations,
            )
        if len(sell_votes) >= self.min_confirmations and sell_leads:
            conf = min(1.0, (sell_weight if use_weights else float(len(sell_votes))) / 6.0)
            return TradeSignal(
                action="sell",
                symbol=symbol,
                confidence=conf,
                reasons=tuple(sell_votes),
                allow_trade=True,
                confirmations=tuple(sell_votes),
                required_confirmations=self.min_confirmations,
            )
        return TradeSignal(
            action="hold",
            symbol=symbol,
            confidence=0.0,
            reasons=("insufficient_multi_confirmations", f"buy={len(buy_votes)}", f"sell={len(sell_votes)}"),
            allow_trade=False,
            confirmations=tuple(sorted(set(buy_votes + sell_votes))),
            required_confirmations=self.min_confirmations,
        )
