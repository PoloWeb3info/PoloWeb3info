"""Step 3.3 — Liquidity & Smart Money Analysis.

BSL / SSL, equal highs/lows, liquidity sweep, order block, FVG / imbalance,
supply / demand, premium / discount.

Hard rule: a level touch alone never places. After a liquidity sweep the engine
requires price-structure confirmation (CHoCH / BOS / displacement) before the
setup is marked entry-eligible.
"""

from __future__ import annotations

from typing import Any

from ai_futures_pro.analysis.indicators import atr
from ai_futures_pro.candles.engine import CandleSeries


class LiquidityEngine:
    name = "liquidity_engine"

    def detect(
        self,
        series: CandleSeries,
        *,
        lookback: int = 40,
        structure: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        n = len(series.closes)
        if n < max(25, lookback // 2):
            return {
                "step": "3.3",
                "status": "insufficient_bars",
                "sweeps": [],
                "rule": "level_touch_alone_never_places",
            }

        o = series.opens
        h = series.highs
        l = series.lows
        c = series.closes
        atr_series = atr(h, l, c, 14)
        atr_now = atr_series[-1] or (c[-1] * 0.01)
        tol = max(atr_now * 0.15, (max(h[-lookback:]) - min(l[-lookback:])) * 0.0015)

        # --- Equal highs / lows → buy-side / sell-side liquidity pools ---
        eq_highs = self._equal_levels(h[-(lookback + 1) : -1] or h[:-1], tol)
        eq_lows = self._equal_levels(l[-(lookback + 1) : -1] or l[:-1], tol)
        # Buy-side liquidity sits above equal highs (stops of shorts / breakout buys)
        # Sell-side liquidity sits below equal lows (stops of longs)
        bsl_level = max(eq_highs) if eq_highs else max(h[-lookback:-1] or h[:-1] or [h[-1]])
        ssl_level = min(eq_lows) if eq_lows else min(l[-lookback:-1] or l[:-1] or [l[-1]])

        buy_side_liquidity = {
            "level": bsl_level,
            "source": "equal_highs" if eq_highs else "swing_high_proxy",
            "equal_highs": eq_highs[-3:],
        }
        sell_side_liquidity = {
            "level": ssl_level,
            "source": "equal_lows" if eq_lows else "swing_low_proxy",
            "equal_lows": eq_lows[-3:],
        }

        # --- Liquidity sweeps (wick beyond pool, close back inside) ---
        sweeps: list[dict[str, Any]] = []
        # Scan last few bars for sweep events (not only final bar)
        for i in range(max(1, n - 6), n):
            # SSL sweep (bullish grab): pierce below SSL then reclaim
            if l[i] < ssl_level - atr_now * 0.05 and c[i] > ssl_level:
                sweeps.append(
                    {
                        "side": "bullish_sweep",
                        "pool": "sell_side_liquidity",
                        "level": ssl_level,
                        "bar_index": i,
                        "wick": l[i],
                        "close": c[i],
                    }
                )
            # BSL sweep (bearish grab): pierce above BSL then reject
            if h[i] > bsl_level + atr_now * 0.05 and c[i] < bsl_level:
                sweeps.append(
                    {
                        "side": "bearish_sweep",
                        "pool": "buy_side_liquidity",
                        "level": bsl_level,
                        "bar_index": i,
                        "wick": h[i],
                        "close": c[i],
                    }
                )

        # Deduplicate by side keeping latest
        by_side: dict[str, dict[str, Any]] = {}
        for s in sweeps:
            by_side[s["side"]] = s
        sweeps = list(by_side.values())

        # --- Fair Value Gaps / Imbalance ---
        fvgs = self._detect_fvgs(o, h, l, c, atr_now)
        imbalances = [
            {
                "side": f["side"],
                "top": f["top"],
                "bottom": f["bottom"],
                "kind": "imbalance",
            }
            for f in fvgs
            if f.get("unfilled")
        ]

        # --- Order Blocks: last opposing candle before displacement ---
        order_blocks = self._detect_order_blocks(o, h, l, c, atr_now)

        # --- Supply / Demand zones from recent swings ---
        window = min(lookback, n)
        supply_top = max(h[-window:])
        supply_bottom = supply_top - atr_now * 0.6
        demand_bottom = min(l[-window:])
        demand_top = demand_bottom + atr_now * 0.6
        supply_zone = {"top": supply_top, "bottom": supply_bottom, "mid": (supply_top + supply_bottom) / 2}
        demand_zone = {"top": demand_top, "bottom": demand_bottom, "mid": (demand_top + demand_bottom) / 2}

        # --- Premium / Discount relative to recent dealing range ---
        range_high = max(h[-window:])
        range_low = min(l[-window:])
        mid = (range_high + range_low) / 2 if range_high > range_low else c[-1]
        px = c[-1]
        if px >= mid + atr_now * 0.1:
            premium_discount = "premium"
        elif px <= mid - atr_now * 0.1:
            premium_discount = "discount"
        else:
            premium_discount = "equilibrium"

        # --- Structure confirmation after sweep (image logic) ---
        structure = structure or {}
        confirmation = self._structure_after_sweep(sweeps, structure, c, h, l, atr_now)

        near_touch = {
            "bsl": abs(px - bsl_level) <= atr_now * 0.35,
            "ssl": abs(px - ssl_level) <= atr_now * 0.35,
            "supply": supply_bottom <= px <= supply_top,
            "demand": demand_bottom <= px <= demand_top,
            "fvg": any(f["bottom"] <= px <= f["top"] for f in fvgs if f.get("unfilled")),
            "order_block": any(ob["bottom"] <= px <= ob["top"] for ob in order_blocks),
        }

        entry_eligible = bool(confirmation.get("confirmed"))
        # Explicit hard rule payload
        touch_only = any(near_touch.values()) and not entry_eligible

        return {
            "step": "3.3",
            "engine": "liquidity_smart_money_v1",
            "status": "ok",
            "buy_side_liquidity": buy_side_liquidity,
            "sell_side_liquidity": sell_side_liquidity,
            "equal_highs": eq_highs[-3:],
            "equal_lows": eq_lows[-3:],
            "sweeps": sweeps,
            "order_blocks": order_blocks[-3:],
            "fair_value_gaps": fvgs[-4:],
            "imbalances": imbalances[-4:],
            "supply_zone": supply_zone,
            "demand_zone": demand_zone,
            "premium_discount": {
                "zone": premium_discount,
                "range_high": range_high,
                "range_low": range_low,
                "equilibrium": mid,
                "price": px,
            },
            "near_touch": near_touch,
            "structure_confirmation": confirmation,
            "entry_eligible": entry_eligible,
            "touch_only_blocked": touch_only,
            "rule": "level_touch_alone_never_places",
            "sweep_rule": "liquidity_sweep_requires_structure_confirmation",
        }

    def _equal_levels(self, values: list[float], tol: float) -> list[float]:
        if len(values) < 2:
            return []
        levels: list[float] = []
        for i in range(len(values)):
            for j in range(i + 1, len(values)):
                if abs(values[i] - values[j]) <= tol:
                    levels.append(round((values[i] + values[j]) / 2, 8))
        # unique sorted
        uniq: list[float] = []
        for lv in sorted(set(levels)):
            if not uniq or abs(lv - uniq[-1]) > tol:
                uniq.append(lv)
        return uniq

    def _detect_fvgs(
        self,
        o: list[float],
        h: list[float],
        l: list[float],
        c: list[float],
        atr_now: float,
    ) -> list[dict[str, Any]]:
        """3-candle FVG: bullish if low[i] > high[i-2]; bearish if high[i] < low[i-2]."""
        out: list[dict[str, Any]] = []
        n = len(c)
        for i in range(2, n):
            # Bullish FVG (imbalance up)
            if l[i] > h[i - 2] and (l[i] - h[i - 2]) >= atr_now * 0.05:
                top, bottom = l[i], h[i - 2]
                filled = any(x <= bottom for x in l[i + 1 :]) or c[-1] <= bottom
                out.append(
                    {
                        "side": "bullish",
                        "top": top,
                        "bottom": bottom,
                        "mid": (top + bottom) / 2,
                        "index": i,
                        "unfilled": not filled,
                        "kind": "FVG",
                    }
                )
            # Bearish FVG
            if h[i] < l[i - 2] and (l[i - 2] - h[i]) >= atr_now * 0.05:
                top, bottom = l[i - 2], h[i]
                filled = any(x >= top for x in h[i + 1 :]) or c[-1] >= top
                out.append(
                    {
                        "side": "bearish",
                        "top": top,
                        "bottom": bottom,
                        "mid": (top + bottom) / 2,
                        "index": i,
                        "unfilled": not filled,
                        "kind": "FVG",
                    }
                )
        return out

    def _detect_order_blocks(
        self,
        o: list[float],
        h: list[float],
        l: list[float],
        c: list[float],
        atr_now: float,
    ) -> list[dict[str, Any]]:
        """Last opposing candle before a displacement (body >= 1.2× ATR)."""
        out: list[dict[str, Any]] = []
        n = len(c)
        for i in range(2, n):
            body = abs(c[i] - o[i])
            if body < atr_now * 1.2:
                continue
            # Bullish displacement: strong up candle → bullish OB is prior down candle
            if c[i] > o[i] and i >= 1 and c[i - 1] < o[i - 1]:
                out.append(
                    {
                        "side": "bullish",
                        "top": max(o[i - 1], c[i - 1]),
                        "bottom": min(o[i - 1], c[i - 1], l[i - 1]),
                        "index": i - 1,
                        "displacement_index": i,
                    }
                )
            # Bearish displacement: strong down candle → bearish OB is prior up candle
            if c[i] < o[i] and i >= 1 and c[i - 1] > o[i - 1]:
                out.append(
                    {
                        "side": "bearish",
                        "top": max(o[i - 1], c[i - 1], h[i - 1]),
                        "bottom": min(o[i - 1], c[i - 1]),
                        "index": i - 1,
                        "displacement_index": i,
                    }
                )
        return out

    def _structure_after_sweep(
        self,
        sweeps: list[dict[str, Any]],
        structure: dict[str, Any],
        closes: list[float],
        highs: list[float],
        lows: list[float],
        atr_now: float,
    ) -> dict[str, Any]:
        """After SSL sweep → need bullish CHoCH/BOS/displacement; after BSL → bearish."""
        if not sweeps:
            return {
                "confirmed": False,
                "reason": "no_sweep",
                "required": "structure_confirmation_after_sweep",
            }

        event = structure.get("event")
        flags = structure.get("flags") or {}
        trend_state = structure.get("trend_state")
        confirmed = False
        reasons: list[str] = []

        for sw in sweeps:
            if sw["side"] == "bullish_sweep":
                ok = event in {"CHoCH_up", "BOS_up"} or trend_state in {
                    "reversal_bullish",
                    "continuation_bullish",
                }
                # Displacement proxy: recent up body strength after sweep bar
                si = int(sw.get("bar_index") or len(closes) - 1)
                disp = False
                for j in range(si, min(len(closes), si + 4)):
                    if closes[j] - min(closes[max(0, j - 1)], closes[j]) >= atr_now * 0.8:
                        if closes[j] > (closes[j - 1] if j else closes[j]):
                            disp = True
                if ok or (disp and (flags.get("choch") or flags.get("bos") or event)):
                    confirmed = True
                    reasons.append(f"ssl_sweep+{event or trend_state or 'displacement'}")
                elif disp:
                    reasons.append("ssl_sweep_displacement_waiting_clear_bos_choch")
                else:
                    reasons.append("ssl_sweep_waiting_structure")
            elif sw["side"] == "bearish_sweep":
                ok = event in {"CHoCH_down", "BOS_down"} or trend_state in {
                    "reversal_bearish",
                    "continuation_bearish",
                }
                si = int(sw.get("bar_index") or len(closes) - 1)
                disp = False
                for j in range(si, min(len(closes), si + 4)):
                    prev = closes[j - 1] if j else closes[j]
                    if prev - closes[j] >= atr_now * 0.8:
                        disp = True
                if ok or (disp and (flags.get("choch") or flags.get("bos") or event)):
                    confirmed = True
                    reasons.append(f"bsl_sweep+{event or trend_state or 'displacement'}")
                elif disp:
                    reasons.append("bsl_sweep_displacement_waiting_clear_bos_choch")
                else:
                    reasons.append("bsl_sweep_waiting_structure")

        return {
            "confirmed": confirmed,
            "reasons": reasons,
            "structure_event": event,
            "trend_state": trend_state,
            "required": "structure_confirmation_after_sweep",
            "rule": "level_touch_alone_never_places",
        }
