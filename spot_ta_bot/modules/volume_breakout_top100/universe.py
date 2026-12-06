"""Top 100 USDT universe selection (liquidity rank)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.market_scanner import (
    DEFAULT_WATCHLIST,
    EXCLUDED_UNIVERSE_BASES,
    display_symbol,
    normalize_symbol,
)
from spot_ta_bot.modules.volume_breakout_top100.config import load_vbr_config


def _exclude(sym: str) -> bool:
    s = normalize_symbol(sym)
    if not s.endswith("USDT"):
        return True
    base = s[:-4]
    if base in EXCLUDED_UNIVERSE_BASES:
        return True
    if base.endswith(("UP", "DOWN", "BULL", "BEAR")) and len(base) > 3:
        return True
    return False


def select_top100_usdt_universe(
    tickers: list[dict[str, Any]] | None,
    *,
    limit: int | None = None,
    pin_defaults: bool = True,
    min_quote_volume: float = 0.0,
) -> dict[str, Any]:
    """Rank Binance 24h USDT tickers by quote volume and keep Top N."""
    cfg = load_vbr_config()
    n = int(limit if limit is not None else cfg.universe_size)
    n = max(1, min(500, n))
    ranked: list[dict[str, Any]] = []
    for t in tickers or []:
        sym = normalize_symbol(str(t.get("symbol") or ""))
        if _exclude(sym):
            continue
        qv = float(t.get("quote_volume") or 0)
        if qv < float(min_quote_volume):
            continue
        ranked.append(
            {
                "symbol": display_symbol(sym),
                "symbol_raw": sym,
                "quote_volume_24h": qv,
                "change_24h_pct": float(t.get("price_change_pct") or t.get("change_24h_pct") or 0),
                "last": float(t.get("last") or t.get("current_price") or 0),
            }
        )
    ranked.sort(key=lambda r: -float(r["quote_volume_24h"]))
    top = ranked[:n]

    watchlist = [r["symbol_raw"] for r in top]
    if pin_defaults:
        pinned = [normalize_symbol(s) for s in DEFAULT_WATCHLIST]
        merged: list[str] = []
        for s in pinned + watchlist:
            if s not in merged:
                merged.append(s)
        # Keep pins + fill to N
        rest = [s for s in merged if s not in pinned]
        watchlist = pinned + rest[: max(0, n - len(pinned))]
        # Re-order top rows for status to match watchlist preference while keeping volume rank meta
        by_raw = {r["symbol_raw"]: r for r in ranked}
        top = [by_raw[s] for s in watchlist if s in by_raw]

    return {
        "ok": True,
        "mode": "top100_quote_volume",
        "universe_size": len(watchlist),
        "limit": n,
        "watchlist": watchlist,
        "rows": top,
        "source_tickers": len(tickers or []),
        "excluded_stables_leveraged": True,
        "note": "Top N Binance Spot USDT pairs by 24h quote volume",
    }


def top100_status_block(universe: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = load_vbr_config()
    return {
        "section": "volume_breakout_top100",
        "phase": "1_2_foundation",
        "config": cfg.as_dict(),
        "universe": universe,
        "primary_strategy": cfg.primary_strategy_id,
        "paper_first": bool(cfg.paper_trading_required),
        "max_position_usdt": cfg.max_position_usdt,
        "max_simultaneous_positions": cfg.max_simultaneous_positions,
        "strong_signal_min": cfg.min_strong_signal_score,
        "live_gated": True,
        "evaluate": ["expectancy", "profit_factor", "max_drawdown", "fee_net"],
        "no_profitability_promise": True,
    }
