"""PRD §8 — Multi-Timeframe Analysis.

Live pipeline roles (user upgrade):
  30m — main market direction (trade HTF)
  15m — main entry / confirmation (trade LTF)
  5m / 1m / 1h — optional context only (do not authorize trades)

Synchronization: never mix a completed lower-TF candle with an incomplete
higher-TF candle as if both were final. All TFs are truncated to a shared
closed-candle sync timestamp.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from spot_ta_bot.modules.analysis.indicators import IndicatorConfig, compute_indicators
from spot_ta_bot.modules.analysis.regression import RegressionConfig, compute_regression
from spot_ta_bot.modules.charting import split_closed_and_forming
from spot_ta_bot.modules.market.structure import MarketStructureConfig, analyze_market_structure

TF_MS: dict[str, int] = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}

# Trade signals authorize from 30m + 15m only.
DEFAULT_MTF_TIMEFRAMES: tuple[str, ...] = ("30m", "15m")
TF_PURPOSE: dict[str, str] = {
    "30m": "main_market_direction",
    "15m": "main_entry_confirmation",
    "1h": "optional_context",
    "5m": "optional_short_term_timing",
    "1m": "optional_execution_timing",
}


@dataclass
class MultiTimeframeConfig:
    timeframes: tuple[str, ...] = field(default_factory=lambda: DEFAULT_MTF_TIMEFRAMES)
    required_timeframes: tuple[str, ...] = ("30m", "15m")
    optional_timeframes: tuple[str, ...] = ()
    entry_timeframe: str = "15m"
    direction_timeframe: str = "30m"
    confirmation_timeframe: str = "15m"
    execution_timeframe: str = "15m"
    execution_optional: bool = True
    # HTF veto uses direction_timeframe (30m), not 1h.
    htf_strong_bearish_blocks_buy: bool = True
    htf_strong_bullish_blocks_sell: bool = True  # spot exits still allowed; blocks short-style buys only
    htf_conflict_score_scale: float = 0.35  # when not hard-blocked, scale score
    min_buy_confluence: int = 3
    kline_limits: dict[str, int] = field(
        default_factory=lambda: {"30m": 200, "15m": 200, "1h": 200, "5m": 250, "1m": 300}
    )

    def normalized(self) -> "MultiTimeframeConfig":
        tfs = tuple(t for t in (self.timeframes or DEFAULT_MTF_TIMEFRAMES) if t in TF_MS) or DEFAULT_MTF_TIMEFRAMES
        default_req = tuple(t for t in ("30m", "15m") if t in tfs) or tuple(tfs[:2])
        req = tuple(t for t in (self.required_timeframes or default_req) if t in tfs)
        opt = tuple(t for t in (self.optional_timeframes or ()) if t in tfs)
        direction_default = "30m" if "30m" in tfs else (tfs[0] if tfs else "30m")
        confirm_default = "15m" if "15m" in tfs else direction_default
        return MultiTimeframeConfig(
            timeframes=tfs,
            required_timeframes=req or default_req,
            optional_timeframes=opt,
            entry_timeframe=self.entry_timeframe if self.entry_timeframe in tfs else confirm_default,
            direction_timeframe=(
                self.direction_timeframe if self.direction_timeframe in tfs else direction_default
            ),
            confirmation_timeframe=(
                self.confirmation_timeframe if self.confirmation_timeframe in tfs else confirm_default
            ),
            execution_timeframe=(
                self.execution_timeframe if self.execution_timeframe in tfs else confirm_default
            ),
            execution_optional=bool(self.execution_optional),
            htf_strong_bearish_blocks_buy=bool(self.htf_strong_bearish_blocks_buy),
            htf_strong_bullish_blocks_sell=bool(self.htf_strong_bullish_blocks_sell),
            htf_conflict_score_scale=min(1.0, max(0.0, float(self.htf_conflict_score_scale))),
            min_buy_confluence=max(2, int(self.min_buy_confluence)),
            kline_limits=dict(self.kline_limits or {}),
        )

    def as_dict(self) -> dict[str, Any]:
        c = self.normalized()
        return {
            "timeframes": list(c.timeframes),
            "required_timeframes": list(c.required_timeframes),
            "optional_timeframes": list(c.optional_timeframes),
            "purposes": {tf: TF_PURPOSE.get(tf, "custom") for tf in c.timeframes},
            "entry_timeframe": c.entry_timeframe,
            "direction_timeframe": c.direction_timeframe,
            "confirmation_timeframe": c.confirmation_timeframe,
            "execution_timeframe": c.execution_timeframe,
            "execution_optional": c.execution_optional,
            "htf_strong_bearish_blocks_buy": c.htf_strong_bearish_blocks_buy,
            "htf_conflict_score_scale": c.htf_conflict_score_scale,
            "min_buy_confluence": c.min_buy_confluence,
            "kline_limits": c.kline_limits,
            "sync_rule": "shared_closed_candle_timestamp",
            "no_mix_completed_ltf_with_incomplete_htf": True,
            "section": "8_multi_timeframe_analysis",
        }


def _ts_ms(candle: dict[str, float]) -> int:
    ts = float(candle.get("ts") or 0)
    return int(ts) if ts > 1e12 else int(ts * 1000)


def candle_close_ms(candle: dict[str, float], interval: str) -> int:
    return _ts_ms(candle) + int(TF_MS.get(interval, 0))


def closed_series(candles: list[dict[str, float]]) -> tuple[list[dict[str, float]], dict[str, float] | None]:
    return split_closed_and_forming(candles)


def last_closed_end_ms(closed: list[dict[str, float]], interval: str) -> int | None:
    if not closed:
        return None
    return candle_close_ms(closed[-1], interval)


def synchronize_closed_candles(
    by_tf: dict[str, list[dict[str, float]]],
    *,
    required: tuple[str, ...] | list[str],
) -> dict[str, Any]:
    """Truncate each TF to candles fully closed by the earliest HTF/LTF closed-end.

    Ensures a completed 5m candle is never paired with an incomplete 1h candle
    treated as final.
    """
    meta: dict[str, Any] = {}
    closed_map: dict[str, list[dict[str, float]]] = {}
    forming_map: dict[str, dict[str, float] | None] = {}
    ends: dict[str, int] = {}

    for tf, raw in by_tf.items():
        closed, forming = closed_series(raw or [])
        closed_map[tf] = closed
        forming_map[tf] = forming
        end = last_closed_end_ms(closed, tf)
        if end is not None:
            ends[tf] = end
        meta[tf] = {
            "raw_count": len(raw or []),
            "closed_count": len(closed),
            "forming": forming is not None,
            "last_closed_end_ms": end,
            "purpose": TF_PURPOSE.get(tf),
        }

    req_ends = [ends[tf] for tf in required if tf in ends]
    if not req_ends:
        return {
            "ok": False,
            "reason": "missing_required_closed_candles",
            "sync_ts_ms": None,
            "series": {},
            "meta": meta,
        }

    sync_ts = min(req_ends)
    synced: dict[str, list[dict[str, float]]] = {}
    for tf, closed in closed_map.items():
        synced[tf] = [c for c in closed if candle_close_ms(c, tf) <= sync_ts]
        meta[tf]["synced_count"] = len(synced[tf])
        meta[tf]["dropped_after_sync"] = len(closed) - len(synced[tf])
        # Forming candle is never included in synced analysis
        meta[tf]["forming_excluded_from_analysis"] = True

    # Sanity: no TF may include a candle that closes after sync_ts
    for tf, series in synced.items():
        for c in series:
            assert candle_close_ms(c, tf) <= sync_ts

    return {
        "ok": True,
        "sync_ts_ms": sync_ts,
        "series": synced,
        "forming": forming_map,
        "meta": meta,
        "rule": "all_timeframes_closed_as_of_min_last_closed_end",
        "note": "Incomplete HTF candles are excluded; LTF closed bars beyond HTF close are trimmed to sync_ts.",
    }


def _bias_from_bundle(
    *,
    indicators: dict[str, Any],
    regression: dict[str, Any],
    structure: dict[str, Any],
) -> dict[str, Any]:
    vals = indicators.get("values") or {}
    classification = regression.get("classification") or (regression.get("trend_analysis") or {}).get("classification")
    struct_trend = (structure.get("trend") if isinstance(structure, dict) else None) or (
        (structure.get("structure") or {}).get("trend") if isinstance(structure, dict) else None
    )
    ema_trend = vals.get("ema_trend")
    ema_bull = bool(vals.get("ema_crossover_bullish")) or ema_trend == "bullish"
    ema_bear = (ema_trend == "bearish") or (
        vals.get("ema_9") is not None and vals.get("ema_20") is not None and vals["ema_9"] < vals["ema_20"]
    )
    rsi = vals.get("rsi")
    rsi_recovery = rsi is not None and 30 <= float(rsi) <= 55 and float(vals.get("macd_hist") or 0) >= 0
    rsi_bear = rsi is not None and float(rsi) >= 70
    adx_regime = vals.get("adx_regime")
    price_vs_vwap = vals.get("price_vs_vwap")

    votes_bull = 0
    votes_bear = 0
    reasons: list[str] = []
    if classification == "bullish" or struct_trend == "uptrend":
        votes_bull += 1
        reasons.append("structure_or_reg_bullish")
    if classification == "bearish" or struct_trend == "downtrend":
        votes_bear += 1
        reasons.append("structure_or_reg_bearish")
    if ema_bull:
        votes_bull += 1
        reasons.append("ema_bullish")
    if ema_bear:
        votes_bear += 1
        reasons.append("ema_bearish")
    if price_vs_vwap == "above":
        votes_bull += 1
        reasons.append("above_vwap")
    if price_vs_vwap == "below":
        votes_bear += 1
        reasons.append("below_vwap")

    if votes_bull > votes_bear + 1:
        bias = "bullish"
        strength = "strong" if votes_bull >= 3 and adx_regime == "trending" else "moderate"
    elif votes_bear > votes_bull + 1:
        bias = "bearish"
        strength = "strong" if votes_bear >= 3 and adx_regime == "trending" else "moderate"
    elif votes_bull > votes_bear:
        bias = "bullish"
        strength = "weak"
    elif votes_bear > votes_bull:
        bias = "bearish"
        strength = "weak"
    else:
        bias = "neutral"
        strength = "flat"

    pullback = bool(
        bias in {"bullish", "neutral"}
        and (
            vals.get("ema_pullback_near_20")
            or (rsi is not None and float(rsi) < 45)
            or (classification == "bullish" and (regression.get("near_lower") or (regression.get("channel_position") or 0) < 0.35))
        )
    )

    return {
        "bias": bias,
        "strength": strength,
        "strong_bearish": bias == "bearish" and strength == "strong",
        "strong_bullish": bias == "bullish" and strength == "strong",
        "pullback": pullback,
        "ema_alignment_bullish": ema_bull,
        "rsi_bullish_recovery": bool(rsi_recovery),
        "rsi_overbought": bool(rsi_bear),
        "rsi": rsi,
        "classification": classification,
        "structure_trend": struct_trend,
        "adx_regime": adx_regime,
        "price_vs_vwap": price_vs_vwap,
        "reasons": reasons,
    }


def analyze_timeframe(
    candles: list[dict[str, float]],
    *,
    interval: str,
    indicator_cfg: IndicatorConfig | None = None,
    regression_cfg: RegressionConfig | None = None,
) -> dict[str, Any]:
    if len(candles) < 25:
        return {"ready": False, "interval": interval, "reason": "insufficient_synced_candles"}
    ind_cfg = indicator_cfg or IndicatorConfig()
    reg_cfg = regression_cfg or RegressionConfig()
    ind = compute_indicators(candles, ind_cfg)
    reg = compute_regression(candles, reg_cfg)
    ms = analyze_market_structure(candles, MarketStructureConfig())
    bias = _bias_from_bundle(indicators=ind, regression=reg, structure=ms)
    buy_candidates: list[str] = []
    try:
        from spot_ta_bot.modules.signals.regression_channel import detect_regression_channel_signals

        channel = detect_regression_channel_signals(
            candles=candles,
            regression=reg,
            indicators=ind,
            market={"structure": {"trend": ms.get("trend")}, "volume": {}, "order_book": {}},
            htf_trend=ms.get("trend"),
            rsi_buy_below=float((ind.get("config") or {}).get("rsi_buy_below") or 30.0),
            enabled=True,
        )
        buy_candidates = list(channel.get("buy_candidates") or [])
    except Exception:  # noqa: BLE001
        buy_candidates = ["lower_channel_reclaim"] if reg.get("near_lower") else []
    # Ready when we can form a bias from regression/structure and/or indicators
    ready = bool(reg.get("ready") or ms.get("ready") or ind.get("ready"))
    return {
        "ready": ready,
        "interval": interval,
        "purpose": TF_PURPOSE.get(interval, "custom"),
        "bias": bias,
        "indicators": {
            "ready": ind.get("ready"),
            "values": {
                k: (ind.get("values") or {}).get(k)
                for k in (
                    "ema_9",
                    "ema_20",
                    "ema_50",
                    "ema_200",
                    "ema_trend",
                    "ema_crossover_bullish",
                    "ema_pullback_near_20",
                    "rsi",
                    "macd_hist",
                    "adx",
                    "adx_regime",
                    "vwap",
                    "price_vs_vwap",
                    "volume_ratio",
                    "volume_breakout",
                )
            },
        },
        "regression": {
            "classification": reg.get("classification"),
            "near_lower": reg.get("near_lower"),
            "near_upper": reg.get("near_upper"),
            "channel_position": reg.get("channel_position"),
            "buy_candidates": buy_candidates,
        },
        "structure": {
            "trend": ms.get("trend"),
            "bos": len(ms.get("bos") or []),
            "choch": len(ms.get("choch") or []),
        },
        "last_candle": {
            "open_ts": _ts_ms(candles[-1]),
            "close_ts": candle_close_ms(candles[-1], interval),
            "close": float(candles[-1]["close"]),
        },
        "candle_count": len(candles),
    }


def evaluate_buy_confluence(frames: dict[str, dict[str, Any]], cfg: MultiTimeframeConfig) -> dict[str, Any]:
    """BUY confluence from direction (30m) + confirmation/entry (15m) only."""
    cfg = cfg.normalized()
    direction_frame = frames.get(cfg.direction_timeframe) or {}
    confirm_frame = frames.get(cfg.confirmation_timeframe) or {}
    entry_frame = frames.get(cfg.entry_timeframe) or confirm_frame
    exec_frame = frames.get(cfg.execution_timeframe) or {}

    checks: list[dict[str, Any]] = []

    def _add(code: str, ok: bool, detail: str, weight: float = 1.0) -> None:
        checks.append({"code": code, "ok": ok, "detail": detail, "weight": weight})

    dir_b = direction_frame.get("bias") or {}
    conf_b = confirm_frame.get("bias") or {}
    entry_b = entry_frame.get("bias") or {}
    entry_ind = ((entry_frame.get("indicators") or {}).get("values") or {})
    entry_reg = entry_frame.get("regression") or {}
    dir_tf = cfg.direction_timeframe
    conf_tf = cfg.confirmation_timeframe

    _add(
        "direction_bullish",
        dir_b.get("bias") == "bullish",
        f"{dir_tf} bias={dir_b.get('bias')}/{dir_b.get('strength')}",
        1.5,
    )
    _add(
        "confirmation_bullish",
        conf_b.get("bias") == "bullish",
        f"{conf_tf} bias={conf_b.get('bias')}",
        1.5,
    )
    _add(
        "entry_pullback_or_hold",
        bool(entry_b.get("pullback"))
        or bool(entry_ind.get("ema_pullback_near_20"))
        or entry_b.get("bias") == "bullish",
        f"{cfg.entry_timeframe} pullback/hold",
        1.0,
    )
    _add(
        "rsi_bullish_recovery",
        bool(entry_b.get("rsi_bullish_recovery")) or bool(conf_b.get("rsi_bullish_recovery")),
        f"RSI={entry_ind.get('rsi')}",
        1.0,
    )
    _add(
        "ema_bullish_alignment",
        bool(entry_b.get("ema_alignment_bullish")) or bool(conf_b.get("ema_alignment_bullish")),
        f"ema_trend={entry_ind.get('ema_trend')}",
        1.0,
    )
    reclaim = "lower_channel_reclaim" in (entry_reg.get("buy_candidates") or []) or bool(
        entry_reg.get("near_lower")
    )
    _add("regression_lower_reclaim", reclaim, "regression lower reclaim / near lower", 1.2)
    vol_ok = float(entry_ind.get("volume_ratio") or 0) >= 1.2 or bool(entry_ind.get("volume_breakout"))
    _add("volume_confirmation", vol_ok, f"vol_ratio={entry_ind.get('volume_ratio')}", 0.8)

    if not cfg.execution_optional and exec_frame and cfg.execution_timeframe not in {
        cfg.confirmation_timeframe,
        cfg.entry_timeframe,
        cfg.direction_timeframe,
    }:
        exec_b = exec_frame.get("bias") or {}
        _add(
            "execution_not_opposed",
            exec_b.get("bias") != "bearish",
            f"{cfg.execution_timeframe} bias={exec_b.get('bias')}",
            0.5,
        )

    hits = [c for c in checks if c["ok"]]
    score = sum(float(c["weight"]) for c in hits)
    max_score = sum(float(c["weight"]) for c in checks) or 1.0
    confluence_count = len(hits)

    veto = False
    veto_reason = None
    scale = 1.0
    if dir_b.get("strong_bearish"):
        if cfg.htf_strong_bearish_blocks_buy:
            veto = True
            veto_reason = f"{dir_tf}_strongly_bearish_blocks_ltf_buy"
        else:
            scale = cfg.htf_conflict_score_scale
            veto_reason = f"{dir_tf}_strongly_bearish_score_scaled"

    # Soft conflict: direction bearish while confirmation bullish → scale (not hard block)
    if not veto and dir_b.get("bias") == "bearish" and conf_b.get("bias") == "bullish":
        scale = min(scale, cfg.htf_conflict_score_scale)
        veto_reason = veto_reason or f"{dir_tf}_bearish_conflicts_{conf_tf}_bullish_scaled"

    normalized = round(100.0 * score / max_score * scale, 2)
    buy_candidate = (not veto) and confluence_count >= cfg.min_buy_confluence and scale > 0

    return {
        "action_candidate": "buy" if buy_candidate else "hold",
        "buy_candidate": buy_candidate,
        "veto": veto,
        "veto_reason": veto_reason,
        "score": normalized,
        "raw_score": round(score, 3),
        "score_scale": scale,
        "confluence_count": confluence_count,
        "min_buy_confluence": cfg.min_buy_confluence,
        "checks": checks,
        "trade_timeframes": {"direction": dir_tf, "confirmation": conf_tf, "entry": cfg.entry_timeframe},
        "example_path": {
            dir_tf: "Bullish" if dir_b.get("bias") == "bullish" else dir_b.get("bias"),
            conf_tf: "Bullish" if conf_b.get("bias") == "bullish" else conf_b.get("bias"),
            cfg.entry_timeframe: (
                "Pullback"
                if (entry_b.get("pullback") or entry_ind.get("ema_pullback_near_20"))
                else entry_b.get("bias")
            ),
            "rsi": "Bullish recovery" if entry_b.get("rsi_bullish_recovery") else "—",
            "ema": "Bullish alignment" if entry_b.get("ema_alignment_bullish") else "—",
            "regression": "Lower Channel Reclaim" if reclaim else "—",
            "volume": "Confirmation" if vol_ok else "—",
        },
    }


def analyze_multi_timeframe(
    candles_by_tf: dict[str, list[dict[str, float]]],
    *,
    cfg: MultiTimeframeConfig | None = None,
    indicator_cfg: IndicatorConfig | None = None,
    regression_cfg: RegressionConfig | None = None,
) -> dict[str, Any]:
    cfg = (cfg or MultiTimeframeConfig()).normalized()
    sync = synchronize_closed_candles(candles_by_tf, required=cfg.required_timeframes)
    if not sync.get("ok"):
        return {
            "ready": False,
            "section": "8_multi_timeframe_analysis",
            "reason": sync.get("reason"),
            "config": cfg.as_dict(),
            "sync": sync,
        }

    frames: dict[str, dict[str, Any]] = {}
    for tf, series in (sync.get("series") or {}).items():
        if tf in cfg.optional_timeframes and cfg.execution_optional and not series:
            frames[tf] = {"ready": False, "interval": tf, "optional": True, "reason": "optional_empty"}
            continue
        frames[tf] = analyze_timeframe(
            series,
            interval=tf,
            indicator_cfg=indicator_cfg,
            regression_cfg=regression_cfg,
        )

    missing_req = [tf for tf in cfg.required_timeframes if not (frames.get(tf) or {}).get("ready")]
    confluence = evaluate_buy_confluence(frames, cfg) if not missing_req else {
        "buy_candidate": False,
        "veto": True,
        "veto_reason": "required_timeframe_not_ready",
        "score": 0,
        "checks": [],
    }

    return {
        "ready": not missing_req,
        "section": "8_multi_timeframe_analysis",
        "sections": ["8_multi_timeframe_analysis"],
        "config": cfg.as_dict(),
        "sync": {
            "ok": True,
            "sync_ts_ms": sync.get("sync_ts_ms"),
            "meta": sync.get("meta"),
            "rule": sync.get("rule"),
            "note": sync.get("note"),
            "forming_excluded": True,
            "no_mix_completed_ltf_with_incomplete_htf": True,
        },
        "timeframes": frames,
        "direction": (frames.get(cfg.direction_timeframe) or {}).get("bias"),
        "confirmation": (frames.get(cfg.confirmation_timeframe) or {}).get("bias"),
        "entry": (frames.get(cfg.entry_timeframe) or {}).get("bias"),
        "execution": (frames.get(cfg.execution_timeframe) or {}).get("bias"),
        "confluence": confluence,
        "features": [
            "multi_timeframe_analysis",
            "tf_30m_main_direction",
            "tf_15m_main_entry_confirmation",
            "trade_signals_15m_30m_only",
            "synchronized_closed_candles",
            "no_incomplete_htf_with_complete_ltf",
            "htf_bearish_veto_or_score_penalty",
            "buy_confluence_evaluation",
        ],
        "note": (
            "Trade authorization uses 30m direction + 15m confirmation only. "
            "All timeframe series share sync_ts_ms from the earliest required TF closed-end. "
            "Forming candles are never treated as final."
        ),
    }


def fetch_and_analyze_mtf(
    *,
    symbol: str,
    fetch_klines: Callable[..., list[dict[str, float]]],
    cfg: MultiTimeframeConfig | None = None,
    indicator_cfg: IndicatorConfig | None = None,
    regression_cfg: RegressionConfig | None = None,
) -> dict[str, Any]:
    """Helper used by admin/workflow: fetch each TF then analyze with sync."""
    cfg = (cfg or MultiTimeframeConfig()).normalized()
    by_tf: dict[str, list[dict[str, float]]] = {}
    for tf in cfg.timeframes:
        limit = int((cfg.kline_limits or {}).get(tf) or 200)
        by_tf[tf] = fetch_klines(symbol, interval=tf, limit=limit)
    return analyze_multi_timeframe(
        by_tf, cfg=cfg, indicator_cfg=indicator_cfg, regression_cfg=regression_cfg
    )


def _rebuild_signal(scored: dict[str, Any]) -> dict[str, Any]:
    """Keep TradeSignal object in sync with adjusted scored fields."""
    from spot_ta_bot.modules.signals.engine import TradeSignal

    sig = scored.get("signal")
    if not isinstance(sig, TradeSignal):
        return scored
    scored["signal"] = TradeSignal(
        action=str(scored.get("action") or sig.action),
        symbol=sig.symbol,
        confidence=float(scored.get("confidence") if scored.get("confidence") is not None else sig.confidence),
        reasons=tuple(scored.get("reasons") or sig.reasons),
        allow_trade=bool(scored.get("allow_trade")),
        confirmations=tuple(scored.get("confirmations") or sig.confirmations),
        required_confirmations=int(scored.get("required_confirmations") or sig.required_confirmations),
        factor_breakdown=tuple(scored.get("factor_breakdown") or sig.factor_breakdown or ()),
        inputs_used=tuple(scored.get("inputs_used") or sig.inputs_used or ()),
        section=getattr(sig, "section", None) or "9_signal_generation_engine",
        signal_id=str(scored.get("signal_id") or getattr(sig, "signal_id", "") or ""),
    )
    return scored


def apply_mtf_to_signal(
    scored: dict[str, Any],
    mtf: dict[str, Any] | None,
) -> dict[str, Any]:
    """Adjust signal score / allow_trade using MTF confluence + HTF veto."""
    if not mtf or not mtf.get("ready"):
        return {**scored, "mtf_applied": False}
    conf = mtf.get("confluence") or {}
    out = dict(scored)
    out["mtf"] = {
        "section": "8_multi_timeframe_analysis",
        "sync_ts_ms": (mtf.get("sync") or {}).get("sync_ts_ms"),
        "direction": mtf.get("direction"),
        "confirmation": mtf.get("confirmation"),
        "entry": mtf.get("entry"),
        "confluence": conf,
    }
    out["mtf_applied"] = True
    reasons = list(out.get("reasons") or [])

    if conf.get("veto") and out.get("action") == "buy":
        out["action"] = "hold"
        out["allow_trade"] = False
        out["score"] = 0.0
        out["confidence"] = 0.0
        reasons.append(f"mtf_veto:{conf.get('veto_reason')}")
        out["reasons"] = reasons
        return _rebuild_signal(out)

    scale = float(conf.get("score_scale") or 1.0)
    if scale < 1.0 and out.get("action") == "buy":
        out["score"] = round(float(out.get("score") or 0) * scale, 2)
        out["confidence"] = float(out.get("confidence") or 0) * scale
        reasons.append(f"mtf_score_scaled:{scale}")
        if out["score"] < 25:
            out["allow_trade"] = False
            out["action"] = "hold"
            reasons.append("mtf_scaled_score_too_low")

    # Soft boost on confluence — §11: do not authorize BUY / allow_trade from MTF alone
    if conf.get("buy_candidate") and out.get("action") in {"buy", "hold"}:
        boost = min(100.0, float(out.get("score") or 0) * 0.25 + float(conf.get("score") or 0) * 0.35)
        blended = round(min(100.0, max(float(out.get("score") or 0), boost)), 2)
        if conf.get("buy_candidate") and blended >= 40 and not conf.get("veto"):
            out["score"] = blended
            out["confidence"] = max(float(out.get("confidence") or 0), blended / 100.0)
            reasons.append("mtf_buy_confluence_score_only")
            out["mtf_example"] = conf.get("example_path")
            # Keep existing action/allow_trade; full §11 workflow + §9.2 must authorize
            confs = list(out.get("confirmations") or [])
            if "mtf_confluence" not in confs:
                confs.append("mtf_confluence")
            out["confirmations"] = confs
            out["confirmation_count"] = len(confs)

    out["reasons"] = reasons
    return _rebuild_signal(out)
