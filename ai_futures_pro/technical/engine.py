"""Step 3.4 — Technical Indicator Engine with feature selection.

All indicators are computed, but correlated/redundant signals are collapsed into
feature families so the same information is not over-counted in multi-confirm.
"""

from __future__ import annotations

from typing import Any

from ai_futures_pro.analysis.indicators import (
    adx,
    atr,
    bollinger,
    correlation_matrix,
    ema,
    macd,
    rsi,
    stochastic_rsi,
    volume_ma,
    vwap,
)
from ai_futures_pro.candles.engine import CandleSeries


# Families for feature selection — pick at most one primary vote per family
FEATURE_FAMILIES: dict[str, list[str]] = {
    "trend": ["ema_stack", "adx_trend"],
    "momentum": ["rsi", "macd", "stoch_rsi"],
    "volatility": ["atr_regime", "bollinger"],
    "volume_price": ["vwap", "volume_ma"],
}

FAMILY_PRIORITY: dict[str, list[str]] = {
    "trend": ["ema_stack", "adx_trend"],
    "momentum": ["macd", "rsi", "stoch_rsi"],  # MACD preferred over RSI/Stoch when correlated
    "volatility": ["atr_regime", "bollinger"],
    "volume_price": ["volume_ma", "vwap"],
}


class TechnicalEngine:
    name = "technical_engine"

    def compute(self, series: CandleSeries) -> dict[str, Any]:
        c, h, l, v = series.closes, series.highs, series.lows, series.volumes
        if len(c) < 60:
            return {"step": "3.4", "status": "insufficient_bars"}

        e9 = ema(c, 9)
        e21 = ema(c, 21)
        e50 = ema(c, 50)
        e200 = ema(c, 200)
        r = rsi(c, 14)
        macd_line, macd_sig, macd_hist = macd(c)
        a = atr(h, l, c, 14)
        vw = vwap(h, l, c, v)
        bb_u, bb_m, bb_l = bollinger(c, 20, 2.0)
        adx_v, pdi, mdi = adx(h, l, c, 14)
        stoch_k, stoch_d = stochastic_rsi(c, 14, 14, 3)
        vma = volume_ma(v, 20)

        atr_now = a[-1] or 0.0
        atr_prev = a[-5] if len(a) >= 5 and a[-5] is not None else atr_now
        vol_regime = "expansion" if atr_now > (atr_prev or 0) * 1.15 else "compression"

        # EMA stack roles
        stack_bull = (
            e9[-1] is not None
            and e21[-1] is not None
            and e50[-1] is not None
            and e9[-1] > e21[-1] > e50[-1]
        )
        stack_bear = (
            e9[-1] is not None
            and e21[-1] is not None
            and e50[-1] is not None
            and e9[-1] < e21[-1] < e50[-1]
        )
        long_trend = "na"
        if e50[-1] is not None and e200[-1] is not None:
            long_trend = "up" if e50[-1] > e200[-1] else "down"

        medium_trend = "na"
        if e21[-1] is not None and e50[-1] is not None:
            medium_trend = "up" if e21[-1] > e50[-1] else "down"

        short_mom = "na"
        if e9[-1] is not None and e21[-1] is not None:
            short_mom = "up" if e9[-1] > e21[-1] else "down"

        # Signed feature series for correlation (last N usable values)
        def _signed_ema_gap(fast: list[float | None], slow: list[float | None]) -> list[float | None]:
            return [
                None if a is None or b is None else (a - b)
                for a, b in zip(fast, slow)
            ]

        feature_series = {
            "ema_stack": _signed_ema_gap(e9, e50),
            "rsi": r,
            "macd": macd_hist,
            "stoch_rsi": stoch_k,
            "adx_trend": [
                None
                if adx_v[i] is None or pdi[i] is None or mdi[i] is None
                else (pdi[i] - mdi[i]) * (adx_v[i] / 100.0)
                for i in range(len(c))
            ],
            "atr_regime": a,
            "bollinger": [
                None
                if bb_u[i] is None or bb_l[i] is None or bb_u[i] == bb_l[i]
                else (c[i] - bb_l[i]) / (bb_u[i] - bb_l[i])
                for i in range(len(c))
            ],
            "vwap": [
                None if vw[i] is None or vw[i] == 0 else (c[i] - vw[i]) / vw[i]
                for i in range(len(c))
            ],
            "volume_ma": [
                None if vma[i] is None or vma[i] == 0 else v[i] / vma[i]
                for i in range(len(c))
            ],
        }
        corr = correlation_matrix(feature_series, lookback=40)

        # Directional votes per atomic feature
        votes: dict[str, dict[str, Any]] = {}
        rsi_now = r[-1]
        votes["rsi"] = {
            "side": "bull" if rsi_now is not None and rsi_now > 55 else "bear" if rsi_now is not None and rsi_now < 45 else "neutral",
            "value": rsi_now,
        }
        mh = macd_hist[-1]
        votes["macd"] = {
            "side": "bull" if mh is not None and mh > 0 else "bear" if mh is not None and mh < 0 else "neutral",
            "value": mh,
        }
        sk = stoch_k[-1]
        votes["stoch_rsi"] = {
            "side": "bull" if sk is not None and sk > 55 else "bear" if sk is not None and sk < 45 else "neutral",
            "value": sk,
        }
        votes["ema_stack"] = {
            "side": "bull" if stack_bull else "bear" if stack_bear else "neutral",
            "value": {
                "short": short_mom,
                "medium": medium_trend,
                "long": long_trend,
            },
        }
        adx_now = adx_v[-1]
        votes["adx_trend"] = {
            "side": (
                "bull"
                if adx_now is not None and adx_now >= 20 and (pdi[-1] or 0) > (mdi[-1] or 0)
                else "bear"
                if adx_now is not None and adx_now >= 20 and (mdi[-1] or 0) > (pdi[-1] or 0)
                else "neutral"
            ),
            "value": adx_now,
            "plus_di": pdi[-1],
            "minus_di": mdi[-1],
            "strong": adx_now is not None and adx_now >= 25,
        }
        bb_pos = feature_series["bollinger"][-1]
        votes["bollinger"] = {
            "side": "bull" if bb_pos is not None and bb_pos < 0.2 else "bear" if bb_pos is not None and bb_pos > 0.8 else "neutral",
            "value": bb_pos,
        }
        votes["atr_regime"] = {
            "side": "neutral",  # volatility context, not direction
            "value": atr_now,
            "regime": vol_regime,
        }
        vw_side = feature_series["vwap"][-1]
        votes["vwap"] = {
            "side": "bull" if vw_side is not None and vw_side > 0 else "bear" if vw_side is not None and vw_side < 0 else "neutral",
            "value": vw[-1],
        }
        rel_vol = feature_series["volume_ma"][-1]
        votes["volume_ma"] = {
            "side": "bull" if rel_vol is not None and rel_vol >= 1.2 and short_mom == "up" else "bear" if rel_vol is not None and rel_vol >= 1.2 and short_mom == "down" else "neutral",
            "value": rel_vol,
            "confirm": rel_vol is not None and rel_vol >= 1.2,
        }

        selected, dropped, family_votes = self._select_features(votes, corr)

        # Independent technical confirms: one per selected family with directional vote
        tech_bull = sum(1 for f, v in family_votes.items() if v.get("side") == "bull")
        tech_bear = sum(1 for f, v in family_votes.items() if v.get("side") == "bear")

        return {
            "step": "3.4",
            "engine": "technical_indicator_v1",
            "status": "ok",
            "indicators": {
                "ema9": e9[-1],
                "ema21": e21[-1],
                "ema50": e50[-1],
                "ema200": e200[-1],
                "rsi14": rsi_now,
                "macd": macd_line[-1],
                "macd_signal": macd_sig[-1],
                "macd_hist": mh,
                "atr14": atr_now,
                "vwap": vw[-1],
                "bollinger": {"upper": bb_u[-1], "mid": bb_m[-1], "lower": bb_l[-1]},
                "adx": adx_now,
                "plus_di": pdi[-1],
                "minus_di": mdi[-1],
                "stoch_rsi_k": sk,
                "stoch_rsi_d": stoch_d[-1],
                "volume_ma20": vma[-1],
                "rel_volume": rel_vol,
            },
            "roles": {
                "ema9": "short_momentum",
                "ema21": "trend_confirmation",
                "ema50": "medium_trend",
                "ema200": "long_trend",
                "rsi14": "momentum",
                "macd": "momentum_change",
                "atr14": "volatility_sl",
                "vwap": "average_price_reference",
                "bollinger": "volatility",
                "adx": "trend_strength",
                "stoch_rsi": "momentum_timing",
                "volume_ma": "volume_confirmation",
            },
            "trend": medium_trend,
            "short_momentum": short_mom,
            "long_trend": long_trend,
            "volatility_regime": vol_regime,
            "atr": atr_now,
            # backward-compatible keys used elsewhere
            "ema20": e21[-1],
            "ema50": e50[-1],
            "rsi": rsi_now,
            "macd_hist": mh,
            "votes": votes,
            "feature_selection": {
                "families": FEATURE_FAMILIES,
                "selected": selected,
                "dropped_as_redundant": dropped,
                "family_votes": family_votes,
                "correlation_pairs": self._high_corr_pairs(corr, threshold=0.75),
                "rule": "correlated_indicators_count_once_per_family",
            },
            "tech_score": {
                "bull_families": tech_bull,
                "bear_families": tech_bear,
                "bias": "bull"
                if tech_bull > tech_bear
                else "bear"
                if tech_bear > tech_bull
                else "neutral",
            },
            "rule": "all_indicators_together_do_not_increase_accuracy",
        }

    def _high_corr_pairs(
        self, corr: dict[str, dict[str, float | None]], threshold: float
    ) -> list[dict[str, Any]]:
        seen = set()
        pairs = []
        for a, row in corr.items():
            for b, val in row.items():
                if a >= b or val is None:
                    continue
                if abs(val) >= threshold:
                    key = (a, b)
                    if key in seen:
                        continue
                    seen.add(key)
                    pairs.append({"a": a, "b": b, "corr": round(val, 3)})
        return pairs

    def _select_features(
        self,
        votes: dict[str, dict[str, Any]],
        corr: dict[str, dict[str, float | None]],
    ) -> tuple[list[str], list[dict[str, Any]], dict[str, dict[str, Any]]]:
        selected: list[str] = []
        dropped: list[dict[str, Any]] = []
        family_votes: dict[str, dict[str, Any]] = {}

        for family, members in FEATURE_FAMILIES.items():
            # Prefer priority order; drop later members if highly correlated with a kept one
            kept: list[str] = []
            for name in FAMILY_PRIORITY.get(family, members):
                if name not in votes:
                    continue
                redundant = False
                for k in kept:
                    cv = (corr.get(name) or {}).get(k)
                    if cv is not None and abs(cv) >= 0.75:
                        dropped.append(
                            {
                                "feature": name,
                                "family": family,
                                "correlated_with": k,
                                "corr": round(cv, 3),
                                "reason": "high_correlation_redundant",
                            }
                        )
                        redundant = True
                        break
                if not redundant:
                    kept.append(name)
                    selected.append(name)
            # Family vote = first directional kept feature (priority order)
            side = "neutral"
            primary = None
            for name in kept:
                s = (votes.get(name) or {}).get("side")
                if s in {"bull", "bear"}:
                    side = s
                    primary = name
                    break
            family_votes[family] = {
                "side": side,
                "primary": primary,
                "members_kept": kept,
            }
        return selected, dropped, family_votes
