"""Multi-indicator confirmed Buy/Sell signals (PRD §2 #5, #6)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig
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

        def _on(iid: str) -> bool:
            return cfg.is_enabled(iid) if hasattr(cfg, "is_enabled") else True

        def _w(iid: str) -> float:
            weights = getattr(cfg, "weights", None) or {}
            return float(weights.get(iid, 1.0))

        ema_f, ema_s = vals.get("ema_fast"), vals.get("ema_slow")
        if _on("ema") and ema_f is not None and ema_s is not None:
            if ema_f > ema_s:
                buy_votes.append("ema_fast_above_slow")
                buy_weight += _w("ema")
            elif ema_f < ema_s:
                sell_votes.append("ema_fast_below_slow")
                sell_weight += _w("ema")

        rsi = vals.get("rsi")
        if _on("rsi") and rsi is not None:
            if rsi <= cfg.rsi_buy_below:
                buy_votes.append("rsi_oversold")
                buy_weight += _w("rsi")
            elif rsi >= cfg.rsi_sell_above:
                sell_votes.append("rsi_overbought")
                sell_weight += _w("rsi")

        hist = vals.get("macd_hist")
        if _on("macd") and hist is not None:
            if hist > 0:
                buy_votes.append("macd_hist_pos")
                buy_weight += _w("macd")
            elif hist < 0:
                sell_votes.append("macd_hist_neg")
                sell_weight += _w("macd")

        # Bollinger (§6) — respect enable + weight
        close = vals.get("close")
        bb_u, bb_l = vals.get("bb_upper"), vals.get("bb_lower")
        if _on("bollinger") and close is not None:
            if bb_l is not None and close <= bb_l:
                buy_votes.append("close_lte_bb_lower")
                buy_weight += _w("bollinger")
            if bb_u is not None and close >= bb_u:
                sell_votes.append("close_gte_bb_upper")
                sell_weight += _w("bollinger")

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
            if bearish and reg.get("near_upper"):
                sell_votes.append("reg_near_upper_downtrend")

            for code in channel_signals.get("buy_candidates") or []:
                buy_votes.append(f"reg5_4_{code}")
            for code in channel_signals.get("exit_candidates") or []:
                # Spot EXIT / risk-off only — never a short-entry vote
                sell_votes.append(f"reg5_4_{code}")
            for code in channel_signals.get("breakout_candidates") or []:
                if code.endswith("_up") or "breakout_up" in code:
                    buy_votes.append(f"reg5_4_{code}")
                else:
                    sell_votes.append(f"reg5_4_{code}")
            for code in channel_signals.get("warnings") or []:
                sell_votes.append(f"reg5_4_{code}")

        structure = (market.structure or {}).get("trend")
        if structure == "uptrend":
            buy_votes.append("structure_uptrend")
        elif structure == "downtrend":
            sell_votes.append("structure_downtrend")

        vol_ratio = (market.volume or {}).get("ratio") or 0
        if _on("volume") and vol_ratio >= 1.2:
            # volume confirmation attaches to whichever side is leading
            if len(buy_votes) >= len(sell_votes):
                buy_votes.append("volume_expansion")
                buy_weight += _w("volume")
            else:
                sell_votes.append("volume_expansion")
                sell_weight += _w("volume")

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

        # Prefer weighted balance when indicator weights are configured
        use_weights = bool(getattr(cfg, "weights", None))
        buy_leads = (buy_weight > sell_weight) if use_weights else (len(buy_votes) > len(sell_votes))
        sell_leads = (sell_weight > buy_weight) if use_weights else (len(sell_votes) > len(buy_votes))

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
