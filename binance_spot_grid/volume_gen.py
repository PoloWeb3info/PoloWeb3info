"""Tight-spread fee-only volume helper (opt-in).

When live book spread ≤ max_spread_pct (default 0.001%) AND the same
configured size is available on both best bid and best ask, place a
near-simultaneous round-trip: buy the ask then sell the bid (or sell then
buy if already long), targeting ~10–20ms between legs.

Intent: capture **trading-fee volume** with negligible spread cost at a
micro-spread — not to self-match limit orders against this account.

Residual risk (documented in UI/status):
  - Partial fills / one-sided fill if the book moves between legs
  - Latency > target on live venues
  - Tiny residual spread loss even when ≤ 0.001%
  - Abusive volume generation can violate exchange ToS — opt-in required

Paper simulates both legs instantly from the snapshot book.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

from .exchange import Exchange, Order

logger = logging.getLogger(__name__)


@dataclass
class VolumeGenConfig:
    enabled: bool = False
    max_spread_pct: float = 0.001  # percent, not fraction
    min_interval_sec: float = 15.0
    order_size: float = 0.0001
    # Estimated taker fee for paper PnL / reporting (Binance spot ~0.1%)
    fee_rate: float = 0.001
    # Prefer buy→sell (needs quote). If base already ≥ size, sell→buy first.
    prefer_buy_first: bool = True


@dataclass
class VolumeGenState:
    last_trade_at: float = 0.0
    last_side: str | None = None  # last completed round-trip start side
    trades: int = 0  # individual fills
    round_trips: int = 0
    volume_base: float = 0.0
    volume_quote: float = 0.0
    fees_paid: float = 0.0
    skipped_wide: int = 0
    skipped_rate: int = 0
    skipped_liquidity: int = 0
    partial_or_stuck: int = 0
    last_skip_reason: str = ""
    last_spread_pct: float | None = None
    last_latency_ms: float | None = None
    last_bid_qty: float | None = None
    last_ask_qty: float | None = None


def _top_qty(levels: list[Any] | None) -> float:
    if not levels:
        return 0.0
    row = levels[0]
    if isinstance(row, dict):
        try:
            return float(row.get("qty") or 0)
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def liquidity_ok(book: dict[str, Any], size: float) -> tuple[bool, float, float, str]:
    """Same size available on best bid AND best ask."""
    bid_qty = _top_qty(book.get("bids"))
    ask_qty = _top_qty(book.get("asks"))
    if bid_qty < size and ask_qty < size:
        return False, bid_qty, ask_qty, f"both sides thin (bid={bid_qty}, ask={ask_qty} < {size})"
    if bid_qty < size:
        return False, bid_qty, ask_qty, f"best bid qty {bid_qty} < {size}"
    if ask_qty < size:
        return False, bid_qty, ask_qty, f"best ask qty {ask_qty} < {size}"
    return True, bid_qty, ask_qty, ""


def evaluate_and_trade(
    *,
    exchange: Exchange,
    symbol: str,
    book: dict[str, Any],
    cfg: VolumeGenConfig,
    state: VolumeGenState,
    refresh_book: Any | None = None,
) -> list[Order]:
    """Fee-only round-trip when spread + both-side liquidity allow. Else [].

    refresh_book: optional callable () -> book for a mid-flight re-check before leg 2.
    """
    now = time.time()
    sp = book.get("spread_pct")
    state.last_spread_pct = float(sp) if sp is not None else None
    state.last_bid_qty = _top_qty(book.get("bids"))
    state.last_ask_qty = _top_qty(book.get("asks"))

    if sp is None:
        state.last_skip_reason = "no_book"
        return []
    if float(sp) > cfg.max_spread_pct:
        state.skipped_wide += 1
        state.last_skip_reason = f"spread {float(sp):.6f}% > {cfg.max_spread_pct}%"
        return []
    if state.last_trade_at and (now - state.last_trade_at) < cfg.min_interval_sec:
        state.skipped_rate += 1
        state.last_skip_reason = "rate_limit"
        return []

    ok_liq, bid_qty, ask_qty, liq_reason = liquidity_ok(book, cfg.order_size)
    state.last_bid_qty = bid_qty
    state.last_ask_qty = ask_qty
    if not ok_liq:
        state.skipped_liquidity += 1
        state.last_skip_reason = liq_reason
        return []

    best_bid = book.get("best_bid")
    best_ask = book.get("best_ask")
    if best_bid is None or best_ask is None:
        state.last_skip_reason = "no_top_of_book"
        return []
    bid_px = float(best_bid)
    ask_px = float(best_ask)

    bal = exchange.fetch_balance()
    buy_cost = cfg.order_size * ask_px * (1.0 + cfg.fee_rate)
    # Prefer buy→sell when we have quote; sell→buy if already long enough
    buy_first = cfg.prefer_buy_first
    if bal["base"] >= cfg.order_size and bal["quote"] < buy_cost:
        buy_first = False
    if buy_first and bal["quote"] < buy_cost:
        state.last_skip_reason = "insufficient_quote_for_round_trip"
        return []
    if not buy_first and bal["base"] < cfg.order_size:
        state.last_skip_reason = "insufficient_base_for_round_trip"
        return []

    t0 = time.perf_counter()
    orders: list[Order] = []

    try:
        if buy_first:
            buy = exchange.create_taker_order(symbol, "buy", cfg.order_size, ask_px)
            orders.append(buy)
            filled = float(buy.filled or 0)
            if filled <= 0:
                state.partial_or_stuck += 1
                state.last_skip_reason = "buy_unfilled"
                state.last_trade_at = time.time()
                return orders

            # Optional mid-flight book refresh — skip second leg if spread/liquidity broken
            if refresh_book is not None:
                try:
                    book2 = refresh_book()
                    sp2 = book2.get("spread_pct")
                    state.last_spread_pct = float(sp2) if sp2 is not None else state.last_spread_pct
                    if sp2 is not None and float(sp2) > cfg.max_spread_pct:
                        state.partial_or_stuck += 1
                        state.last_skip_reason = "spread_widened_after_buy"
                        state.last_trade_at = time.time()
                        state.trades += 1
                        state.volume_base += filled
                        state.volume_quote += filled * ask_px
                        state.fees_paid += filled * ask_px * cfg.fee_rate
                        state.last_latency_ms = (time.perf_counter() - t0) * 1000.0
                        return orders
                    ok2, _, _, reason2 = liquidity_ok(book2, filled)
                    if not ok2:
                        state.partial_or_stuck += 1
                        state.last_skip_reason = f"post_buy_liq:{reason2}"
                        state.last_trade_at = time.time()
                        state.trades += 1
                        state.volume_base += filled
                        state.volume_quote += filled * ask_px
                        state.fees_paid += filled * ask_px * cfg.fee_rate
                        state.last_latency_ms = (time.perf_counter() - t0) * 1000.0
                        return orders
                    if book2.get("best_bid") is not None:
                        bid_px = float(book2["best_bid"])
                except Exception as exc:
                    logger.warning("mid-flight book refresh failed: %s — continuing sell", exc)

            sell = exchange.create_taker_order(symbol, "sell", filled, bid_px)
            orders.append(sell)
            sell_filled = float(sell.filled or 0)
            if sell_filled + 1e-12 < filled:
                state.partial_or_stuck += 1
                state.last_skip_reason = "sell_partial_after_buy"
            state.last_side = "buy"
            # accounting
            state.trades += 2 if sell_filled > 0 else 1
            state.volume_base += filled + sell_filled
            state.volume_quote += filled * ask_px + sell_filled * bid_px
            state.fees_paid += filled * ask_px * cfg.fee_rate + sell_filled * bid_px * cfg.fee_rate
            if sell_filled > 0:
                state.round_trips += 1
                state.last_skip_reason = ""
        else:
            sell = exchange.create_taker_order(symbol, "sell", cfg.order_size, bid_px)
            orders.append(sell)
            filled = float(sell.filled or 0)
            if filled <= 0:
                state.partial_or_stuck += 1
                state.last_skip_reason = "sell_unfilled"
                state.last_trade_at = time.time()
                return orders

            if refresh_book is not None:
                try:
                    book2 = refresh_book()
                    sp2 = book2.get("spread_pct")
                    if sp2 is not None and float(sp2) > cfg.max_spread_pct:
                        state.partial_or_stuck += 1
                        state.last_skip_reason = "spread_widened_after_sell"
                        state.last_trade_at = time.time()
                        state.trades += 1
                        state.volume_base += filled
                        state.volume_quote += filled * bid_px
                        state.fees_paid += filled * bid_px * cfg.fee_rate
                        state.last_latency_ms = (time.perf_counter() - t0) * 1000.0
                        return orders
                    if book2.get("best_ask") is not None:
                        ask_px = float(book2["best_ask"])
                except Exception as exc:
                    logger.warning("mid-flight book refresh failed: %s — continuing buy", exc)

            buy = exchange.create_taker_order(symbol, "buy", filled, ask_px)
            orders.append(buy)
            buy_filled = float(buy.filled or 0)
            if buy_filled + 1e-12 < filled:
                state.partial_or_stuck += 1
                state.last_skip_reason = "buy_partial_after_sell"
            state.last_side = "sell"
            state.trades += 2 if buy_filled > 0 else 1
            state.volume_base += filled + buy_filled
            state.volume_quote += filled * bid_px + buy_filled * ask_px
            state.fees_paid += filled * bid_px * cfg.fee_rate + buy_filled * ask_px * cfg.fee_rate
            if buy_filled > 0:
                state.round_trips += 1
                state.last_skip_reason = ""
    except Exception as exc:
        state.partial_or_stuck += 1
        state.last_skip_reason = f"round_trip_error:{exc}"
        logger.exception("volume_gen round-trip failed")
        state.last_trade_at = time.time()
        state.last_latency_ms = (time.perf_counter() - t0) * 1000.0
        return orders

    state.last_trade_at = time.time()
    state.last_latency_ms = (time.perf_counter() - t0) * 1000.0
    logger.info(
        "volume_gen round-trip %s size=%s spread=%.6f%% latency=%.1fms bid_qty=%.6f ask_qty=%.6f",
        symbol,
        cfg.order_size,
        float(sp),
        state.last_latency_ms,
        bid_qty,
        ask_qty,
    )
    return orders
