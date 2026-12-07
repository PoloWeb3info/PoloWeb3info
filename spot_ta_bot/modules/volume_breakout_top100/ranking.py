"""Scanner ranking hooks for Top 100 Volume Breakout path."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.market_scanner import display_symbol, normalize_symbol
from spot_ta_bot.modules.volume_breakout_top100.config import load_vbr_config


def score_breakout_readiness(row: dict[str, Any]) -> float:
    """0–100 heuristic aligned with profitable manual picks (DOGE/UNI-style).

    Prefer: liquid quote vol, 15m+30m bullish, RSI 40–68, volume surge,
    not chase / not overbought. Illiquid (&lt;$1M) should be filtered upstream.
    """
    cfg = load_vbr_config()
    base = float(row.get("signal_score") or 50.0)
    qv = float(row.get("quote_volume_24h") or 0)
    # Stronger liquidity weight — manual picks were high-QV majors/alts.
    liq = min(16.0, 16.0 * ((qv / 40_000_000.0) ** 0.5) if qv > 0 else 0.0)
    vol_ratio = float(row.get("volume_ratio") or 0)
    if vol_ratio <= 0:
        vol_ratio = float(((row.get("indicators") or {}).get("values") or {}).get("volume_ratio") or 0)
    # Soft preference for volume (bonus only) — no hard ≥1.5× gate / no dead-volume reject.
    vol_term = 0.0
    if vol_ratio >= 2.5:
        vol_term = 18.0
    elif vol_ratio >= 2.0:
        vol_term = 12.0
    elif vol_ratio >= 1.5:
        vol_term = 8.0
    elif vol_ratio >= 1.2:
        vol_term = 4.0
    chg = float(row.get("change_24h_pct") or 0)
    soft_cap = float(cfg.max_entry_change_24h_pct)
    chase_cap = float(getattr(cfg, "max_chase_change_24h_pct", 22.0) or 22.0)
    pump_pen = 0.0
    if chg >= chase_cap:
        pump_pen = -25.0
    elif chg >= soft_cap + 4.0:
        # Still under absolute chase — mild haircut only (keep early pumps findable).
        pump_pen = -3.0
    elif chg >= soft_cap:
        pump_pen = 4.0
    elif 2.0 <= chg < soft_cap:
        pump_pen = min(8.0, chg * 0.55)
    elif chg < -5.0:
        pump_pen = -8.0
    spread_bps = float(row.get("spread_bps") or (float(row.get("spread_pct") or 0) * 100.0))
    spread_pen = -10.0 if spread_bps > float(cfg.max_spread_bps) else 0.0
    trend_bonus = 0.0
    if str(row.get("market_trend") or row.get("regression_trend") or "") in {"up", "bullish"}:
        trend_bonus = 6.0
    if str(row.get("ema_trend") or "") == "bullish":
        trend_bonus += 3.0
    # Dual-TF bullish (pipeline 15m+30m) — same gate as manual DOGE/UNI picks.
    m15 = str(row.get("m15_bias") or row.get("confirmation_bias") or "").lower()
    m30 = str(row.get("m30_bias") or row.get("direction_bias") or "").lower()
    if m15 == "bullish" and m30 == "bullish":
        trend_bonus += 12.0
    elif m15 == "bullish" or m30 == "bullish":
        trend_bonus += 4.0
    # RSI sweet zone 40–68 (DOGE~60 / UNI~47); overbought haircut.
    rsi = row.get("rsi")
    if rsi is None:
        rsi = ((row.get("indicators") or {}).get("values") or {}).get("rsi")
    try:
        rsi_f = float(rsi) if rsi is not None else None
    except (TypeError, ValueError):
        rsi_f = None
    rsi_term = 0.0
    if rsi_f is not None:
        if 40.0 <= rsi_f <= 68.0:
            rsi_term = 10.0
        elif 68.0 < rsi_f <= 75.0:
            rsi_term = 2.0
        elif rsi_f > 75.0:
            rsi_term = -12.0
        elif rsi_f < 30.0:
            rsi_term = -4.0
    if bool(row.get("volume_breakout")):
        vol_term += 4.0
    # Deep signal_score is secondary — liquidity + dual-TF + RSI dominate hunt.
    blended = 0.30 * base + 0.70 * max(
        0.0,
        min(100.0, 48.0 + liq + vol_term + pump_pen + spread_pen + trend_bonus + rsi_term),
    )
    return round(max(0.0, min(100.0, blended)), 2)


def rank_top100_candidates(
    rows: list[dict[str, Any]] | None,
    *,
    min_score: float | None = None,
    require_deep: bool = False,
    exclude_symbols: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Rank filter-passing rows with VBR readiness score for route/watch."""
    cfg = load_vbr_config()
    floor = float(min_score if min_score is not None else cfg.min_route_score)
    scan_cap = float(getattr(cfg, "max_scan_change_24h_pct", 28.0) or 28.0)
    exclude = {normalize_symbol(s) for s in (exclude_symbols or set())}
    out: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict) or row.get("error"):
            continue
        if not row.get("passed_filters", True):
            continue
        if row.get("tradable") is False:
            continue
        raw = normalize_symbol(str(row.get("symbol_raw") or row.get("symbol") or ""))
        if not raw or not raw.endswith("USDT") or raw in exclude:
            continue
        tier = str(row.get("scan_tier") or "lightweight")
        if require_deep and tier != "deep":
            continue
        chg = float(row.get("change_24h_pct") or 0)
        # Visibility window (wider than entry chase) so real pumps stay findable.
        if chg > scan_cap:
            continue
        # Hard liquidity floor (default $1M) — same as manual pick + live env.
        min_qv = float(getattr(cfg, "min_quote_volume_24h", 1_000_000.0) or 0)
        qv = float(row.get("quote_volume_24h") or 0)
        if min_qv > 0 and qv > 0 and qv < min_qv:
            continue
        spread_bps = float(row.get("spread_bps") or (float(row.get("spread_pct") or 0) * 100.0))
        if spread_bps > float(cfg.max_spread_bps) and tier == "deep":
            continue
        readiness = score_breakout_readiness(row)
        if readiness < floor:
            continue
        strong = readiness >= float(cfg.min_strong_signal_score)
        vol_ratio = float(row.get("volume_ratio") or 0)
        if vol_ratio <= 0:
            vol_ratio = float(((row.get("indicators") or {}).get("values") or {}).get("volume_ratio") or 0)
        out.append(
            {
                "symbol": display_symbol(raw),
                "symbol_raw": raw,
                "signal_score": float(row.get("signal_score") or 0),
                "vbr_readiness_score": readiness,
                "strong_signal": strong,
                "change_24h_pct": row.get("change_24h_pct"),
                "quote_volume_24h": row.get("quote_volume_24h"),
                "volume_ratio": vol_ratio,
                "volume_breakout": bool(row.get("volume_breakout")),
                "market_trend": row.get("market_trend") or row.get("regression_trend"),
                "ema_trend": row.get("ema_trend"),
                "rsi": row.get("rsi"),
                "scan_tier": tier,
                "primary_strategy": cfg.primary_strategy_id,
            }
        )
    out.sort(
        key=lambda r: (
            0 if r.get("scan_tier") == "deep" else 1,
            0 if r.get("strong_signal") else 1,
            -float(r.get("volume_ratio") or 0),
            -float(r["vbr_readiness_score"]),
            -float(r.get("quote_volume_24h") or 0),
        )
    )
    return out
