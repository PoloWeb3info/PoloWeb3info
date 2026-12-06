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
    min_scanner_score: float = 55.0,
    exclude_symbols: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Rank filter-passing scanner rows by heuristic signal_score (pre-pipeline)."""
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
        score = float(row.get("signal_score") or 0)
        if score < float(min_scanner_score):
            continue
        ranked.append(
            {
                "symbol": display_symbol(raw),
                "symbol_raw": raw,
                "signal_score": score,
                "change_24h_pct": row.get("change_24h_pct"),
                "quote_volume_24h": row.get("quote_volume_24h"),
                "market_trend": row.get("market_trend") or row.get("regression_trend"),
                "ema_trend": row.get("ema_trend"),
                "rsi": row.get("rsi"),
                "strategy_status": row.get("strategy_status"),
                "scan_tier": row.get("scan_tier") or "lightweight",
            }
        )
    # Prefer deep-scanned rows, then higher score / volume.
    ranked.sort(
        key=lambda r: (
            0 if r.get("scan_tier") == "deep" else 1,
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
    min_scanner_score: float = 55.0,
    max_candidates: int = 12,
    cycle_index: int = 0,
    rotate_top_n: int = 8,
    cooldown_symbols: set[str] | None = None,
    open_position_symbols: list[str] | None = None,
    max_open_positions: int = 4,
    pending_entry_symbols: list[str] | None = None,
) -> dict[str, Any]:
    """Pick which pair gets the full TA + trade pipeline this cycle.

    Rules:
    0. Prefer symbols with resting/partial live entry orders (fill + protect).
    1. With open positions: alternate manage-open vs hunt-new while under max.
       At max capacity, only rotate among open positions (exits/SL-TP).
    2. Else rotate through top scanner candidates so we hunt buy setups
       across many pairs (not stuck on one HOLD forever).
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
    max_open = max(1, int(max_open_positions or 4))
    at_capacity = len(open_list) >= max_open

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
            "candidates": rank_scanner_candidates(
                scanner_rows,
                min_scanner_score=min_scanner_score,
            )[: max(1, int(max_candidates))],
            "selected_from": "pending_entry",
            "pending_entry_symbols": pending_list,
            "open_positions": open_list,
            "max_open_positions": max_open,
            "at_capacity": at_capacity,
            "capacity_remaining": max(0, max_open - len(open_list)),
        }

    # At capacity → only manage open books. Under capacity → mostly hunt new,
    # with occasional open-position management ticks.
    if open_list and (at_capacity or (int(cycle_index) % 3 == 0)):
        pick = open_list[int(cycle_index) % len(open_list)]
        return {
            "ok": True,
            "enabled": bool(multi_pair_enabled),
            "active_symbol": pick,
            "primary_symbol": primary,
            "reason": "open_position_management",
            "candidates": rank_scanner_candidates(
                scanner_rows,
                min_scanner_score=min_scanner_score,
            )[: max(1, int(max_candidates))],
            "selected_from": "open_position",
            "open_positions": open_list,
            "max_open_positions": max_open,
            "at_capacity": at_capacity,
            "capacity_remaining": max(0, max_open - len(open_list)),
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
            "selected_from": "primary",
        }

    candidates = rank_scanner_candidates(
        scanner_rows,
        min_scanner_score=min_scanner_score,
        exclude_symbols=cool,
    )[: max(1, int(max_candidates))]
    # If cooldown emptied the list, ignore cooldown and use full rank.
    if not candidates and cool:
        candidates = rank_scanner_candidates(
            scanner_rows,
            min_scanner_score=min_scanner_score,
        )[: max(1, int(max_candidates))]

    capacity = {
        "open_positions": open_list,
        "max_open_positions": max_open,
        "at_capacity": at_capacity,
        "capacity_remaining": max(0, max_open - len(open_list)),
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

    soft = rank_scanner_candidates(scanner_rows, min_scanner_score=0.0)[: max(1, int(max_candidates))]
    if soft:
        hunt_n = max(1, min(int(rotate_top_n), len(soft)))
        hunt = soft[:hunt_n]
        idx = int(cycle_index) % len(hunt)
        # Keep primary in the hunt rotation when present.
        primary_rows = [r for r in soft if r["symbol_raw"] == primary_raw]
        if primary_rows and int(cycle_index) % max(2, hunt_n) == 0:
            return {
                "ok": True,
                "enabled": True,
                "active_symbol": primary,
                "primary_symbol": primary,
                "reason": "primary_in_scanner",
                "candidates": soft,
                "selected_from": "primary",
                **capacity,
            }
        pick = hunt[idx]
        return {
            "ok": True,
            "enabled": True,
            "active_symbol": pick["symbol"],
            "primary_symbol": primary,
            "reason": "scanner_soft_rotate",
            "candidates": soft,
            "selected_from": "scanner_soft",
            "selected_score": pick["signal_score"],
            "rotate_index": idx,
            **capacity,
        }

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
