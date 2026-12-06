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

        ema_f, ema_s = vals.get("ema_fast"), vals.get("ema_slow")
        if ema_f is not None and ema_s is not None:
            if ema_f > ema_s:
                buy_votes.append("ema_fast_above_slow")
            elif ema_f < ema_s:
                sell_votes.append("ema_fast_below_slow")

        rsi = vals.get("rsi")
        if rsi is not None:
            if rsi <= cfg.rsi_buy_below:
                buy_votes.append("rsi_oversold")
            elif rsi >= cfg.rsi_sell_above:
                sell_votes.append("rsi_overbought")

        hist = vals.get("macd_hist")
        if hist is not None:
            if hist > 0:
                buy_votes.append("macd_hist_pos")
            elif hist < 0:
                sell_votes.append("macd_hist_neg")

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
        if vol_ratio >= 1.2:
            # volume confirmation attaches to whichever side is leading
            if len(buy_votes) >= len(sell_votes):
                buy_votes.append("volume_expansion")
            else:
                sell_votes.append("volume_expansion")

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

        if len(buy_votes) >= self.min_confirmations and len(buy_votes) > len(sell_votes):
            conf = min(1.0, len(buy_votes) / 6.0)
            return TradeSignal(
                action="buy",
                symbol=symbol,
                confidence=conf,
                reasons=tuple(buy_votes),
                allow_trade=True,
                confirmations=tuple(buy_votes),
                required_confirmations=self.min_confirmations,
            )
        if len(sell_votes) >= self.min_confirmations and len(sell_votes) > len(buy_votes):
            conf = min(1.0, len(sell_votes) / 6.0)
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
