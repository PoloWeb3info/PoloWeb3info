"""Step 7.2 — AI Analysis Page payload.

Advanced per-coin analysis view for Admin. Surfaces candle inspector,
market structure, futures intelligence, and AI explanation. Model
Probability on this page is illustrative / not a live prediction.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


ANALYSIS_PAGE_SECTIONS = (
    "header",
    "live_chart",
    "signal_ready",
    "multi_timeframe",
    "analysis_findings",
    "candle_inspector",
    "market_structure_viewer",
    "futures_intelligence",
    "ai_explanation",
    "deep_report",
    "execution_plan",
)

MTF_ORDER = ("1d", "4h", "1h", "15m", "5m")


def _f(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _pct(frac: float | None) -> float | None:
    if frac is None:
        return None
    return round(float(frac) * 100.0, 2)


def _base_quote(symbol: str | None) -> tuple[str, str]:
    sym = (symbol or "").upper()
    if sym.endswith("USDT"):
        return sym[:-4] or sym, "USDT"
    if sym.endswith("USD"):
        return sym[:-3] or sym, "USD"
    if "/" in sym:
        a, b = sym.split("/", 1)
        return a, b
    return sym or "—", "—"


def _fmt_ts(ms: Any) -> str | None:
    try:
        t = int(float(ms))
    except (TypeError, ValueError):
        return None
    if t > 10_000_000_000:  # ms
        t = t // 1000
    try:
        return datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (OverflowError, OSError, ValueError):
        return None


def _bias_label(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in {"bull", "bullish", "long", "up"}:
        return "Bullish"
    if s in {"bear", "bearish", "short", "down"}:
        return "Bearish"
    if s in {"range", "ranging", "sideways", "neutral"}:
        return "Range"
    if s in {"unknown", "missing", ""}:
        return "Unknown"
    if "confirm" in s or "pending" in s:
        return "Confirmation Pending"
    return str(raw)


def _direction_for_tf(reading: dict[str, Any]) -> str:
    status = str(reading.get("status") or "").lower()
    role = str(reading.get("role") or "").lower()
    bias = _bias_label(reading.get("bias") or reading.get("direction"))
    if status == "missing":
        return "Unknown"
    if role in {"execution", "entry_timing", "timing"} and bias in {"Bullish", "Bearish"}:
        # 5M often execution timing — pending until confirmations align
        if reading.get("confirmed") is False or reading.get("pending"):
            return "Confirmation Pending"
    if bias == "Unknown" and reading.get("label"):
        return str(reading.get("label"))
    return bias


def _build_findings(report: dict[str, Any]) -> list[str]:
    findings: list[str] = []
    seen: set[str] = set()

    def add(text: str) -> None:
        t = text.strip()
        if not t or t in seen:
            return
        seen.add(t)
        findings.append(t)

    ms = report.get("market_structure") or report.get("structure") or {}
    event = str(ms.get("event") or ms.get("last_event") or "").upper()
    flags = ms.get("flags") or {}
    if "BOS" in event or flags.get("bos") or flags.get("BOS"):
        bias = _bias_label(ms.get("bias"))
        pretty = (ms.get("event") or "BOS").replace("_", " ")
        add(
            f"{bias} {pretty} detected"
            if bias not in {"Unknown", "Range"}
            else f"{pretty} detected"
        )
    if "CHOCH" in event or flags.get("choch") or flags.get("CHoCH"):
        pretty = (ms.get("event") or "CHoCH").replace("_", " ")
        add(f"{pretty} detected")

    liq = report.get("liquidity") or {}
    sc = liq.get("structure_confirmation") or {}
    sweeps = liq.get("sweeps") or []
    if sc.get("confirmed") or any(s.get("confirmed") for s in sweeps if isinstance(s, dict)):
        add("Liquidity sweep confirmed")
    elif sweeps:
        add("Liquidity sweep detected (awaiting structure confirmation)")

    vol = report.get("volume") or {}
    rel = _f(vol.get("rel_volume"))
    if rel is not None and rel >= 1.2:
        add("Relative volume increased")
    elif vol.get("spike") or vol.get("elevated"):
        add("Relative volume increased")

    fi = report.get("futures_intel") or {}
    oi = fi.get("oi") or {}
    if oi.get("direction") in {"increasing", "up"}:
        add("OI movement supportive")
    elif oi.get("direction") in {"decreasing", "down"}:
        add("OI movement declining")

    funding = fi.get("funding") or {}
    fr = _f(funding.get("last_funding_rate"))
    if fr is not None and abs(fr) < 0.001:
        add("Funding risk acceptable")
    elif fr is not None and abs(fr) >= 0.0015:
        add("Funding crowding risk elevated")

    special = report.get("special_signals") or {}
    primary = (special.get("primary") or {}).get("id") or (special.get("primary") or {}).get("label")
    if primary:
        add(str(primary).replace("_", " "))

    td = report.get("trade_decision") or {}
    for r in (td.get("reasons") or report.get("reasons") or [])[:8]:
        if isinstance(r, str):
            add(r.replace("_", " "))

    return findings[:12]


def _candle_inspector(
    report: dict[str, Any],
    klines: list[list[Any]] | None,
) -> dict[str, Any]:
    anatomy = report.get("anatomy") or {}
    patterns = report.get("patterns") or []
    vol = report.get("volume") or {}
    last_k = klines[-1] if klines else None
    open_ms = None
    if last_k and len(last_k) >= 6:
        open_ms = last_k[0]
        # Prefer live OHLCV from last closed kline when anatomy sparse
        if anatomy.get("open") is None:
            anatomy = {
                **anatomy,
                "open": _f(last_k[1]),
                "high": _f(last_k[2]),
                "low": _f(last_k[3]),
                "close": _f(last_k[4]),
                "volume": _f(last_k[5]),
            }

    body_pct = _pct(_f(anatomy.get("body_frac")))
    upper_pct = _pct(_f(anatomy.get("upper_wick_frac")))
    lower_pct = _pct(_f(anatomy.get("lower_wick_frac")))

    rejection = "none"
    if anatomy.get("rejection_up"):
        rejection = "upper_wick_rejection"
    elif anatomy.get("rejection_down"):
        rejection = "lower_wick_rejection"
    strength = None
    if rejection != "none":
        strength = max(upper_pct or 0.0, lower_pct or 0.0)

    pattern_names: list[str] = []
    for p in patterns:
        if isinstance(p, dict):
            name = p.get("name") or p.get("pattern") or p.get("id")
            if name:
                pattern_names.append(str(name))
        elif isinstance(p, str):
            pattern_names.append(p)

    return {
        "ohlcv": {
            "open": anatomy.get("open"),
            "high": anatomy.get("high"),
            "low": anatomy.get("low"),
            "close": anatomy.get("close"),
            "volume": anatomy.get("volume"),
            "side": anatomy.get("side"),
        },
        "body_wick_pct": {
            "body_pct": body_pct,
            "upper_wick_pct": upper_pct,
            "lower_wick_pct": lower_pct,
            "range": anatomy.get("range"),
        },
        "volume_comparison": {
            "last": vol.get("last") or anatomy.get("volume"),
            "avg": vol.get("avg"),
            "rel_volume": vol.get("rel_volume"),
            "spike": bool(vol.get("spike")),
            "elevated": bool(vol.get("elevated")),
            "dry": bool(vol.get("dry")),
        },
        "pattern_detection": pattern_names[:8],
        "candle_formation_time": _fmt_ts(open_ms) or report.get("candle_open_time"),
        "candle_formation_ts": open_ms,
        "rejection_strength": {
            "type": rejection,
            "strength_pct": strength,
            "buyer_strength": anatomy.get("buyer_strength"),
            "seller_strength": anatomy.get("seller_strength"),
        },
    }


def _bos_choch_display(ms: dict[str, Any], mtf: dict[str, Any] | None = None) -> dict[str, Any]:
    """Human label for BOS/CHoCH — events are BOS_up/BOS_down/CHoCH_* not bare 'BOS'."""
    flags = ms.get("flags") or {}
    raw = ms.get("event") or ms.get("last_event") or ms.get("structure_event")
    source = "primary"
    if not raw:
        # Prefer HTF→LTF readings that already computed structure_event
        for reading in (mtf or {}).get("readings") or []:
            if not isinstance(reading, dict):
                continue
            cand = reading.get("structure_event") or reading.get("event")
            if cand:
                raw = cand
                source = f"mtf:{reading.get('timeframe') or reading.get('tf') or '?'}"
                break
    if not raw and flags.get("choch"):
        raw = "CHoCH"
        source = "flags"
    elif not raw and flags.get("bos"):
        raw = "BOS"
        source = "flags"
    if not raw:
        for lab in reversed(list(ms.get("labels") or [])[-8:]):
            s = str(lab).upper()
            if "CHOCH" in s or "BOS" in s:
                raw = str(lab)
                source = "labels"
                break

    label = None
    kind = None
    direction = None
    if raw:
        token = str(raw).strip()
        label = token.replace("_", " ")
        up = token.upper()
        if "CHOCH" in up:
            kind = "CHoCH"
        elif "BOS" in up:
            kind = "BOS"
        if up.endswith("_UP") or up.endswith(" UP") or up.endswith("UP"):
            direction = "up"
        elif up.endswith("_DOWN") or up.endswith(" DOWN") or up.endswith("DOWN"):
            direction = "down"

    return {
        "event": raw,
        "label": label,
        "kind": kind,
        "direction": direction,
        "bias": ms.get("bias"),
        "flags": flags,
        "source": source if raw else None,
        "continuation": ms.get("continuation"),
        "reversal": ms.get("reversal"),
        "range": ms.get("range") or ms.get("in_range"),
    }


def _market_structure_viewer(report: dict[str, Any]) -> dict[str, Any]:
    ms = report.get("market_structure") or report.get("structure") or {}
    # Detail payload sometimes nests PA structure under layers
    if not ms.get("event") and not ms.get("flags"):
        layers = report.get("layers") or {}
        pa = layers.get("price_action") or {}
        ms = pa.get("market_structure") or pa.get("structure") or ms
    liq = report.get("liquidity") or (report.get("layers") or {}).get("liquidity") or {}
    sm = report.get("smart_money") or (report.get("layers") or {}).get("smart_money") or {}
    mtf = report.get("multi_timeframe") or (report.get("layers") or {}).get("multi_timeframe") or {}
    levels = ms.get("levels") or {}
    pivots = ms.get("pivots") or ms.get("swings") or []
    swing_high = levels.get("last_hh") or levels.get("last_lh")
    swing_low = levels.get("last_ll") or levels.get("last_hl")
    for p in pivots[-12:]:
        if not isinstance(p, dict):
            continue
        kind = str(p.get("kind") or "").upper()
        if kind in {"HH", "LH", "SWING_HIGH"} or "high" in kind.lower():
            swing_high = p.get("price") if p.get("price") is not None else swing_high
        if kind in {"HL", "LL", "SWING_LOW"} or "low" in kind.lower():
            swing_low = p.get("price") if p.get("price") is not None else swing_low

    bos = _bos_choch_display(ms if isinstance(ms, dict) else {}, mtf if isinstance(mtf, dict) else {})
    return {
        "bos_choch": bos,
        "swing_high_low": {
            "swing_high": swing_high
            or (liq.get("buy_side_liquidity") or {}).get("price")
            or (liq.get("buy_side_liquidity") or {}).get("level"),
            "swing_low": swing_low
            or (liq.get("sell_side_liquidity") or {}).get("price")
            or (liq.get("sell_side_liquidity") or {}).get("level"),
            "pivots_tail": pivots[-8:] if isinstance(pivots, list) else [],
        },
        "order_blocks": (sm.get("order_blocks") or liq.get("order_blocks") or [])[-6:],
        "fvg": (sm.get("fair_value_gaps") or liq.get("fair_value_gaps") or [])[-6:],
        "liquidity_levels": {
            "buy_side": sm.get("buy_side_liquidity") or liq.get("buy_side_liquidity"),
            "sell_side": sm.get("sell_side_liquidity") or liq.get("sell_side_liquidity"),
            "supply_zone": sm.get("supply_zone") or liq.get("supply_zone"),
            "demand_zone": sm.get("demand_zone") or liq.get("demand_zone"),
            "premium_discount": sm.get("premium_discount") or liq.get("premium_discount"),
            "sweeps": liq.get("sweeps") or sm.get("sweeps") or [],
        },
    }


def _futures_intelligence(report: dict[str, Any]) -> dict[str, Any]:
    fi = report.get("futures_intel") or {}
    fields = report.get("futures_data") or fi.get("fields") or {}
    oi = fi.get("oi") or fields.get("open_interest") or {}
    funding = fi.get("funding") or fields.get("funding_rate") or {}
    ls = fi.get("long_short") or fields.get("long_short_ratio") or {}
    cvd = fi.get("cvd") or fields.get("cvd") or {}
    book = fi.get("order_book") or fields.get("order_book") or {}
    liq_data = (
        fi.get("liquidations")
        or fields.get("liquidations")
        or fields.get("liquidation_data")
        or {}
    )
    heat = report.get("liquidation_heatmap") or {}

    oi_points = oi.get("history") or oi.get("series") or oi.get("chart") or []
    fund_points = funding.get("history") or funding.get("series") or []

    imbalance = book.get("imbalance")
    if imbalance is None:
        imbalance = book.get("bid_ask_imbalance") or book.get("imbalance_ratio")

    return {
        "oi_chart": {
            "latest": oi.get("latest") or oi.get("open_interest") or oi.get("value"),
            "direction": oi.get("direction") or oi.get("change_direction"),
            "change_pct": oi.get("change_pct") or oi.get("oi_change_pct"),
            "points": oi_points[-48:] if isinstance(oi_points, list) else [],
        },
        "funding_history": {
            "last_funding_rate": funding.get("last_funding_rate") or funding.get("rate"),
            "mark_price": funding.get("mark_price"),
            "points": fund_points[-48:] if isinstance(fund_points, list) else [],
        },
        "liquidation_data": {
            "summary": liq_data,
            "heatmap": {
                "upside": heat.get("upside_liquidity_zone") or heat.get("upside"),
                "downside": heat.get("downside_liquidity_zone") or heat.get("downside"),
                "sweep_probability": heat.get("sweep_probability"),
            },
        },
        "long_short_ratio": {
            "ratio": ls.get("ratio") or ls.get("long_short_ratio"),
            "long_pct": ls.get("long_pct") or ls.get("longAccount"),
            "short_pct": ls.get("short_pct") or ls.get("shortAccount"),
        },
        "cvd": {
            "value": cvd.get("value") or cvd.get("cvd"),
            "bias": cvd.get("bias"),
            "slope": cvd.get("slope") or cvd.get("cvd_slope"),
        },
        "order_book_imbalance": {
            "imbalance": imbalance,
            "bid_qty": book.get("bid_qty") or book.get("bids"),
            "ask_qty": book.get("ask_qty") or book.get("asks"),
            "spread": book.get("spread"),
        },
    }


def _ai_explanation(report: dict[str, Any], detail: dict[str, Any]) -> dict[str, Any]:
    decision = str(report.get("decision") or "WAIT").upper()
    confs = report.get("confirmations") or []
    got = [c.get("name") or c.get("id") for c in confs if isinstance(c, dict) and c.get("ok")]
    missing = [
        c.get("name") or c.get("id") for c in confs if isinstance(c, dict) and not c.get("ok")
    ]
    reasons = list(report.get("reasons") or [])
    td = report.get("trade_decision") or detail.get("trade_decision") or {}
    td_reasons = td.get("reasons") or []

    why_long: list[str] = []
    why_short: list[str] = []
    why_wait: list[str] = []

    for r in reasons + list(td_reasons):
        if not isinstance(r, str):
            continue
        text = r.replace("_", " ")
        low = text.lower()
        if any(k in low for k in ("short", "bear", "sell", "downside", "lh", "ll")):
            why_short.append(text)
        elif any(k in low for k in ("long", "bull", "buy", "upside", "hh", "hl")):
            why_long.append(text)
        else:
            if decision == "LONG":
                why_long.append(text)
            elif decision == "SHORT":
                why_short.append(text)
            else:
                why_wait.append(text)

    if decision == "WAIT" and not why_wait:
        why_wait.append("Insufficient independent confirmations for entry")
        if report.get("signal_cancelled"):
            why_wait.append("Signal cancelled by data quality / risk gate")
        if missing:
            why_wait.append("Missing confirmations: " + ", ".join(str(m) for m in missing[:4]))

    if decision == "LONG" and not why_long:
        why_long.append("Aligned bullish structure with multi-confirm stack")
    if decision == "SHORT" and not why_short:
        why_short.append("Aligned bearish structure with multi-confirm stack")

    cancel_conditions: list[str] = [
        "Missing critical futures data (no estimate fill)",
        "Confirm score / setup falls below tradeable band",
        "Counter-trend elevated without reduced-size allowance",
        "Liquidity touch-only without structure confirmation",
        "WebSocket disconnect / position recovery blocks new trades",
    ]
    dq = report.get("data_quality") or {}
    if dq.get("missing_critical"):
        cancel_conditions.insert(0, f"Critical missing: {dq.get('missing_critical')}")
    if report.get("signal_cancelled"):
        cancel_conditions.insert(0, "Signal already cancelled on this candle")

    invalidation = (
        report.get("invalidation")
        or td.get("invalidation")
        or (detail.get("plan") or {}).get("stop_loss")
    )

    return {
        "decision": decision,
        "why_long": why_long[:6],
        "why_short": why_short[:6],
        "why_wait": why_wait[:6],
        "confirmations_got": [str(x) for x in got if x][:12],
        "confirmations_missing": [str(x) for x in missing if x][:12],
        "signal_cancel_conditions": cancel_conditions[:8],
        "invalidation_price": invalidation,
        "entry_confirmation": report.get("entry_confirmation")
        if report.get("entry_confirmation") is not None
        else td.get("entry_confirmation"),
        "should_trade": report.get("should_trade")
        if report.get("should_trade") is not None
        else td.get("should_trade"),
    }


def _model_probability(report: dict[str, Any]) -> dict[str, Any]:
    """Illustrative probability for UI — never presented as live prediction."""
    cal = _f(report.get("calibrated_probability"))
    raw = _f(report.get("raw_probability"))
    mp = report.get("model_prediction") or {}
    if cal is None:
        cal = _f(mp.get("calibrated_probability"))
    if raw is None:
        raw = _f(mp.get("raw_probability"))

    # Display %: prefer calibrated bucket rate; else map setup score as illustrative only
    setup = _f(report.get("setup_score"))
    if setup is None:
        ai = report.get("ai_score") or {}
        setup = _f(ai.get("total") if isinstance(ai, dict) else None, 0.0)

    if cal is not None:
        display = round(cal * 100.0, 1) if cal <= 1.0 else round(cal, 1)
        source = "calibrated_bucket_hit_rate"
    elif raw is not None:
        display = round(raw * 100.0, 1) if raw <= 1.0 else round(raw, 1)
        source = "raw_model_score_uncalibrated"
    else:
        display = round(float(setup or 0.0) * 0.85, 1)  # illustrative mapping only
        source = "illustrative_from_setup_score"

    return {
        "display_pct": display,
        "label": f"{display:.0f}%",
        "live_prediction": False,
        "illustrative": True,
        "source": source,
        "raw_probability": raw,
        "calibrated_probability": cal,
        "disclaimer": (
            "Model Probability উদাহরণটি Live Prediction নয় — "
            "illustrative UI metric only; score ≠ win probability"
        ),
    }


def _deep_report(report: dict[str, Any]) -> dict[str, Any]:
    """Compact Step 3.1–5.x fields for Analysis deep panels (no fat layer dumps)."""
    layers = report.get("layers") if isinstance(report.get("layers"), dict) else {}
    tech = report.get("technical") or layers.get("technical") or {}
    ind = tech.get("indicators") if isinstance(tech, dict) else {}
    ind = ind if isinstance(ind, dict) else {}
    # Keep only scalar indicator keys the UI renders
    ind_keys = (
        "ema9",
        "ema21",
        "ema50",
        "ema200",
        "rsi14",
        "macd_hist",
        "atr14",
        "vwap",
        "adx",
        "stoch_rsi_k",
        "rel_volume",
    )
    slim_ind = {k: ind.get(k) for k in ind_keys if ind.get(k) is not None}
    liq = report.get("liquidity") or layers.get("liquidity") or {}
    sm = report.get("smart_money") or layers.get("smart_money") or {}
    mtf = report.get("multi_timeframe") or layers.get("multi_timeframe") or {}
    fi = report.get("futures_intel") or layers.get("futures_intel") or {}
    ms = report.get("market_structure") or report.get("structure") or {}
    if not ms and isinstance(layers.get("price_action"), dict):
        ms = (layers["price_action"].get("market_structure") or {}) if layers else {}

    def _tail(rows: Any, n: int = 6) -> list[Any]:
        if not isinstance(rows, list):
            return []
        return rows[-n:]

    return {
        "symbol": report.get("symbol"),
        "decision": report.get("decision"),
        "timeframe": report.get("timeframe"),
        "step": report.get("step"),
        "setup_score": report.get("setup_score")
        or ((report.get("ai_score") or {}).get("total") if isinstance(report.get("ai_score"), dict) else None)
        or report.get("score"),
        "should_trade": report.get("should_trade"),
        "classification": report.get("classification"),
        "classification_label": report.get("classification_label"),
        "risk_class": report.get("risk_class"),
        "risk_size_mult": report.get("risk_size_mult"),
        "last_close": report.get("last_close"),
        "confirmations": list(report.get("confirmations") or [])[:12],
        "anatomy": report.get("anatomy") or {},
        "patterns": list(report.get("patterns") or [])[:8],
        "pattern_context": report.get("pattern_context") or {},
        "market_structure": ms if isinstance(ms, dict) else {},
        "structure": ms if isinstance(ms, dict) else {},
        "liquidity": {
            "buy_side_liquidity": (liq or {}).get("buy_side_liquidity"),
            "sell_side_liquidity": (liq or {}).get("sell_side_liquidity"),
            "equal_highs": _tail((liq or {}).get("equal_highs"), 4),
            "equal_lows": _tail((liq or {}).get("equal_lows"), 4),
            "sweeps": _tail((liq or {}).get("sweeps"), 4),
            "order_blocks": _tail((liq or {}).get("order_blocks"), 6),
            "fair_value_gaps": _tail((liq or {}).get("fair_value_gaps"), 6),
            "premium_discount": (liq or {}).get("premium_discount"),
            "entry_eligible": (liq or {}).get("entry_eligible"),
            "touch_only_blocked": (liq or {}).get("touch_only_blocked"),
            "structure_confirmation": (liq or {}).get("structure_confirmation"),
        }
        if isinstance(liq, dict)
        else {},
        "smart_money": {
            "buy_side_liquidity": (sm or {}).get("buy_side_liquidity"),
            "sell_side_liquidity": (sm or {}).get("sell_side_liquidity"),
            "premium_discount": (sm or {}).get("premium_discount"),
            "structure_confirmation": (sm or {}).get("structure_confirmation"),
            "order_blocks": _tail((sm or {}).get("order_blocks"), 4),
            "fair_value_gaps": _tail((sm or {}).get("fair_value_gaps"), 4),
        }
        if isinstance(sm, dict)
        else {},
        "technical": {
            "indicators": slim_ind,
            "tech_score": (tech or {}).get("tech_score") if isinstance(tech, dict) else None,
            "feature_selection": (tech or {}).get("feature_selection")
            if isinstance(tech, dict)
            else None,
        },
        "multi_timeframe": {
            "classification": (mtf or {}).get("classification") or {},
            "readings": _tail((mtf or {}).get("readings"), 8),
        }
        if isinstance(mtf, dict)
        else {},
        # Compact futures intel for UI — fields + quality/signals, not raw dumps
        "futures_intel": {
            "status": fi.get("status") if isinstance(fi, dict) else None,
            "collected": list(fi.get("collected") or [])[:12]
            if isinstance(fi, dict)
            else [],
            "oi": fi.get("oi") if isinstance(fi, dict) else None,
            "funding": fi.get("funding") if isinstance(fi, dict) else None,
            "long_short_ratio": fi.get("long_short_ratio")
            if isinstance(fi, dict)
            else None,
            "taker_buy_sell": fi.get("taker_buy_sell")
            if isinstance(fi, dict)
            else None,
            "cvd": fi.get("cvd") if isinstance(fi, dict) else None,
            "order_book": fi.get("order_book") if isinstance(fi, dict) else None,
            "basis": fi.get("basis") if isinstance(fi, dict) else None,
            "liquidations": fi.get("liquidations") if isinstance(fi, dict) else None,
            "fields": fi.get("fields") if isinstance(fi, dict) else {},
            "special_signals": fi.get("special_signals")
            if isinstance(fi, dict)
            else {},
            "data_quality": fi.get("data_quality") if isinstance(fi, dict) else {},
            "source": fi.get("source") if isinstance(fi, dict) else None,
            "engine": fi.get("engine") if isinstance(fi, dict) else None,
        }
        if isinstance(fi, dict)
        else {},
        "futures_data": report.get("futures_data")
        or layers.get("futures_data")
        or (fi.get("fields") if isinstance(fi, dict) else {})
        or {},
        "spot_trade_freq": report.get("spot_trade_freq")
        or layers.get("spot_trade_freq")
        or {},
        "special_signals": report.get("special_signals")
        or layers.get("special_signals")
        or (fi.get("special_signals") if isinstance(fi, dict) else {})
        or {},
        "liquidation_heatmap": report.get("liquidation_heatmap")
        or layers.get("liquidation_heatmap")
        or {},
        "data_quality": report.get("data_quality")
        or layers.get("data_quality")
        or (fi.get("data_quality") if isinstance(fi, dict) else {})
        or {},
        "ai_score": report.get("ai_score") or report.get("scoring"),
        "scoring": report.get("scoring") or report.get("ai_score"),
        "trade_decision": report.get("trade_decision"),
        "model_prediction": report.get("model_prediction"),
        "raw_probability": report.get("raw_probability"),
        "calibrated_probability": report.get("calibrated_probability"),
        "candle_source": report.get("candle_source"),
        "reasons": list(report.get("reasons") or [])[:10],
    }


def _execution_plan(detail: dict[str, Any]) -> dict[str, Any]:
    """Step 6.1–6.5 payload for Analysis deep panels (compact, always present)."""
    risk = detail.get("risk") if isinstance(detail.get("risk"), dict) else {}
    sizing = (
        detail.get("position_sizing")
        or risk.get("sizing")
        or risk.get("position_sizing")
        or {}
    )
    stop = detail.get("stop_mgmt") if isinstance(detail.get("stop_mgmt"), dict) else {}
    atr_v = stop.get("atr_validation") if isinstance(stop.get("atr_validation"), dict) else {}
    prot = stop.get("protective_order") if isinstance(stop.get("protective_order"), dict) else {}
    safe = (
        detail.get("execution_safety")
        if isinstance(detail.get("execution_safety"), dict)
        else {}
    )
    me = detail.get("multi_entry") if isinstance(detail.get("multi_entry"), dict) else {}
    next_e = detail.get("next_entry") if isinstance(detail.get("next_entry"), dict) else {}
    mtp = detail.get("multi_tp") if isinstance(detail.get("multi_tp"), dict) else {}
    return {
        "position_sizing": {
            "risk_per_trade_pct": sizing.get("risk_per_trade_pct"),
            "risk_usdt": sizing.get("risk_usdt") or sizing.get("risk_budget_usdt"),
            "stop_distance": sizing.get("stop_distance"),
            "qty": sizing.get("qty"),
            "notional": sizing.get("notional"),
            "margin_usdt": sizing.get("margin_usdt"),
            "leverage": sizing.get("leverage"),
            "leverage_increases_risk": bool(sizing.get("leverage_increases_risk")),
            "capital": sizing.get("capital"),
            "entry": sizing.get("entry"),
            "stop": sizing.get("stop"),
            "ok": sizing.get("ok"),
            "note": sizing.get("note"),
            "step": sizing.get("step") or "6.1",
        }
        if sizing
        else {},
        "multi_entry": {
            "total_risk_budget_usdt": me.get("total_risk_budget_usdt"),
            "committed_risk_usdt": me.get("committed_risk_usdt"),
            "remaining_risk_usdt": me.get("remaining_risk_usdt"),
            "fills_guaranteed": bool(me.get("fills_guaranteed")),
            "entries": list(me.get("entries") or [])[:3],
            "note": me.get("note"),
            "step": me.get("step") or "6.2",
        }
        if me
        else {},
        "next_entry": {
            "ok": next_e.get("ok"),
            "label": next_e.get("label") or (next_e.get("entry") or {}).get("label"),
            "risk_usdt": next_e.get("risk_usdt")
            or (next_e.get("entry") or {}).get("risk_usdt"),
            "qty": next_e.get("qty"),
            "price": next_e.get("price") or (next_e.get("entry") or {}).get("price"),
            "error": next_e.get("error"),
        }
        if next_e
        else {},
        "multi_tp": mtp if mtp else {},
        "stop_mgmt": {
            "effective_stop": stop.get("effective_stop"),
            "initial_structural_sl": stop.get("initial_structural_sl")
            or stop.get("structural_stop")
            or stop.get("initial_stop"),
            "atr_validation": {
                "validated_stop": atr_v.get("validated_stop") or atr_v.get("stop"),
                "atr": atr_v.get("atr"),
                "ok": atr_v.get("ok"),
            }
            if atr_v
            else {},
            "break_even_armed": bool(stop.get("break_even_armed") or stop.get("breakeven")),
            "trailing_active": bool(stop.get("trailing_active")),
            "trailing_stop": stop.get("trailing_stop"),
            "emergency_stop": stop.get("emergency_stop"),
            "protective_order": {
                "order_id": prot.get("order_id") or prot.get("algoId") or prot.get("id"),
                "quantity": prot.get("quantity") or prot.get("qty"),
                "status": prot.get("status"),
            }
            if prot
            else {},
            "order_sync_required": stop.get("order_sync_required", True),
            "status": stop.get("status"),
            "note": stop.get("note"),
            "step": stop.get("step") or "6.4",
        }
        if stop
        else {},
        "execution_safety": {
            "step": safe.get("step") or "6.5",
            "engine": safe.get("engine"),
            "confirmation_required": safe.get("confirmation_required", True),
            "assumed_success": bool(safe.get("assumed_success")),
            "confirmed": safe.get("confirmed"),
            "preflight_ok": safe.get("preflight_ok") or safe.get("ok"),
            "checks": safe.get("checks") or [],
            "note": safe.get("note"),
            "rule": safe.get("rule"),
        },
        "free_sources": {
            "rule": "binance_public_spot_vision_fapi_fallback",
            "note": "Candles/intel from free Binance public + data-api.binance.vision; no paid feeds",
        },
    }


def _chart_bars(klines: list[list[Any]] | None) -> list[dict[str, Any]]:
    """Normalize Binance-style klines for lightweight-charts."""
    out: list[dict[str, Any]] = []
    for row in klines or []:
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            continue
        try:
            t_raw = int(float(row[0]))
        except (TypeError, ValueError):
            continue
        # Binance open time is ms
        t_sec = t_raw // 1000 if t_raw > 10_000_000_000 else t_raw
        o = _f(row[1])
        h = _f(row[2])
        l = _f(row[3])
        c = _f(row[4])
        if None in (o, h, l, c):
            continue
        bar: dict[str, Any] = {
            "time": t_sec,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
        }
        if len(row) > 5:
            v = _f(row[5])
            if v is not None:
                bar["volume"] = v
        out.append(bar)
    return out


def _chart_overlays(
    report: dict[str, Any],
    detail: dict[str, Any],
) -> dict[str, Any]:
    """Price levels the live chart draws on top of candles."""
    plan = detail.get("plan") if isinstance(detail.get("plan"), dict) else {}
    td = report.get("trade_decision") if isinstance(report.get("trade_decision"), dict) else {}
    tech = report.get("technical") or {}
    ind = tech.get("indicators") if isinstance(tech.get("indicators"), dict) else tech
    mom = report.get("momentum") if isinstance(report.get("momentum"), dict) else {}
    beh = report.get("candle_behavior") if isinstance(report.get("candle_behavior"), dict) else {}
    loc = beh.get("location") if isinstance(beh.get("location"), dict) else {}
    pc = report.get("pattern_context") if isinstance(report.get("pattern_context"), dict) else {}
    ms = report.get("market_structure") or report.get("structure") or {}

    entry = _f(plan.get("entry") or report.get("last_close"))
    stop = _f(
        plan.get("stop_loss")
        or plan.get("stop")
        or report.get("invalidation")
        or td.get("invalidation")
    )
    tps: list[dict[str, Any]] = []
    raw_tps = plan.get("take_profits") or []
    if isinstance(raw_tps, list):
        for i, tp in enumerate(raw_tps[:4]):
            if isinstance(tp, dict):
                px = _f(tp.get("price") or tp.get("tp"))
            else:
                px = _f(tp)
            if px is not None:
                tps.append({"label": f"TP{i + 1}", "price": px})

    emas: list[dict[str, Any]] = []
    for key in ("ema9", "ema21", "ema20", "ema50"):
        px = _f((ind or {}).get(key)) or _f(mom.get(key))
        if px is not None:
            emas.append({"label": key.upper(), "price": px})

    decision = str(
        (report.get("trade_decision") or {}).get("decision")
        or report.get("decision")
        or "WAIT"
    ).upper()
    structure_event = str(ms.get("event") or ms.get("last_event") or "") or None
    findings = _build_findings(report)[:6]
    candle = td.get("candle_entry") or report.get("candle_entry") or {}
    gates = candle.get("gates") if isinstance(candle.get("gates"), dict) else {}

    return {
        "entry": entry,
        "stop": stop,
        "take_profits": tps,
        "emas": emas[:3],
        "zone": str(loc.get("zone") or pc.get("zone") or "unknown"),
        "near_supply": bool(loc.get("near_supply")),
        "near_demand": bool(loc.get("near_demand")),
        "structure_event": structure_event,
        "structure_bias": str(ms.get("bias") or "") or None,
        "last_close": _f(report.get("last_close")),
        "decision": decision if decision in {"LONG", "SHORT", "WAIT"} else "WAIT",
        "should_trade": bool(
            td.get("should_trade")
            if td.get("should_trade") is not None
            else report.get("should_trade")
        ),
        "setup_score": _f(report.get("setup_score"))
        or _f((report.get("ai_score") or {}).get("total")),
        "findings": findings,
        "gates": {
            "pullback_zone": bool(gates.get("pullback_zone")),
            "pressure_fade": bool(gates.get("pressure_fade")),
            "candle_confirm": bool(gates.get("candle_confirm") or candle.get("ok")),
        },
        "marker_text": (
            f"{decision}"
            + (f" · {structure_event.replace('_', ' ')}" if structure_event else "")
        ),
    }


def _signal_ready_pipeline(report: dict[str, Any]) -> dict[str, Any]:
    """How a signal becomes trade-ready — step checklist for live chart UI."""
    td = report.get("trade_decision") if isinstance(report.get("trade_decision"), dict) else {}
    candle = (
        td.get("candle_entry")
        or report.get("candle_entry")
        or report.get("_candle_entry")
        or {}
    )
    gates = candle.get("gates") if isinstance(candle.get("gates"), dict) else {}
    blocks = td.get("trade_blocks") if isinstance(td.get("trade_blocks"), dict) else {}
    if not blocks:
        blocks = report.get("trade_blocks") if isinstance(report.get("trade_blocks"), dict) else {}
    late = td.get("late_entry") or report.get("late_entry") or {}
    adaptive = td.get("adaptive_entry") or report.get("adaptive_entry") or {}
    ede = td.get("entry_decision_engine") or report.get("entry_decision_engine") or {}
    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    gi = report.get("gate_intelligence") or td.get("gate_intelligence") or {}
    final_gi = None
    for g in gi.get("gates") or []:
        if isinstance(g, dict) and g.get("id") == "final_decision":
            final_gi = g
            break

    decision = str(
        td.get("decision") or report.get("signal_side") or report.get("decision") or "WAIT"
    ).upper()
    setup = _f(report.get("setup_score"))
    if setup is None:
        ai = report.get("ai_score") or {}
        setup = _f(ai.get("total") if isinstance(ai, dict) else None, 0.0) or 0.0
    should = bool(
        td.get("should_trade")
        if td.get("should_trade") is not None
        else report.get("should_trade")
    )
    provisional = bool(report.get("provisional_setup"))
    align = str(mtf.get("alignment") or "")
    m5 = str((mtf.get("gates") or {}).get("exec_5m") or "").lower()
    m5_ok = not (
        (decision == "SHORT" and m5 == "bullish")
        or (decision == "LONG" and m5 == "bearish")
        or align in {"ltf_against_htf", "conflict"}
    )
    pullback_ok = bool(gates.get("pullback_zone"))
    pressure_ok = bool(gates.get("pressure_fade"))
    candle_ok = bool(gates.get("candle_confirm") or candle.get("ok"))
    blocks_ok = bool(blocks.get("ok", True)) if blocks else True
    late_ok = bool(late.get("ok", True)) and not (
        bool(late.get("late")) and not bool(late.get("eligible"))
    )
    adaptive_ok = bool(
        adaptive.get("ok")
        or adaptive.get("controlled_live_pilot_authorized")
        or (
            adaptive.get("failed_step") == "adaptive_wait_plan"
            and not adaptive.get("failed_gates")
        )
    )
    ede_ok = bool(ede.get("ok")) if ede else adaptive_ok
    score_ok = float(setup) >= 70.0
    side_ok = decision in {"LONG", "SHORT"}

    steps = [
        {
            "id": "deep_analysis",
            "label": "Deep analysis (not light bias)",
            "ok": not provisional,
            "detail": "provisional" if provisional else "deep",
        },
        {
            "id": "score_floor",
            "label": "Setup score ≥ 70",
            "ok": score_ok,
            "detail": f"{round(float(setup), 1)}/100",
        },
        {
            "id": "side",
            "label": "Directional side (LONG/SHORT)",
            "ok": side_ok,
            "detail": decision,
        },
        {
            "id": "pullback_zone",
            "label": "Pullback / rally zone",
            "ok": pullback_ok if side_ok else False,
            "detail": "PASS" if pullback_ok else "WAIT for supply/demand",
        },
        {
            "id": "pressure_fade",
            "label": "Pressure fade",
            "ok": pressure_ok if side_ok else False,
            "detail": "PASS" if pressure_ok else "waiting",
        },
        {
            "id": "candle_confirm",
            "label": "Candle confirmation",
            "ok": candle_ok if side_ok else False,
            "detail": str(candle.get("confirm") or ("PASS" if candle_ok else "waiting")),
        },
        {
            "id": "mtf_5m",
            "label": "MTF / 5M not against side",
            "ok": m5_ok if side_ok else False,
            "detail": f"{align or '—'} · 5M {m5 or '—'}",
        },
        {
            "id": "trade_blocks",
            "label": "No dump/pump chase / RR / HTF block",
            "ok": blocks_ok if side_ok else False,
            "detail": (
                (blocks.get("blocks") or [{}])[0].get("id")
                if not blocks_ok and (blocks.get("blocks") or [])
                else "clear"
            ),
        },
        {
            "id": "late_entry",
            "label": "Late-entry clear",
            "ok": late_ok if side_ok else False,
            "detail": str(late.get("primary") or late.get("status") or ("ok" if late_ok else "late")),
        },
        {
            "id": "adaptive_ede",
            "label": "Adaptive + Entry Decision authorize",
            "ok": (adaptive_ok and ede_ok) if side_ok else False,
            "detail": str(
                adaptive.get("family")
                or ede.get("setup_family")
                or adaptive.get("failed_step")
                or "—"
            ),
        },
        {
            "id": "should_trade",
            "label": "Signal ready → should_trade",
            "ok": should,
            "detail": "READY" if should else "not ready",
        },
    ]
    passed = sum(1 for s in steps if s.get("ok"))
    return {
        "ready": should,
        "decision": decision,
        "setup_score": round(float(setup), 1),
        "passed": passed,
        "total": len(steps),
        "summary": (
            f"Signal READY ({decision})"
            if should
            else f"Not ready · {passed}/{len(steps)} gates"
        ),
        "final_gate": (final_gi or {}).get("status"),
        "steps": steps,
        "rule": (
            "deep + score≥70 + pullback zone + pressure + candle + MTF/5M "
            "+ no extended chase + late clear + adaptive/EDE → should_trade"
        ),
    }


def build_ai_analysis_page(
    detail: dict[str, Any] | None,
    *,
    symbol: str | None = None,
    klines: list[list[Any]] | None = None,
    cache_age_sec: float | None = None,
) -> dict[str, Any]:
    """Assemble Step 7.2 AI Analysis Page — all sections always present."""
    detail = detail or {}
    report = dict(detail.get("report") or {})
    sym = (symbol or report.get("symbol") or detail.get("symbol") or "").upper() or None
    base, quote = _base_quote(sym)
    decision = str(report.get("decision") or "WAIT").upper()
    if decision not in {"LONG", "SHORT", "WAIT"}:
        decision = "WAIT"

    setup = _f(report.get("setup_score"))
    if setup is None:
        ai = report.get("ai_score") or {}
        setup = _f(ai.get("total") if isinstance(ai, dict) else None, 0.0) or 0.0

    mtf = report.get("multi_timeframe") or {}
    readings = mtf.get("readings") or []
    stack = mtf.get("stack") or {}
    rows: list[dict[str, str]] = []
    if readings:
        for r in readings:
            if not isinstance(r, dict):
                continue
            tf = str(r.get("timeframe") or r.get("tf") or "").lower()
            rows.append(
                {
                    "timeframe": tf.upper() if tf else "—",
                    "direction": _direction_for_tf(r),
                }
            )
    else:
        for tf in MTF_ORDER:
            r = stack.get(tf) or stack.get(tf.upper()) or {}
            rows.append(
                {
                    "timeframe": tf.upper(),
                    "direction": _direction_for_tf(r) if r else "Unknown",
                }
            )
    # Ensure 5M shows pending when execution bias exists but entry not confirmed
    if rows and str(rows[-1].get("timeframe")).upper() == "5M":
        if decision in {"LONG", "SHORT"} and not (
            report.get("entry_confirmation")
            or (report.get("trade_decision") or {}).get("entry_confirmation")
        ):
            if rows[-1]["direction"] in {"Bullish", "Bearish"}:
                rows[-1]["direction"] = "Confirmation Pending"

    model_p = _model_probability(report)
    cls_label = report.get("classification_label") or report.get("classification") or "—"
    deep = _deep_report(report)
    age = float(cache_age_sec) if cache_age_sec is not None else None
    chart_bars = _chart_bars(klines)
    chart_overlays = _chart_overlays(report, detail)
    signal_ready = _signal_ready_pipeline(report)
    # Prefer trade_decision should_trade / decision for header truth
    td = report.get("trade_decision") if isinstance(report.get("trade_decision"), dict) else {}
    header_decision = str(td.get("decision") or decision).upper()
    if header_decision not in {"LONG", "SHORT", "WAIT"}:
        header_decision = decision
    header_should = (
        td.get("should_trade")
        if td.get("should_trade") is not None
        else report.get("should_trade")
    )

    return {
        "ok": True,
        "phase": 7,
        "step": "7.2",
        "engine": "ai_analysis_page_v1",
        "product": "AI Expert Futures Trading System",
        "sections": list(ANALYSIS_PAGE_SECTIONS),
        "header": {
            "title": f"Coin Analysis — {sym or '—'}",
            "symbol": sym,
            "base": base,
            "quote": quote,
            "pair_label": f"{base} / {quote}",
            "decision": header_decision,
            "decision_label": (
                f"READY {header_decision}"
                if header_should and header_decision in {"LONG", "SHORT"}
                else f"{header_decision}"
            ),
            "classification": cls_label,
            "setup_score": round(float(setup), 1),
            "setup_score_label": f"{round(float(setup)):.0f}/100",
            "model_probability": model_p,
            "should_trade": header_should,
            "signal_cancelled": bool(report.get("signal_cancelled")),
            "signal_ready_summary": signal_ready.get("summary"),
        },
        "live_chart": {
            "symbol": sym,
            "timeframe": "15m",
            "bars": chart_bars,
            "overlays": chart_overlays,
            "bar_count": len(chart_bars),
            "source": report.get("candle_source") or "engine_klines",
        },
        "signal_ready": signal_ready,
        "multi_timeframe": {
            "rows": rows,
            "classification": (mtf.get("classification") or {}),
            "rule": "counter_trend_gets_separate_risk_class",
        },
        "analysis_findings": _build_findings(report),
        "gate_intelligence": (
            report.get("gate_intelligence")
            or (report.get("trade_decision") or {}).get("gate_intelligence")
            or (deep.get("trade_decision") or {}).get("gate_intelligence")
            or {}
        ),
        "candle_inspector": _candle_inspector(report, klines),
        "market_structure_viewer": _market_structure_viewer(report),
        "futures_intelligence": _futures_intelligence(report),
        "ai_explanation": _ai_explanation(report, detail),
        "deep_report": deep,
        "execution_plan": _execution_plan(detail),
        "plan": detail.get("plan"),
        "risk": detail.get("risk"),
        "cache_age_sec": round(age, 2) if age is not None else None,
        "stale": bool(age is not None and age > 90.0),
        "disclaimer": (
            "সম্পূর্ণ Analysis UI engine-derived; Model Probability Live Prediction নয়"
        ),
        "candle_source": report.get("candle_source"),
        "candle_source_note": report.get("candle_source_note"),
        "report": {
            "symbol": sym,
            "decision": decision,
            "setup_score": setup,
            "should_trade": report.get("should_trade"),
            "reasons": list(report.get("reasons") or [])[:8],
            "candle_source": report.get("candle_source"),
            "last_close": report.get("last_close"),
            **{k: deep.get(k) for k in (
                "anatomy",
                "patterns",
                "pattern_context",
                "market_structure",
                "structure",
                "liquidity",
                "smart_money",
                "technical",
                "multi_timeframe",
                "futures_intel",
                "futures_data",
                "spot_trade_freq",
                "special_signals",
                "liquidation_heatmap",
                "data_quality",
                "confirmations",
                "risk_class",
                "risk_size_mult",
                "classification",
                "classification_label",
                "trade_decision",
                "ai_score",
            )},
        },
        "spot_trade_freq": deep.get("spot_trade_freq") or {},
        "hidden_from_admin": False,
        "rule": "advanced_analysis_page_per_selected_coin",
    }
