"""Scanner ranking hooks for Top 100 Volume Breakout path."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.market_scanner import display_symbol, normalize_symbol
from spot_ta_bot.modules.volume_breakout_top100.config import load_vbr_config


def score_breakout_readiness(row: dict[str, Any]) -> float:
    """0–100 heuristic: volume surge first, then liquidity / trend — not oversold grinders."""
    cfg = load_vbr_config()
    base = float(row.get("signal_score") or 50.0)
    qv = float(row.get("quote_volume_24h") or 0)
    liq = min(12.0, 12.0 * ((qv / 50_000_000.0) ** 0.5) if qv > 0 else 0.0)
    vol_ratio = float(row.get("volume_ratio") or 0)
    if vol_ratio <= 0:
        vol_ratio = float(((row.get("indicators") or {}).get("values") or {}).get("volume_ratio") or 0)
    # Volume is the primary VBR edge — reward real surges hard.
    vol_term = 0.0
    if vol_ratio >= float(cfg.min_volume_ratio) + 1.0:  # ≥2.5×
        vol_term = 24.0
    elif vol_ratio >= float(cfg.min_volume_ratio) + 0.5:  # ≥2.0×
        vol_term = 18.0
    elif vol_ratio >= float(cfg.min_volume_ratio):  # ≥1.5×
        vol_term = 12.0
    elif vol_ratio >= 1.2:
        vol_term = 3.0
    else:
        vol_term = -6.0  # no surge → deprioritize grinders / dead volume
    chg = float(row.get("change_24h_pct") or 0)
    soft_cap = float(cfg.max_entry_change_24h_pct)
    chase_cap = float(getattr(cfg, "max_chase_change_24h_pct", 22.0) or 22.0)
    pump_pen = 0.0
    if chg >= chase_cap:
        pump_pen = -25.0
    elif chg >= soft_cap + 4.0:
        # Early real pumps with volume get a smaller penalty
        pump_pen = -4.0 if vol_ratio >= float(cfg.min_volume_ratio) + 0.5 else -12.0
    elif chg >= soft_cap:
        pump_pen = 2.0 if vol_ratio >= float(cfg.min_volume_ratio) else -6.0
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
    if bool(row.get("volume_breakout")):
        vol_term += 4.0
    # Deep signal_score is secondary — volume/structure dominate for VBR hunt.
    blended = 0.35 * base + 0.65 * max(
        0.0, min(100.0, 50.0 + liq + vol_term + pump_pen + spread_pen + trend_bonus)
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
