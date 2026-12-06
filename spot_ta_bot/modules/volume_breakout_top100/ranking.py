"""Scanner ranking hooks for Top 100 Volume Breakout path."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.market_scanner import display_symbol, normalize_symbol
from spot_ta_bot.modules.volume_breakout_top100.config import load_vbr_config


def score_breakout_readiness(row: dict[str, Any]) -> float:
    """0–100 heuristic: liquidity + orderly volume + non-parabolic + structure hints."""
    cfg = load_vbr_config()
    base = float(row.get("signal_score") or 50.0)
    qv = float(row.get("quote_volume_24h") or 0)
    # Liquidity term (log-ish via sqrt relative to 50M quote)
    liq = min(15.0, 15.0 * ((qv / 50_000_000.0) ** 0.5) if qv > 0 else 0.0)
    vol_ratio = float(row.get("volume_ratio") or 0)
    if vol_ratio <= 0:
        # deep scan may stash under indicators
        vol_ratio = float(((row.get("indicators") or {}).get("values") or {}).get("volume_ratio") or 0)
    vol_term = 0.0
    if vol_ratio >= float(cfg.min_volume_ratio) + 0.5:
        vol_term = 12.0
    elif vol_ratio >= float(cfg.min_volume_ratio):
        vol_term = 6.0
    chg = float(row.get("change_24h_pct") or 0)
    pump_pen = 0.0
    if chg >= 20.0:
        pump_pen = -20.0
    elif chg >= float(cfg.max_entry_change_24h_pct):
        pump_pen = -10.0
    elif 1.0 <= chg < float(cfg.max_entry_change_24h_pct):
        pump_pen = min(6.0, chg * 0.5)
    spread_bps = float(row.get("spread_bps") or (float(row.get("spread_pct") or 0) * 100.0))
    spread_pen = -8.0 if spread_bps > float(cfg.max_spread_bps) else 0.0
    trend_bonus = 0.0
    if str(row.get("market_trend") or row.get("regression_trend") or "") in {"up", "bullish"}:
        trend_bonus = 6.0
    if str(row.get("ema_trend") or "") == "bullish":
        trend_bonus += 4.0
    score = base * 0.55 + 40.0 + liq + vol_term + pump_pen + spread_pen + trend_bonus - 40.0
    # Re-center: blend keeps deep signal_score dominant while applying VBR bias
    score = 0.6 * base + 0.4 * max(0.0, min(100.0, 50.0 + liq + vol_term + pump_pen + spread_pen + trend_bonus))
    return round(max(0.0, min(100.0, score)), 2)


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
        if chg > float(cfg.max_entry_change_24h_pct):
            continue
        spread_bps = float(row.get("spread_bps") or (float(row.get("spread_pct") or 0) * 100.0))
        if spread_bps > float(cfg.max_spread_bps) and tier == "deep":
            continue
        readiness = score_breakout_readiness(row)
        if readiness < floor:
            continue
        strong = readiness >= float(cfg.min_strong_signal_score)
        out.append(
            {
                "symbol": display_symbol(raw),
                "symbol_raw": raw,
                "signal_score": float(row.get("signal_score") or 0),
                "vbr_readiness_score": readiness,
                "strong_signal": strong,
                "change_24h_pct": row.get("change_24h_pct"),
                "quote_volume_24h": row.get("quote_volume_24h"),
                "market_trend": row.get("market_trend") or row.get("regression_trend"),
                "ema_trend": row.get("ema_trend"),
                "scan_tier": tier,
                "primary_strategy": cfg.primary_strategy_id,
            }
        )
    out.sort(
        key=lambda r: (
            0 if r.get("scan_tier") == "deep" else 1,
            0 if r.get("strong_signal") else 1,
            -float(r["vbr_readiness_score"]),
            -float(r.get("quote_volume_24h") or 0),
        )
    )
    return out
