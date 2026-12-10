"""Step 5.3 — Trade Decision classification + structured AI output.

Initial classification thresholds — must be validated via backtest
before live trading. Output schema is the contract; values are live-derived.
"""

from __future__ import annotations

from typing import Any


# Live thresholds — entry only at ≥70; below that is watch / no-trade.
THRESHOLDS = {
    "strong_setup_min": 85.0,
    "qualified_setup_min": 70.0,
    "watch_wait_min": 60.0,
}

# Entry filters only — never invert side (OB≠SHORT, OS≠LONG).
TRADE_BLOCK = {
    "rsi_overbought": 75.0,
    "rsi_oversold": 25.0,
    "min_rr": 2.0,
    "price_extend_atr": 2.0,
    "max_spread_bps": 12.0,
    "stale_age_sec": 90.0,
    "min_rel_volume": 1.0,
}

CLASSIFICATION = {
    "strong_setup_candidate": {
        "id": "strong_setup_candidate",
        "label": "Strong Setup Candidate",
        "min": 85.0,
        "max": 100.0,
        "tradeable": True,
    },
    "qualified_setup": {
        "id": "qualified_setup",
        "label": "Qualified Setup",
        "min": 70.0,
        "max": 84.999,
        "tradeable": True,
    },
    "watch_wait": {
        "id": "watch_wait",
        "label": "Watch / Wait",
        "min": 60.0,
        "max": 69.999,
        "tradeable": False,
    },
    "no_trade": {
        "id": "no_trade",
        "label": "No Trade",
        "min": 0.0,
        "max": 59.999,
        "tradeable": False,
    },
}


def classify_setup_score(score: float) -> dict[str, Any]:
    """Map setup_score → Strong / Qualified / Watch / No Trade."""
    s = float(score or 0)
    if s >= THRESHOLDS["strong_setup_min"]:
        band = CLASSIFICATION["strong_setup_candidate"]
    elif s >= THRESHOLDS["qualified_setup_min"]:
        band = CLASSIFICATION["qualified_setup"]
    elif s >= THRESHOLDS["watch_wait_min"]:
        band = CLASSIFICATION["watch_wait"]
    else:
        band = CLASSIFICATION["no_trade"]
    return {
        **band,
        "setup_score": round(s, 3),
        "threshold_type": "initial_pending_backtest",
        "note": (
            "প্রাথমিক Classification Threshold — Live Trading-এর আগে "
            "Backtest-এ যাচাই করতে হবে"
        ),
    }


def _f(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _market_trend(report: dict[str, Any]) -> str:
    ms = (
        report.get("market_structure")
        or report.get("structure")
        or ((report.get("layers") or {}).get("price_action") or {}).get("structure")
        or {}
    )
    bias = (ms.get("bias") or "").lower()
    if bias in {"bullish", "bull"}:
        return "BULLISH"
    if bias in {"bearish", "bear"}:
        return "BEARISH"
    if bias in {"range", "ranging", "sideways"}:
        return "RANGE"
    # Fallback: MTF / tech
    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    opp = (mtf.get("opportunity") or "").upper()
    if opp in {"LONG", "SHORT"}:
        return "BULLISH" if opp == "LONG" else "BEARISH"
    tech = ((report.get("technical") or {}).get("tech_score") or {}).get("bias") or ""
    if tech in {"bull", "bullish"}:
        return "BULLISH"
    if tech in {"bear", "bearish"}:
        return "BEARISH"
    return "UNKNOWN"


def _ema_touch(
    report: dict[str, Any], *, side: str
) -> dict[str, Any]:
    """True when price is reacting at EMA support (LONG) or resistance (SHORT)."""
    last = _f(report.get("last_close"))
    tech = report.get("technical") or (report.get("layers") or {}).get("technical") or {}
    ind = tech.get("indicators") or tech
    mom = (
        report.get("momentum")
        or ((report.get("layers") or {}).get("technical") or {}).get("momentum")
        or {}
    )
    atr = _f(ind.get("atr14")) or _f((report.get("volatility") or {}).get("atr"))
    if last is None:
        return {"ok": False, "ema": None, "dist": None}
    if atr is None or atr <= 0:
        atr = abs(last) * 0.008
    emas = []
    for key in ("ema9", "ema20", "ema21", "ema50", "ema200"):
        v = _f(ind.get(key))
        if v is None:
            v = _f(mom.get(key))
        if v is not None:
            emas.append((key, v))
    if not emas:
        return {"ok": False, "ema": None, "dist": None}
    # Prefer nearest EMA within ~0.6 ATR
    nearest = min(emas, key=lambda kv: abs(last - kv[1]))
    name, ema_px = nearest
    dist = last - ema_px
    band = atr * 0.6
    if side == "LONG":
        # Pullback into / slightly through EMA support
        ok = (-band * 0.35) <= dist <= band
    else:
        # Rally into / slightly through EMA resistance
        ok = (-band) <= dist <= (band * 0.35)
    return {
        "ok": bool(ok),
        "ema": name,
        "ema_price": ema_px,
        "dist": round(dist, 8),
        "band": round(band, 8),
    }


def _pressure_fade(report: dict[str, Any], decision: str) -> dict[str, Any]:
    """Opposing pressure must be fading before trend-side entry."""
    beh = (
        report.get("candle_behavior")
        or ((report.get("layers") or {}).get("candle_behavior") or {})
    )
    psy = beh.get("psychology") or {}
    anat = beh.get("anatomy") or report.get("anatomy") or {}
    oflow = report.get("order_flow") or (report.get("layers") or {}).get("order_flow") or {}
    vol = report.get("volume") or beh.get("volume") or {}
    fi = report.get("futures_intel") or report.get("futures_intelligence") or {}
    if not isinstance(fi, dict):
        fi = {}
    # Analysis payload sometimes nests under futures_data
    fi = fi.get("futures_data") or fi
    cvd = fi.get("cvd") or {}
    taker = fi.get("taker") or fi.get("taker_buy_sell") or {}
    stf = (
        report.get("spot_trade_freq")
        or ((report.get("layers") or {}).get("spot_trade_freq") or {})
    )
    liq = report.get("liquidity") or (report.get("layers") or {}).get("liquidity") or {}
    sweeps = liq.get("sweeps") or []
    evidence: list[str] = []

    if decision == "LONG":
        # Selling pressure fading
        if psy.get("rejection_down") or anat.get("rejection_down"):
            evidence.append("rejection_down")
        if psy.get("absorption") or "absorb" in str(psy.get("mood") or "").lower():
            evidence.append("absorption")
        if oflow.get("buy_pressure") is True:
            evidence.append("buy_pressure")
        if oflow.get("buy_pressure") is False and oflow.get("cvd_slope") in {
            "up",
            "rising",
            "buy",
        }:
            evidence.append("cvd_slope_up")
        slope = oflow.get("cvd_slope")
        if slope in {"up", "rising", "buy"}:
            evidence.append("cvd_slope_up")
        if cvd.get("bias") in {"buy", "buyers", "bullish"}:
            evidence.append("cvd_buy")
        if taker.get("aggressor") == "buyers":
            evidence.append("taker_buyers")
        if any(s.get("side") == "bullish_sweep" for s in sweeps):
            evidence.append("bullish_sweep")
        if stf.get("surge") and str(stf.get("aggressor") or "") in {
            "buyers",
            "mixed",
            "",
        }:
            evidence.append("spot_buy_surge")
        # Volume drying on the pullback (no sell climax) still counts soft
        rel = _f(vol.get("rel_volume"))
        if rel is not None and rel < 0.85 and (psy.get("rejection_down") or anat.get("rejection_down")):
            evidence.append("pullback_volume_dry")
        ok = len(evidence) >= 1
        return {
            "ok": ok,
            "side": "sell_fade",
            "evidence": evidence[:6],
            "reason": None if ok else "selling_pressure_still_active",
        }

    # SHORT — buying pressure fading
    if psy.get("rejection_up") or anat.get("rejection_up"):
        evidence.append("rejection_up")
    if psy.get("distribution") or "distribut" in str(psy.get("mood") or "").lower():
        evidence.append("distribution")
    if oflow.get("buy_pressure") is False:
        evidence.append("sell_pressure")
    slope = oflow.get("cvd_slope")
    if slope in {"down", "falling", "sell"}:
        evidence.append("cvd_slope_down")
    if cvd.get("bias") in {"sell", "sellers", "bearish"}:
        evidence.append("cvd_sell")
    if taker.get("aggressor") == "sellers":
        evidence.append("taker_sellers")
    if any(s.get("side") == "bearish_sweep" for s in sweeps):
        evidence.append("bearish_sweep")
    if stf.get("surge") and str(stf.get("aggressor") or "") in {
        "sellers",
        "mixed",
        "",
    }:
        evidence.append("spot_sell_surge")
    rel = _f(vol.get("rel_volume"))
    if rel is not None and rel < 0.85 and (psy.get("rejection_up") or anat.get("rejection_up")):
        evidence.append("rally_volume_dry")
    ok = len(evidence) >= 1
    return {
        "ok": ok,
        "side": "buy_fade",
        "evidence": evidence[:6],
        "reason": None if ok else "buying_pressure_still_active",
    }


def _bullish_candle_confirm(
    *,
    pname: str,
    event: str,
    reject_buy: bool,
    bull_sweep: bool,
    pullback: bool,
    recent_hl: bool,
    zone: str,
    pc: dict[str, Any],
) -> dict[str, Any]:
    bull_patterns = {
        "Bullish Engulfing",
        "Hammer",
        "Pin Bar",
        "Morning Star",
    }
    if reject_buy:
        return {"ok": True, "confirm": "rejection_down"}
    if pname in bull_patterns:
        return {"ok": True, "confirm": pname}
    if bull_sweep and (pullback or recent_hl or zone == "demand"):
        return {"ok": True, "confirm": "bullish_sweep"}
    # Zone gate already required pullback location — CHOCH/BOS here is the candle
    if event in {"CHOCH_UP", "BOS_UP"} and zone != "supply":
        if pullback or recent_hl or zone in {"demand", "compressed"}:
            return {"ok": True, "confirm": event}
    if zone == "demand" and pc.get("usable") and str(pc.get("bias") or "").lower() in {
        "bull",
        "bullish",
    }:
        return {"ok": True, "confirm": pname or "demand_usable"}
    return {"ok": False, "confirm": pname or event or None}


def _bearish_candle_confirm(
    *,
    pname: str,
    event: str,
    reject_sell: bool,
    bear_sweep: bool,
    pullback: bool,
    recent_lh: bool,
    zone: str,
    pc: dict[str, Any],
) -> dict[str, Any]:
    bear_patterns = {
        "Bearish Engulfing",
        "Shooting Star",
        "Pin Bar",
        "Evening Star",
    }
    if reject_sell:
        return {"ok": True, "confirm": "rejection_up"}
    if pname in bear_patterns:
        return {"ok": True, "confirm": pname}
    if bear_sweep and (pullback or recent_lh or zone == "supply"):
        return {"ok": True, "confirm": "bearish_sweep"}
    # Zone gate already required rally-to-resistance location
    if event in {"CHOCH_DOWN", "BOS_DOWN"} and zone != "demand":
        if pullback or recent_lh or zone in {"supply", "compressed"}:
            return {"ok": True, "confirm": event}
    if zone == "supply" and pc.get("usable") and str(pc.get("bias") or "").lower() in {
        "bear",
        "bearish",
    }:
        return {"ok": True, "confirm": pname or "supply_usable"}
    return {"ok": False, "confirm": pname or event or None}


def candle_entry_quality(
    report: dict[str, Any], decision: str
) -> dict[str, Any]:
    """Trend ≠ entry. Require pullback zone + opposing-pressure fade + candle.

    UPTREND LONG only after pullback to support/EMA/structure, selling-pressure
    fade, then bullish candle. DOWNTREND SHORT only after rally to
    resistance/EMA/supply, buying-pressure fade, then bearish candle.
    """
    if decision not in {"LONG", "SHORT"}:
        return {"ok": False, "reason": "no_side", "confirm": None, "rule": "trend_ne_entry"}

    beh = (
        report.get("candle_behavior")
        or ((report.get("layers") or {}).get("candle_behavior") or {})
    )
    pc = report.get("pattern_context") or beh.get("pattern_context") or {}
    loc = beh.get("location") or {}
    zone = str(loc.get("zone") or pc.get("zone") or "unknown").lower()
    anat = beh.get("anatomy") or report.get("anatomy") or {}
    psy = beh.get("psychology") or {}
    ms = (
        report.get("market_structure")
        or report.get("structure")
        or ((report.get("layers") or {}).get("price_action") or {}).get("structure")
        or {}
    )
    labels = [str(x).upper() for x in (ms.get("labels") or [])[-6:]]
    raw_event = str(ms.get("event") or ms.get("structure_event") or "").upper().replace(
        " ", "_"
    )
    if "CHOCH" in raw_event and "UP" in raw_event:
        event = "CHOCH_UP"
    elif "CHOCH" in raw_event and "DOWN" in raw_event:
        event = "CHOCH_DOWN"
    elif "BOS" in raw_event and "UP" in raw_event:
        event = "BOS_UP"
    elif "BOS" in raw_event and "DOWN" in raw_event:
        event = "BOS_DOWN"
    else:
        event = raw_event
    trend_state = str(ms.get("trend_state") or "").lower()
    primary = (pc.get("primary") or {}) if isinstance(pc, dict) else {}
    pname = str(primary.get("name") or "")
    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    gates_mtf = mtf.get("gates") or {}
    h1_setup = str(gates_mtf.get("setup_1h") or "")
    pullback = h1_setup == "pullback" or bool(
        (
            mtf.get("narrative")
            and any("Pullback" in str(x) for x in (mtf.get("narrative") or []))
        )
    )
    recent_hl = "HL" in labels[-3:]
    recent_lh = "LH" in labels[-3:]
    recent_hh = labels[-1:] == ["HH"] or (
        "HH" in labels[-2:] and trend_state.startswith("continuation")
    )
    recent_ll = labels[-1:] == ["LL"] or (
        "LL" in labels[-2:] and trend_state.startswith("continuation")
    )
    liq = report.get("liquidity") or (report.get("layers") or {}).get("liquidity") or {}
    sweeps = liq.get("sweeps") or []
    bull_sweep = any(s.get("side") == "bullish_sweep" for s in sweeps)
    bear_sweep = any(s.get("side") == "bearish_sweep" for s in sweeps)
    reject_buy = bool(psy.get("rejection_down") or anat.get("rejection_down"))
    reject_sell = bool(psy.get("rejection_up") or anat.get("rejection_up"))
    momentum_name = pname in {"Marubozu", "Three Soldiers", "Three Crows"}

    stf = (
        report.get("spot_trade_freq")
        or ((report.get("layers") or {}).get("spot_trade_freq") or {})
    )
    spot_surge = bool(stf.get("surge"))
    spot_aggr = str(stf.get("aggressor") or "")
    ema_touch = _ema_touch(report, side=decision)
    pressure = _pressure_fade(report, decision)
    market_trend = _market_trend(report)

    base = {
        "rule": "trend_ne_entry_pullback_pressure_candle",
        "market_trend": market_trend,
        "zone": zone,
        "labels": labels,
        "pattern": pname,
        "pullback_flag": pullback,
        "ema_touch": ema_touch,
        "pressure": pressure,
        "note": "Trend direction alone is never an entry signal",
    }

    if decision == "LONG":
        # Hard block: HH / supply chase (trend continuation ≠ entry)
        if zone == "supply" and (momentum_name or recent_hh):
            if spot_surge and spot_aggr in {"buyers", "mixed", ""}:
                return {
                    **base,
                    "ok": True,
                    "reason": "spot_freq_breakout_confirm",
                    "confirm": "spot_trade_freq_surge",
                    "gates": {
                        "pullback_zone": True,
                        "pressure_fade": True,
                        "candle_confirm": True,
                    },
                    "spot_tps": stf.get("current_tps"),
                    "spot_ratio": stf.get("ratio"),
                }
            return {
                **base,
                "ok": False,
                "reason": "long_chase_hh_supply",
                "confirm": pname or event or zone,
                "gates": {
                    "pullback_zone": False,
                    "pressure_fade": pressure.get("ok"),
                    "candle_confirm": False,
                },
            }
        if pc.get("zone_aligned") is False and momentum_name:
            return {
                **base,
                "ok": False,
                "reason": "long_marubozu_zone_against",
                "confirm": pname,
                "gates": {
                    "pullback_zone": False,
                    "pressure_fade": pressure.get("ok"),
                    "candle_confirm": False,
                },
            }

        # Gate 1 — pullback to support / EMA / structure (not mid-trend chase)
        near_demand = bool(loc.get("near_demand")) or zone == "demand"
        zone_ok = bool(
            near_demand
            or zone in {"demand", "compressed"}
            or (ema_touch.get("ok") and zone not in {"supply", "mid_range"})
        )
        # HARD (XPL lesson): mid-range is never a LONG pullback zone unless
        # location is explicitly near demand. Structure HL / 1H pullback alone
        # must not promote mid_range → pullback_zone PASS.
        if zone in {"mid_range", "mid-range", "middle", "range"}:
            zone_ok = bool(near_demand)
        # HL / 1H pullback flag alone is not enough while still at supply/HH
        if zone in {"supply"} or (recent_hh and not near_demand and not ema_touch.get("ok")):
            zone_ok = False
        if recent_hh and zone in {"supply", "unknown", "mid_range"} and not near_demand:
            zone_ok = False

        # Gate 3 — bullish candle (evaluated even if earlier gates fail for diagnostics)
        candle = _bullish_candle_confirm(
            pname=pname,
            event=event,
            reject_buy=reject_buy,
            bull_sweep=bull_sweep,
            pullback=pullback,
            recent_hl=recent_hl,
            zone=zone,
            pc=pc if isinstance(pc, dict) else {},
        )

        gates = {
            "pullback_zone": zone_ok,
            "pressure_fade": bool(pressure.get("ok")),
            "candle_confirm": bool(candle.get("ok")),
        }
        if not zone_ok:
            return {
                **base,
                "ok": False,
                "reason": "long_wait_pullback_to_support_ema_structure",
                "confirm": candle.get("confirm"),
                "gates": gates,
                "need": "pullback_support_or_ema_or_hl",
            }
        if not pressure.get("ok"):
            return {
                **base,
                "ok": False,
                "reason": "long_wait_selling_pressure_fade",
                "confirm": candle.get("confirm"),
                "gates": gates,
                "need": "rejection_absorption_cvd_or_sweep",
            }
        if not candle.get("ok"):
            return {
                **base,
                "ok": False,
                "reason": "long_no_entry_candle_confirm",
                "confirm": candle.get("confirm"),
                "gates": gates,
                "need": "bullish_rejection_reclaim_choch_or_sweep",
            }
        return {
            **base,
            "ok": True,
            "reason": "long_pullback_entry",
            "confirm": candle.get("confirm"),
            "gates": gates,
            "pressure_evidence": pressure.get("evidence"),
        }

    # SHORT
    if zone == "demand" and (momentum_name or recent_ll):
        if spot_surge and spot_aggr in {"sellers", "mixed", ""}:
            return {
                **base,
                "ok": True,
                "reason": "spot_freq_breakout_confirm",
                "confirm": "spot_trade_freq_surge",
                "gates": {
                    "pullback_zone": True,
                    "pressure_fade": True,
                    "candle_confirm": True,
                },
                "spot_tps": stf.get("current_tps"),
                "spot_ratio": stf.get("ratio"),
            }
        return {
            **base,
            "ok": False,
            "reason": "short_chase_ll_demand",
            "confirm": pname or event or zone,
            "gates": {
                "pullback_zone": False,
                "pressure_fade": pressure.get("ok"),
                "candle_confirm": False,
            },
        }
    if pc.get("zone_aligned") is False and momentum_name:
        return {
            **base,
            "ok": False,
            "reason": "short_marubozu_zone_against",
            "confirm": pname,
            "gates": {
                "pullback_zone": False,
                "pressure_fade": pressure.get("ok"),
                "candle_confirm": False,
            },
        }

    near_supply = bool(loc.get("near_supply")) or zone == "supply"
    zone_ok = bool(
        near_supply
        or zone in {"supply", "compressed"}
        or (ema_touch.get("ok") and zone not in {"demand", "mid_range"})
    )
    # HARD (XPL lesson): mid-range is never a SHORT rally/pullback zone unless
    # location is explicitly near supply. 1H Pullback / LH alone must not make
    # mid_range PASS as short_rally_entry.
    if zone in {"mid_range", "mid-range", "middle", "range"}:
        zone_ok = bool(near_supply)
    # LH / pullback flag alone is not enough while still dumping in demand
    if zone in {"demand"} or (recent_ll and not near_supply and not ema_touch.get("ok")):
        zone_ok = False
    if recent_ll and zone in {"demand", "unknown", "mid_range"} and not near_supply:
        zone_ok = False

    candle = _bearish_candle_confirm(
        pname=pname,
        event=event,
        reject_sell=reject_sell,
        bear_sweep=bear_sweep,
        pullback=pullback,
        recent_lh=recent_lh,
        zone=zone,
        pc=pc if isinstance(pc, dict) else {},
    )
    gates = {
        "pullback_zone": zone_ok,
        "pressure_fade": bool(pressure.get("ok")),
        "candle_confirm": bool(candle.get("ok")),
    }
    if not zone_ok:
        return {
            **base,
            "ok": False,
            "reason": "short_wait_rally_to_resistance_ema_supply",
            "confirm": candle.get("confirm"),
            "gates": gates,
            "need": "rally_resistance_or_ema_or_lh",
        }
    if not pressure.get("ok"):
        return {
            **base,
            "ok": False,
            "reason": "short_wait_buying_pressure_fade",
            "confirm": candle.get("confirm"),
            "gates": gates,
            "need": "rejection_distribution_cvd_or_sweep",
        }
    if not candle.get("ok"):
        return {
            **base,
            "ok": False,
            "reason": "short_no_entry_candle_confirm",
            "confirm": candle.get("confirm"),
            "gates": gates,
            "need": "bearish_rejection_reclaim_choch_or_sweep",
        }
    return {
        **base,
        "ok": True,
        "reason": "short_rally_entry",
        "confirm": candle.get("confirm"),
        "gates": gates,
        "pressure_evidence": pressure.get("evidence"),
    }


def _entry_confirmation(report: dict[str, Any], decision: str) -> bool:
    if decision not in {"LONG", "SHORT"}:
        return False
    if report.get("signal_cancelled") or (report.get("data_quality") or {}).get(
        "cancel_signal"
    ):
        return False
    confs = report.get("confirmations") or []
    conf_ok = sum(1 for c in confs if c.get("ok"))
    if conf_ok < 3:
        return False
    candle = candle_entry_quality(report, decision)
    report["_candle_entry"] = candle
    if not candle.get("ok"):
        return False
    # Real candle confirm supersedes liquidity touch-only soft flag.
    # (Old order vetoed good Pin/CHoCH entries whenever score was still <75.)
    ai = report.get("ai_score") or report.get("scoring") or {}
    setup_score = _f(ai.get("total") if isinstance(ai, dict) else None)
    if setup_score is None:
        setup_score = _f(report.get("score"), 0.0) or 0.0
    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    aligned = mtf.get("alignment") in {"aligned_trend", "partial_align"}
    liq = report.get("liquidity") or (report.get("layers") or {}).get("liquidity") or {}
    if (
        liq.get("touch_only_blocked")
        and not aligned
        and conf_ok < 5
        and setup_score < THRESHOLDS["qualified_setup_min"]
    ):
        return False
    return True


def _estimate_rr_and_invalidation(
    report: dict[str, Any],
    decision: str,
    *,
    plan: dict[str, Any] | None = None,
    risk: dict[str, Any] | None = None,
) -> tuple[float | None, float | None]:
    """Return (risk_reward, invalidation). Prefer Dynamic Net RR when available."""
    last = _f(report.get("last_close"))
    # Prefer Net RR from Dynamic RR Engine / risk evaluation
    if risk and risk.get("reward_risk_tp1_net") is not None:
        inv = _f((plan or {}).get("stop_loss")) if plan else None
        return _f(risk.get("reward_risk_tp1_net")), inv
    drr = (risk or {}).get("dynamic_rr") or report.get("dynamic_rr") or (
        (plan or {}).get("dynamic_rr") if plan else None
    )
    if isinstance(drr, dict) and drr.get("net_rr") is not None:
        inv = _f(drr.get("stop_loss")) or (
            _f((plan or {}).get("stop_loss")) if plan else None
        )
        return _f(drr.get("net_rr")), inv
    if risk and risk.get("reward_risk_tp1") is not None:
        rr = _f(risk.get("reward_risk_tp1"))
        inv = _f((plan or {}).get("stop_loss")) if plan else None
        return rr, inv

    if plan and plan.get("stop_loss") is not None and last:
        sl = _f(plan.get("stop_loss"))
        tps = plan.get("take_profits") or []
        from ai_futures_pro.engine.dynamic_rr import run_dynamic_rr_engine

        drr = run_dynamic_rr_engine(
            side=decision,
            entry=float(last),
            stop=float(sl or 0),
            take_profits=list(tps or []),
            report=report,
            adjust_tp_to_meet_net=False,
        )
        report["dynamic_rr"] = drr
        if drr.get("net_rr") is not None:
            return _f(drr.get("net_rr")), sl
        tp1 = _f((tps[0] or {}).get("price")) if tps else None
        if sl is not None and tp1 is not None and abs(last - sl) > 0:
            return abs(tp1 - last) / abs(last - sl), sl

    if decision not in {"LONG", "SHORT"} or not last:
        return None, None

    tech = report.get("technical") or (report.get("layers") or {}).get("technical") or {}
    atr = _f((tech.get("indicators") or {}).get("atr14"))
    if atr is None:
        atr = _f((report.get("volatility") or {}).get("atr"))
    if atr is None or atr <= 0:
        atr = last * 0.01

    from ai_futures_pro.engine.position_plan import build_scaled_plan
    from ai_futures_pro.engine.dynamic_rr import run_dynamic_rr_engine

    est = build_scaled_plan(decision, last, atr).to_dict()
    sl = _f(est.get("stop_loss"))
    drr = run_dynamic_rr_engine(
        side=decision,
        entry=float(last),
        stop=float(sl or 0),
        take_profits=list(est.get("take_profits") or []),
        report=report,
        atr=atr,
        adjust_tp_to_meet_net=False,
    )
    report["dynamic_rr"] = drr
    if drr.get("net_rr") is not None:
        return _f(drr.get("net_rr")), sl
    tp1 = _f((est.get("take_profits") or [{}])[0].get("price"))
    if sl is None or tp1 is None or abs(last - sl) <= 0:
        return None, sl
    return round(abs(tp1 - last) / abs(last - sl), 3), sl


def _build_reasons(report: dict[str, Any], decision: str, market_trend: str) -> list[str]:
    reasons: list[str] = []
    # Trend is bias only — never an entry by itself
    if market_trend == "BULLISH":
        reasons.append("Uptrend bias (not an entry by itself)")
    elif market_trend == "BEARISH":
        reasons.append("Downtrend bias (not an entry by itself)")
    elif market_trend == "RANGE":
        reasons.append("Range market structure")

    liq = report.get("liquidity") or (report.get("layers") or {}).get("liquidity") or {}
    sweeps = liq.get("sweeps") or []
    if any(s.get("side") == "bullish_sweep" for s in sweeps):
        reasons.append("Liquidity sweep")
    elif any(s.get("side") == "bearish_sweep" for s in sweeps):
        reasons.append("Liquidity sweep")
    elif liq.get("entry_eligible"):
        reasons.append("Liquidity setup eligible")

    vol = report.get("volume") or {}
    oflow = report.get("order_flow") or (report.get("layers") or {}).get("order_flow") or {}
    if decision == "LONG" and (
        oflow.get("buy_pressure") or (vol.get("rel_volume") or 0) >= 1.2
    ):
        reasons.append("Positive volume confirmation")
    elif decision == "SHORT" and (
        (oflow and not oflow.get("buy_pressure")) or (vol.get("rel_volume") or 0) >= 1.2
    ):
        reasons.append("Negative volume confirmation")

    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    if mtf.get("alignment") in {"aligned_trend", "partial_align"}:
        reasons.append("Higher timeframe alignment")
    elif mtf.get("alignment") == "counter_trend":
        reasons.append("Counter-trend MTF risk")

    pc = report.get("pattern_context") or {}
    if pc.get("usable"):
        reasons.append("Candle pattern context usable")

    stf = report.get("spot_trade_freq") or ((report.get("layers") or {}).get("spot_trade_freq") or {})
    if stf.get("surge"):
        reasons.append(
            f"Spot trade-freq surge x{stf.get('ratio')} "
            f"({stf.get('current_tps')}/s vs {stf.get('baseline_tps')}/s)"
        )

    special = report.get("special_signals") or {}
    primary = (special.get("primary") or {}).get("id")
    if primary:
        reasons.append(f"Futures context: {primary}")

    # Deduplicate while preserving order
    seen: set[str] = set()
    out: list[str] = []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            out.append(r)
    # Always surface engine reasons briefly if empty
    if not out:
        for r in report.get("reasons") or []:
            if isinstance(r, str) and r not in seen:
                out.append(r.replace("_", " "))
                if len(out) >= 4:
                    break
    return out[:8]


def evaluate_trade_blocks(
    report: dict[str, Any],
    decision: str,
    *,
    rr: float | None = None,
) -> dict[str, Any]:
    """Situations where new trades must stay closed (entry filters only).

    RSI OB/OS and price extension never flip the side — they only forbid the
    stretched direction. HTF conflict / no volume → WAIT.
    """
    decision_u = (decision or "WAIT").upper()
    blocks: list[dict[str, Any]] = []
    force_wait = False
    side_blocked: str | None = None  # LONG / SHORT direction forbidden

    tech = report.get("technical") or (report.get("layers") or {}).get("technical") or {}
    ind = tech.get("indicators") or tech
    mom = (
        report.get("momentum")
        or ((report.get("layers") or {}).get("technical") or {}).get("momentum")
        or {}
    )
    rsi_v = _f(ind.get("rsi14") or ind.get("rsi") or mom.get("rsi"))
    last = _f(report.get("last_close"))
    atr = _f(ind.get("atr14")) or _f((report.get("volatility") or {}).get("atr"))
    if atr is None or atr <= 0:
        atr = (abs(last) * 0.01) if last else None
    ema = None
    for key in ("ema21", "ema20", "ema50", "ema9"):
        ema = _f(ind.get(key)) or _f(mom.get(key))
        if ema is not None:
            break

    beh = (
        report.get("candle_behavior")
        or ((report.get("layers") or {}).get("candle_behavior") or {})
    )
    loc = beh.get("location") or {}
    pc = report.get("pattern_context") or beh.get("pattern_context") or {}
    zone = str(loc.get("zone") or pc.get("zone") or "unknown").lower()
    ms = (
        report.get("market_structure")
        or report.get("structure")
        or ((report.get("layers") or {}).get("price_action") or {}).get("structure")
        or {}
    )
    labels = [str(x).upper() for x in (ms.get("labels") or [])[-4:]]
    recent_hh = "HH" in labels[-2:]
    recent_ll = "LL" in labels[-2:]

    # 1) Price extended high → LONG forbidden (not a SHORT signal)
    price_high = False
    if last is not None and atr is not None and ema is not None:
        price_high = last >= ema + TRADE_BLOCK["price_extend_atr"] * atr
    if zone == "supply" and recent_hh:
        price_high = True
    if price_high:
        blocks.append(
            {
                "id": "price_extended_high",
                "action": "LONG_forbidden",
                "detail": {"last": last, "ema": ema, "atr": atr, "zone": zone},
            }
        )
        if decision_u == "LONG":
            side_blocked = "LONG"
            # HARD: already-pumped market is not a LONG signal
            force_wait = True

    # 2) Price extended low → SHORT forbidden (not a LONG signal)
    price_low = False
    if last is not None and atr is not None and ema is not None:
        price_low = last <= ema - TRADE_BLOCK["price_extend_atr"] * atr
    if zone == "demand" and recent_ll:
        price_low = True
    if price_low:
        blocks.append(
            {
                "id": "price_extended_low",
                "action": "SHORT_forbidden",
                "detail": {
                    "last": last,
                    "ema": ema,
                    "atr": atr,
                    "zone": zone,
                    "note": "market already down — no dump-chase SHORT signal",
                },
            }
        )
        if decision_u == "SHORT":
            side_blocked = "SHORT"
            # HARD: market already down / extended low is not a SHORT signal
            force_wait = True

    # 3/4) RSI extremes — filter only, never reverse
    if rsi_v is not None and rsi_v >= TRADE_BLOCK["rsi_overbought"]:
        blocks.append(
            {
                "id": "rsi_overbought",
                "action": "LONG_forbidden",
                "detail": {"rsi": rsi_v, "threshold": TRADE_BLOCK["rsi_overbought"]},
                "note": "RSI OB is not a SHORT signal",
            }
        )
        if decision_u == "LONG":
            side_blocked = "LONG"
    if rsi_v is not None and rsi_v <= TRADE_BLOCK["rsi_oversold"]:
        blocks.append(
            {
                "id": "rsi_oversold",
                "action": "SHORT_forbidden",
                "detail": {"rsi": rsi_v, "threshold": TRADE_BLOCK["rsi_oversold"]},
                "note": "RSI OS is not a LONG signal",
            }
        )
        if decision_u == "SHORT":
            side_blocked = "SHORT"

    # 5) Risk/Reward — gate on Net RR (fees/funding/slippage), not ATR×2 alone
    if decision_u in {"LONG", "SHORT"}:
        from ai_futures_pro.engine.dynamic_rr import MIN_NET_RR, run_dynamic_rr_engine

        drr = report.get("dynamic_rr")
        if not isinstance(drr, dict) or drr.get("engine") != "dynamic_rr_engine_v1":
            plan = report.get("plan") if isinstance(report.get("plan"), dict) else {}
            sl = _f(plan.get("stop_loss") or report.get("invalidation"))
            tps = plan.get("take_profits") if plan else None
            if last is not None and sl is not None:
                drr = run_dynamic_rr_engine(
                    side=decision_u,
                    entry=float(last),
                    stop=float(sl),
                    take_profits=list(tps or []),
                    report=report,
                    atr=atr,
                    adjust_tp_to_meet_net=False,
                )
                report["dynamic_rr"] = drr
        net_rr = None
        gross_rr = None
        if isinstance(drr, dict):
            net_rr = _f(drr.get("net_rr"))
            gross_rr = _f(drr.get("gross_rr"))
        check_rr = net_rr if net_rr is not None else rr
        min_net = MIN_NET_RR
        if check_rr is None or float(check_rr) < min_net:
            blocks.append(
                {
                    "id": "net_rr_below_min",
                    "action": "no_trade",
                    "detail": {
                        "rr": rr,
                        "net_rr": net_rr,
                        "gross_rr": gross_rr,
                        "min_net_rr": min_net,
                        "min_rr": TRADE_BLOCK["min_rr"],
                        "dynamic_rr_primary": (drr or {}).get("primary")
                        if isinstance(drr, dict)
                        else None,
                    },
                }
            )
            force_wait = True
        elif gross_rr is not None and float(gross_rr) < TRADE_BLOCK["min_rr"]:
            blocks.append(
                {
                    "id": "rr_below_1_to_2",
                    "action": "no_trade",
                    "detail": {
                        "gross_rr": gross_rr,
                        "net_rr": net_rr,
                        "min_rr": TRADE_BLOCK["min_rr"],
                    },
                }
            )
            force_wait = True

    # 6) Higher timeframe conflict → WAIT
    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    align = str(mtf.get("alignment") or "")
    if align in {"counter_trend", "ltf_against_htf", "conflict"} or bool(
        mtf.get("counter_trend")
    ):
        blocks.append(
            {
                "id": "htf_conflict",
                "action": "WAIT",
                "detail": {
                    "alignment": align,
                    "opportunity": mtf.get("opportunity"),
                    "narrative": mtf.get("narrative"),
                },
            }
        )
        force_wait = True
    # Also 1D against the side
    frames = (report.get("multi_timeframe") or {}).get("frames") or {}
    d1 = str(
        ((frames.get("1d") or frames.get("1D") or {}).get("bias") or "")
    ).lower()
    if decision_u == "LONG" and d1 == "bearish":
        blocks.append(
            {
                "id": "htf_1d_against_long",
                "action": "WAIT",
                "detail": {"d1": d1},
            }
        )
        force_wait = True
    if decision_u == "SHORT" and d1 == "bullish":
        blocks.append(
            {
                "id": "htf_1d_against_short",
                "action": "WAIT",
                "detail": {"d1": d1},
            }
        )
        force_wait = True

    # HARD (XPL lesson): 5M execution bias opposing place side → WAIT
    m5_bias = str(
        ((frames.get("5m") or frames.get("5M") or {}).get("bias") or "")
        or ((mtf.get("gates") or {}).get("exec_5m") or "")
    ).lower()
    if decision_u == "SHORT" and m5_bias == "bullish":
        blocks.append(
            {
                "id": "ltf_5m_against_short",
                "action": "WAIT",
                "detail": {
                    "m5": m5_bias,
                    "note": "5M bullish blocks SHORT place",
                },
            }
        )
        force_wait = True
    if decision_u == "LONG" and m5_bias == "bearish":
        blocks.append(
            {
                "id": "ltf_5m_against_long",
                "action": "WAIT",
                "detail": {
                    "m5": m5_bias,
                    "note": "5M bearish blocks LONG place",
                },
            }
        )
        force_wait = True

    # HARD (XPL lesson): mid-range is not an entry zone unless near S/R
    if decision_u in {"LONG", "SHORT"} and zone in {
        "mid_range",
        "mid-range",
        "middle",
        "range",
    }:
        near_ok = (
            bool(loc.get("near_demand"))
            if decision_u == "LONG"
            else bool(loc.get("near_supply"))
        )
        if not near_ok:
            blocks.append(
                {
                    "id": "mid_range_not_entry_zone",
                    "action": "WAIT",
                    "detail": {
                        "zone": zone,
                        "decision": decision_u,
                        "note": "mid_range alone never qualifies as pullback/rally zone",
                    },
                }
            )
            force_wait = True

    # 7) Volume confirmation missing → WAIT
    vol = report.get("volume") or beh.get("volume") or {}
    oflow = report.get("order_flow") or (report.get("layers") or {}).get("order_flow") or {}
    stf = (
        report.get("spot_trade_freq")
        or ((report.get("layers") or {}).get("spot_trade_freq") or {})
    )
    rel = _f(vol.get("rel_volume"))
    vol_ok = False
    if decision_u == "LONG":
        vol_ok = bool(
            oflow.get("buy_pressure") is True
            or (rel is not None and rel >= TRADE_BLOCK["min_rel_volume"])
            or vol.get("spike")
            or (stf.get("surge") and str(stf.get("aggressor") or "") in {"buyers", "mixed", ""})
        )
    elif decision_u == "SHORT":
        vol_ok = bool(
            oflow.get("buy_pressure") is False
            or (rel is not None and rel >= TRADE_BLOCK["min_rel_volume"])
            or vol.get("spike")
            or (stf.get("surge") and str(stf.get("aggressor") or "") in {"sellers", "mixed", ""})
        )
    else:
        vol_ok = True
    if decision_u in {"LONG", "SHORT"} and not vol_ok:
        blocks.append(
            {
                "id": "no_volume_confirmation",
                "action": "WAIT",
                "detail": {
                    "rel_volume": rel,
                    "buy_pressure": oflow.get("buy_pressure"),
                    "spot_surge": stf.get("surge"),
                },
            }
        )
        force_wait = True

    # 8) Data stale or spread wide → no trade
    dq = report.get("data_quality") or {}
    fi = report.get("futures_intel") or report.get("futures_intelligence") or {}
    if isinstance(fi, dict):
        dq = dq or fi.get("data_quality") or {}
        book = fi.get("order_book") or fi.get("book") or {}
    else:
        book = {}
    liq = report.get("liquidity") or (report.get("layers") or {}).get("liquidity") or {}
    book = book or liq.get("book") or {}
    spread_bps = _f(
        book.get("spread_bps")
        or liq.get("spread_bps")
        or report.get("spread_bps")
    )
    age = _f(report.get("data_age_sec") or dq.get("age_sec") or report.get("cache_age_sec"))
    stale = bool(
        dq.get("cancel_signal")
        or dq.get("stale")
        or report.get("signal_cancelled")
        or (age is not None and age > TRADE_BLOCK["stale_age_sec"])
    )
    spread_wide = (
        spread_bps is not None and spread_bps > TRADE_BLOCK["max_spread_bps"]
    )
    if stale or spread_wide:
        blocks.append(
            {
                "id": "stale_or_wide_spread",
                "action": "no_trade",
                "detail": {
                    "stale": stale,
                    "spread_bps": spread_bps,
                    "max_spread_bps": TRADE_BLOCK["max_spread_bps"],
                    "age_sec": age,
                },
            }
        )
        force_wait = True

    ok = not force_wait and side_blocked is None
    primary = blocks[0]["id"] if blocks else None
    return {
        "ok": ok,
        "force_wait": force_wait,
        "side_blocked": side_blocked,
        "blocks": blocks,
        "primary": primary,
        "rsi": rsi_v,
        "rr": rr,
        "rule": "entry_filters_never_reverse_side",
        "note": "RSI OB/OS and price extension only forbid that side — never invert",
        "thresholds": dict(TRADE_BLOCK),
    }


def build_trade_decision(
    report: dict[str, Any] | None = None,
    *,
    plan: dict[str, Any] | None = None,
    risk: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build Step 5.3 trade decision output (schema example shape)."""
    report = dict(report or {})
    decision = (report.get("decision") or "WAIT").upper()
    if decision not in {"LONG", "SHORT", "WAIT"}:
        decision = "WAIT"

    ai = report.get("ai_score") or report.get("scoring") or {}
    setup_score = _f(ai.get("total") if isinstance(ai, dict) else None)
    if setup_score is None:
        setup_score = _f(report.get("score"), 0.0) or 0.0

    band = classify_setup_score(setup_score)
    market_trend = _market_trend(report)
    candle = candle_entry_quality(report, decision) if decision in {"LONG", "SHORT"} else {
        "ok": False,
        "reason": "no_side",
        "confirm": None,
    }
    entry_ok = _entry_confirmation(report, decision) if decision in {"LONG", "SHORT"} else False
    # Prefer the quality dict produced inside _entry_confirmation when present
    candle = report.get("_candle_entry") or candle
    rr, invalidation = _estimate_rr_and_invalidation(
        report, decision, plan=plan, risk=risk
    )
    trade_blocks = evaluate_trade_blocks(report, decision, rr=rr)
    block_ids = {
        str(b.get("id") or "")
        for b in (trade_blocks.get("blocks") or [])
        if isinstance(b, dict)
    }
    # Dump/pump already done → never keep a directional signal label.
    chase_extend_blocks = block_ids & {
        "price_extended_low",
        "price_extended_high",
        "mid_range_not_entry_zone",
    }
    # HTF conflict / no volume / stale / RR / already-extended → WAIT
    # (do not invent reverse side; do not keep dump-chase SHORT/LONG label)
    if trade_blocks.get("force_wait") and decision in {"LONG", "SHORT"}:
        decision = "WAIT"
        entry_ok = False
    elif trade_blocks.get("side_blocked") == decision:
        decision = "WAIT"
        entry_ok = False

    # Advanced Entry components still computed (diagnostics) — Adaptive Engine
    # is the authority so sweep is NOT mandatory for every family.
    from ai_futures_pro.decision.advanced_entry import run_advanced_entry
    from ai_futures_pro.decision.adaptive_entry import run_adaptive_entry
    from ai_futures_pro.decision.late_entry import run_late_entry_protection

    # Stash candle gates for pullback detector
    report["_candle_entry"] = candle
    if plan is not None and decision in {"LONG", "SHORT"}:
        # Prefer plan invalidation for quality when present
        pass
    # Diagnostics may still inspect original side; place/signal use cleared decision.
    side_for_adv = (
        decision
        if decision in {"LONG", "SHORT"}
        else str(report.get("decision") or "WAIT").upper()
    )
    if chase_extend_blocks:
        # Already extended in trend direction — diagnostics stay WAIT too.
        side_for_adv = "WAIT"
    advanced = run_advanced_entry(
        report,
        decision=side_for_adv,
        plan=plan,
        risk=risk,
    )
    live_mode = bool(report.get("_live_mode"))
    paper_mode = bool(report.get("_paper_mode", True)) or not live_mode
    controlled_live_pilot = bool(report.get("_controlled_live_pilot"))
    adaptive = run_adaptive_entry(
        report,
        decision=side_for_adv,
        plan=plan,
        risk=risk,
        strategy_validation=report.get("strategy_validation"),
        live_mode=live_mode,
        paper_mode=paper_mode,
        controlled_live_pilot=controlled_live_pilot,
    )
    report["adaptive_entry"] = adaptive
    report["strategy_family"] = adaptive.get("family")
    report["sl_tp_profile"] = adaptive.get("sl_tp_profile")

    late_tracker = report.get("_missed_entry_tracker")
    late_entry = run_late_entry_protection(
        report,
        decision=side_for_adv,
        candle=candle,
        tracker=late_tracker if hasattr(late_tracker, "mark_missed") else None,
        symbol=str(report.get("symbol") or ""),
    )
    report["late_entry"] = late_entry

    # Keep directional signal ONLY for true pullback setups that are merely
    # waiting on plan/auth. Never keep SHORT/LONG when the market already
    # dumped/pumped (extended) or late-entry says the move already happened.
    signal_side = side_for_adv if side_for_adv in {"LONG", "SHORT"} else "WAIT"
    adapt_failed = bool(adaptive.get("failed_step")) and not (
        adaptive.get("failed_step") == "adaptive_wait_plan"
    )
    auth_only_block = str(adaptive.get("failed_step") or "") in {
        "sweep_less_strategy_needs_backtest_and_paper_before_live",
    } or bool(adaptive.get("controlled_live_pilot_authorized"))
    family_gates_ok = not adaptive.get("failed_gates") and adaptive.get("family") in {
        "trend_pullback",
        "liquidity_reversal",
        "range_trading",
    }
    dump_chase_blocked = bool(chase_extend_blocks) or (
        bool(late_entry.get("late")) and not bool(late_entry.get("eligible"))
    )
    if dump_chase_blocked:
        # Market already down/up — no down/up signal label.
        decision = "WAIT"
        signal_side = "WAIT"
        entry_ok = False
    elif signal_side in {"LONG", "SHORT"} and (
        adaptive.get("ok")
        or adaptive.get("failed_step") == "adaptive_wait_plan"
        or (auth_only_block and family_gates_ok)
        or adaptive.get("controlled_live_pilot_authorized")
    ):
        decision = signal_side
        if adaptive.get("ok") or adaptive.get("controlled_live_pilot_authorized"):
            entry_ok = True if candle.get("ok") else entry_ok
        elif auth_only_block and family_gates_ok:
            # Signal stays visible; place still gated by should_trade/adaptive.ok
            entry_ok = bool(candle.get("ok")) and bool(
                adaptive.get("controlled_live_pilot_authorized")
            )
    elif signal_side in {"LONG", "SHORT"} and adapt_failed:
        # Hard family/confirm failure — no signal side on the place path
        decision = "WAIT"
        entry_ok = False

    # Late Entry Protection — never chase; pullback+confirm can re-open
    if signal_side in {"LONG", "SHORT"} and late_entry.get("late"):
        # Keep side visible when pullback+confirm already re-opened eligibility
        if late_entry.get("eligible") and (
            (late_entry.get("pullback_confirmation") or {}).get("ok")
            or bool(candle.get("ok"))
        ):
            decision = signal_side
        else:
            decision = "WAIT"
            signal_side = "WAIT"
            entry_ok = False

    reasons = _build_reasons(
        report,
        decision if decision != "WAIT" else (signal_side if signal_side != "WAIT" else "WAIT"),
        market_trend,
    )
    if trade_blocks.get("blocks"):
        b0 = trade_blocks["blocks"][0]
        reasons = (
            [f"Trade closed: {b0.get('id')} → {b0.get('action')}"] + reasons
        )[:8]
    if adaptive.get("family_label"):
        reasons = (
            [f"Adaptive family: {adaptive.get('family_label')} ({adaptive.get('entry_condition')})"]
            + reasons
        )[:8]
    if late_entry.get("late"):
        reasons = (
            [f"Late entry block: {late_entry.get('primary') or late_entry.get('status')}"]
            + reasons
        )[:8]
    elif late_entry.get("eligible") and late_entry.get("pullback_confirmation", {}).get("ok"):
        reasons = (["Late entry: pullback+confirm eligible"] + reasons)[:8]
    if adaptive.get("failed_step"):
        reasons = ([f"Adaptive entry: {adaptive.get('failed_step')}"] + reasons)[:8]
    elif advanced.get("failed_step") and advanced.get("failed_step") != "advanced_entry_fail_liquidity_sweep":
        # Keep non-sweep advanced diagnostics; sweep-only fails are expected for Trend/Range
        reasons = ([f"Advanced entry: {advanced.get('failed_step')}"] + reasons)[:8]
    if decision != "WAIT" and not entry_ok and candle.get("ok") is False and candle.get("reason"):
        reasons = ([f"Entry blocked: {candle.get('reason')}"] + reasons)[:8]
    elif entry_ok and candle.get("confirm"):
        reasons = ([f"Entry candle: {candle.get('confirm')}"] + reasons)[:8]

    # Adaptive ready = family gates OK (plan may be deferred) OR controlled
    # live pilot already authorized trend_pullback pullback+confirm.
    adaptive_ready = bool(adaptive.get("ok")) or (
        adaptive.get("failed_step") == "adaptive_wait_plan"
        and not adaptive.get("failed_gates")
    ) or bool(adaptive.get("controlled_live_pilot_authorized"))
    tradeable_band = bool(band.get("tradeable"))
    should_trade = (
        tradeable_band
        and decision in {"LONG", "SHORT"}
        and entry_ok
        and bool(trade_blocks.get("ok"))
        and adaptive_ready
        and bool(late_entry.get("ok", True))
        and not report.get("signal_cancelled")
    )
    # Persist intended side only for real pullback setups (not dump-chase).
    # Gate Intelligence / EDE need the side when pullback+confirm is alive;
    # already-extended / late dump must stay WAIT so Market does not flash
    # another down signal while price is already down.
    result_signal_side = decision if decision in {"LONG", "SHORT"} else "WAIT"
    if (
        result_signal_side == "WAIT"
        and signal_side in {"LONG", "SHORT"}
        and not dump_chase_blocked
        and (
            adaptive.get("ok")
            or adaptive.get("controlled_live_pilot_authorized")
            or (auth_only_block and family_gates_ok)
            or adaptive.get("failed_step") == "adaptive_wait_plan"
        )
    ):
        result_signal_side = signal_side
    if result_signal_side in {"LONG", "SHORT"}:
        report["decision"] = result_signal_side
        report["signal_side"] = result_signal_side
    else:
        report["decision"] = "WAIT"
        report["signal_side"] = "WAIT"

    # Schema fields (example contract)
    output = {
        "symbol": report.get("symbol"),
        "decision": decision,
        "setup_score": round(float(setup_score), 3),
        "market_trend": market_trend,
        "entry_confirmation": entry_ok,
        "risk_reward": rr,
        "invalidation": invalidation,
        "reasons": reasons,
    }

    result = {
        **output,
        "classification": band["id"] if decision != "WAIT" or setup_score >= THRESHOLDS["watch_wait_min"] else band["id"],
        "classification_label": band["label"],
        "should_trade": should_trade,
        "signal_side": result_signal_side,
        "candle_entry": candle,
        "trade_blocks": trade_blocks,
        "advanced_entry": advanced,
        "adaptive_entry": adaptive,
        "late_entry": late_entry,
        "dynamic_rr": report.get("dynamic_rr")
        or (risk or {}).get("dynamic_rr")
        or (plan or {}).get("dynamic_rr"),
        "market_regime": adaptive.get("market_regime")
        or report.get("market_regime"),
        "regime": adaptive.get("regime")
        or (adaptive.get("market_regime") or {}).get("regime"),
        "regime_action": adaptive.get("regime_action"),
        "strategy_family": adaptive.get("family"),
        "sl_tp_profile": adaptive.get("sl_tp_profile"),
        "risk_size_mult": adaptive.get("risk_size_mult"),
        "thresholds": {
            **THRESHOLDS,
            **{"min_rr": TRADE_BLOCK["min_rr"]},
            "min_net_rr": 1.5,
        },
        "threshold_type": "initial_pending_backtest",
        "step": "5.3",
        "engine": "ai_trade_decision_v1",
        "rule": "adaptive_entry_engine_family_gates",
        "note": band.get("note"),
        "schema_example_only": False,
        "output": output,  # clean contract payload
    }
    # Upgrade 6 — Gate Intelligence board (PASS/FAIL + data + rule version)
    from ai_futures_pro.decision.gate_intelligence import build_gate_intelligence

    result["gate_intelligence"] = build_gate_intelligence(result, report=report)
    report["gate_intelligence"] = result["gate_intelligence"]
    return result
