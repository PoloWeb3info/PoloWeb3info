"""Multi-pair router — scan liquid USDT universe, trade the matching pair.

Capital protection stays identical to single-pair mode:
- full TA pipeline still requires score ≥75 + mandatory conditions
- max simultaneous positions (default 1) blocks stacking
- live orders remain gated
"""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.market_scanner import display_symbol, normalize_symbol


def rank_scanner_candidates(
    rows: list[dict[str, Any]] | None,
    *,
    min_scanner_score: float = 80.0,
    exclude_symbols: set[str] | None = None,
    require_deep: bool = False,
    max_entry_change_24h_pct: float | None = 12.0,
    max_scan_change_24h_pct: float | None = 28.0,
) -> list[dict[str, Any]]:
    """Rank filter-passing scanner rows (VBR Top 100 readiness when available)."""
    # Prefer Volume Breakout Top 100 ranking hooks when module is present.
    try:
        from spot_ta_bot.modules.volume_breakout_top100.ranking import rank_top100_candidates

        vbr = rank_top100_candidates(
            rows,
            min_score=float(min_scanner_score),
            require_deep=require_deep,
            exclude_symbols=exclude_symbols,
        )
        if vbr:
            scan_cap = float(
                max_scan_change_24h_pct
                if max_scan_change_24h_pct is not None
                else (max_entry_change_24h_pct if max_entry_change_24h_pct is not None else 28.0)
            )
            # Keep original signal_score for route floors; sort already applied by readiness.
            out = []
            for r in vbr:
                chg = float(r.get("change_24h_pct") or 0)
                # Visibility uses scan cap (wider); entry chase is enforced in rejects/Strategy C.
                if chg > scan_cap:
                    continue
                out.append(
                    {
                        "symbol": r["symbol"],
                        "symbol_raw": r["symbol_raw"],
                        "signal_score": float(r.get("signal_score") or 0),
                        "vbr_readiness_score": r.get("vbr_readiness_score"),
                        "strong_signal": r.get("strong_signal"),
                        "change_24h_pct": r.get("change_24h_pct"),
                        "quote_volume_24h": r.get("quote_volume_24h"),
                        "volume_ratio": r.get("volume_ratio"),
                        "volume_breakout": r.get("volume_breakout"),
                        "market_trend": r.get("market_trend"),
                        "ema_trend": r.get("ema_trend"),
                        "rsi": r.get("rsi"),
                        "strategy_status": r.get("strategy_status"),
                        "scan_tier": r.get("scan_tier"),
                        "primary_strategy": r.get("primary_strategy"),
                    }
                )
            return out
    except Exception:  # noqa: BLE001
        pass

    exclude = {normalize_symbol(s) for s in (exclude_symbols or set())}
    ranked: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict) or row.get("error"):
            continue
        if not row.get("passed_filters", True):
            continue
        if row.get("tradable") is False:
            continue
        raw = normalize_symbol(str(row.get("symbol_raw") or row.get("symbol") or ""))
        if not raw or not raw.endswith("USDT"):
            continue
        if raw in exclude:
            continue
        tier = str(row.get("scan_tier") or "lightweight")
        if require_deep and tier != "deep":
            continue
        score = float(row.get("signal_score") or 0)
        if score < float(min_scanner_score):
            continue
        try:
            chg = float(row.get("change_24h_pct") or 0)
        except (TypeError, ValueError):
            chg = 0.0
        scan_cap = float(
            max_scan_change_24h_pct
            if max_scan_change_24h_pct is not None
            else (max_entry_change_24h_pct if max_entry_change_24h_pct is not None else 28.0)
        )
        if chg > scan_cap:
            continue
        vol_ratio = float(row.get("volume_ratio") or 0)
        if not vol_ratio:
            try:
                vol_ratio = float(((row.get("indicators") or {}).get("values") or {}).get("volume_ratio") or 0)
            except (TypeError, ValueError, AttributeError):
                vol_ratio = 0.0
        ranked.append(
            {
                "symbol": display_symbol(raw),
                "symbol_raw": raw,
                "signal_score": score,
                "change_24h_pct": row.get("change_24h_pct"),
                "quote_volume_24h": row.get("quote_volume_24h"),
                "volume_ratio": vol_ratio,
                "volume_breakout": row.get("volume_breakout"),
                "market_trend": row.get("market_trend") or row.get("regression_trend"),
                "ema_trend": row.get("ema_trend"),
                "rsi": row.get("rsi"),
                "strategy_status": row.get("strategy_status"),
                "scan_tier": tier,
            }
        )
    # Prefer deep-scanned rows, then volume surge, then score.
    ranked.sort(
        key=lambda r: (
            0 if r.get("scan_tier") == "deep" else 1,
            -float(r.get("volume_ratio") or 0),
            -float(r["signal_score"]),
            -float(r.get("quote_volume_24h") or 0),
        )
    )
    return ranked


def select_cycle_symbol(
    *,
    primary_symbol: str,
    scanner_rows: list[dict[str, Any]] | None,
    open_position_symbol: str | None,
    multi_pair_enabled: bool = True,
    min_scanner_score: float = 80.0,
    max_candidates: int = 20,
    cycle_index: int = 0,
    rotate_top_n: int = 3,
    cooldown_symbols: set[str] | None = None,
    open_position_symbols: list[str] | None = None,
    max_open_positions: int = 6,
    pending_entry_symbols: list[str] | None = None,
    max_entry_change_24h_pct: float = 12.0,
    max_scan_change_24h_pct: float = 28.0,
) -> dict[str, Any]:
    """Pick which pair gets the full TA + trade pipeline this cycle.

    Rules:
    0. Prefer symbols with resting/partial live entry orders (fill + protect).
    1. With open positions: mostly hunt new while under max (manage opens every 5th).
       At max capacity, rotate among open positions (exits/SL-TP) but still publish
       deep-scan signal watchlist so other pairs stay analyzed for readiness.
    2. Else rotate through top *deep* scanner candidates (volume-surge first).
    3. Else fall back to configured primary symbol.
    """
    primary = display_symbol(normalize_symbol(primary_symbol) or "BTCUSDT")
    primary_raw = normalize_symbol(primary)
    cool = {normalize_symbol(s) for s in (cooldown_symbols or set())}
    open_list: list[str] = []
    for s in list(open_position_symbols or []):
        disp = display_symbol(normalize_symbol(s))
        if disp and disp not in open_list:
            open_list.append(disp)
    if open_position_symbol and not open_list:
        open_list = [display_symbol(normalize_symbol(open_position_symbol))]
    open_raw = {normalize_symbol(s) for s in open_list}
    max_open = max(1, int(max_open_positions or 6))
    at_capacity = len(open_list) >= max_open
    pump_cap = float(max_entry_change_24h_pct)
    scan_cap = float(max_scan_change_24h_pct)
    route_floor = max(80.0, float(min_scanner_score or 80.0))

    def _candidates(*, require_deep: bool, exclude: set[str] | None = None, min_score: float | None = None):
        return rank_scanner_candidates(
            scanner_rows,
            min_scanner_score=float(route_floor if min_score is None else max(80.0, float(min_score))),
            exclude_symbols=exclude,
            require_deep=require_deep,
            max_entry_change_24h_pct=pump_cap,
            max_scan_change_24h_pct=scan_cap,
        )[: max(1, int(max_candidates))]

    # Deep-scan watchlist still uses route floor (no soft 60 dump of bad coins into UI).
    signal_watch = _candidates(require_deep=True, min_score=route_floor)

    pending_list: list[str] = []
    for s in list(pending_entry_symbols or []):
        disp = display_symbol(normalize_symbol(s))
        if disp and disp not in pending_list:
            pending_list.append(disp)
    if pending_list:
        pick = pending_list[int(cycle_index) % len(pending_list)]
        return {
            "ok": True,
            "enabled": bool(multi_pair_enabled),
            "active_symbol": pick,
            "primary_symbol": primary,
            "reason": "pending_entry_management",
            "candidates": signal_watch,
            "signal_watch": signal_watch,
            "selected_from": "pending_entry",
            "pending_entry_symbols": pending_list,
            "open_positions": open_list,
            "max_open_positions": max_open,
            "at_capacity": at_capacity,
            "capacity_remaining": max(0, max_open - len(open_list)),
        }

    # At capacity → manage open books. Under capacity → hunt most cycles
    # (manage opens every 5th cycle so exits still get full pipeline attention).
    if open_list and (at_capacity or (int(cycle_index) % 5 == 0)):
        pick = open_list[int(cycle_index) % len(open_list)]
        return {
            "ok": True,
            "enabled": bool(multi_pair_enabled),
            "active_symbol": pick,
            "primary_symbol": primary,
            "reason": "open_position_management",
            "candidates": signal_watch,
            "signal_watch": signal_watch,
            "selected_from": "open_position",
            "open_positions": open_list,
            "max_open_positions": max_open,
            "at_capacity": at_capacity,
            "capacity_remaining": max(0, max_open - len(open_list)),
            "note": (
                "at_capacity_manage_opens"
                if at_capacity
                else "periodic_open_management_tick"
            ),
        }

    # Exclude already-open symbols from hunt so we can fill up to max concurrently.
    cool |= open_raw

    if not multi_pair_enabled:
        return {
            "ok": True,
            "enabled": False,
            "active_symbol": primary,
            "primary_symbol": primary,
            "reason": "multi_pair_disabled",
            "candidates": [],
            "signal_watch": signal_watch,
            "selected_from": "primary",
        }

    # New entries: deep-scanned only (full indicator/regression), not ticker pumps.
    candidates = _candidates(require_deep=True, exclude=cool)
    if not candidates and cool:
        candidates = _candidates(require_deep=True)
    if not candidates:
        # Fallback: allow lightweight only if no deep rows exist yet.
        candidates = _candidates(require_deep=False, exclude=cool, min_score=float(min_scanner_score))

    capacity = {
        "open_positions": open_list,
        "max_open_positions": max_open,
        "at_capacity": at_capacity,
        "capacity_remaining": max(0, max_open - len(open_list)),
        "signal_watch": signal_watch,
    }

    if candidates:
        hunt_n = max(1, min(int(rotate_top_n), len(candidates)))
        hunt = candidates[:hunt_n]
        idx = int(cycle_index) % len(hunt)
        pick = hunt[idx]
        return {
            "ok": True,
            "enabled": True,
            "active_symbol": pick["symbol"],
            "primary_symbol": primary,
            "reason": "rotated_scanner_hunt" if hunt_n > 1 else "best_scanner_match",
            "candidates": candidates,
            "selected_from": "scanner_rotate",
            "selected_score": pick["signal_score"],
            "rotate_index": idx,
            "rotate_top_n": hunt_n,
            **capacity,
        }

    # Soft rotate (min_score=0) removed — it was flooding the hunt with bad coins.

    return {
        "ok": True,
        "enabled": True,
        "active_symbol": primary,
        "primary_symbol": primary,
        "reason": "primary_fallback_empty_scanner",
        "candidates": [],
        "selected_from": "primary",
        **capacity,
    }
