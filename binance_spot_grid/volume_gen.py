"""Tight-spread volume helper (opt-in).

Places at most ONE small taker order per cycle when the live book spread
is ≤ max_spread_pct (default 0.001%). Never places buy+sell as a pair that
could self-match. Alternate mode sells only after a prior buy created
inventory (or buys after a sell), with a min interval rate limit.

WARNING: Aggressive volume generation can violate exchange ToS if abused
(e.g. deceptive wash-looking activity). This helper is a single-sided
taker into an already-tight book — user must opt in explicitly.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Literal

from .exchange import Exchange, Order

logger = logging.getLogger(__name__)

SideMode = Literal["buy", "sell", "alternate"]


@dataclass
class VolumeGenConfig:
    enabled: bool = False
    max_spread_pct: float = 0.001  # percent, not fraction
    min_interval_sec: float = 15.0
    side_mode: SideMode = "alternate"
    order_size: float = 0.0001
    # Estimated taker fee for paper PnL / reporting (Binance spot ~0.1%)
    fee_rate: float = 0.001


@dataclass
class VolumeGenState:
    last_trade_at: float = 0.0
    last_side: str | None = None
    trades: int = 0
    volume_base: float = 0.0
    volume_quote: float = 0.0
    fees_paid: float = 0.0
    skipped_wide: int = 0
    skipped_rate: int = 0
    last_skip_reason: str = ""
    last_spread_pct: float | None = None


def next_side(state: VolumeGenState, mode: SideMode, base_balance: float, order_size: float) -> str | None:
    """Pick one side only — never both. Alternate needs inventory for sells."""
    if mode == "buy":
        return "buy"
    if mode == "sell":
        return "sell" if base_balance >= order_size else None
    # alternate
    if state.last_side is None or state.last_side == "sell":
        return "buy"
    if base_balance >= order_size:
        return "sell"
    return "buy"  # flat → buy to rebuild inventory


def evaluate_and_trade(
    *,
    exchange: Exchange,
    symbol: str,
    book: dict[str, Any],
    cfg: VolumeGenConfig,
    state: VolumeGenState,
) -> Order | None:
    """If spread ≤ limit and rate-limit ok, place one small taker. Else skip."""
    now = time.time()
    sp = book.get("spread_pct")
    state.last_spread_pct = float(sp) if sp is not None else None

    if sp is None:
        state.last_skip_reason = "no_book"
        return None
    if float(sp) > cfg.max_spread_pct:
        state.skipped_wide += 1
        state.last_skip_reason = f"spread {float(sp):.6f}% > {cfg.max_spread_pct}%"
        return None
    if state.last_trade_at and (now - state.last_trade_at) < cfg.min_interval_sec:
        state.skipped_rate += 1
        state.last_skip_reason = "rate_limit"
        return None

    bal = exchange.fetch_balance()
    side = next_side(state, cfg.side_mode, bal["base"], cfg.order_size)
    if side is None:
        state.last_skip_reason = "insufficient_base_for_sell"
        return None

    best_bid = book.get("best_bid")
    best_ask = book.get("best_ask")
    if best_bid is None or best_ask is None:
        state.last_skip_reason = "no_top_of_book"
        return None

    # Taker into existing liquidity — one side only
    if side == "buy":
        price = float(best_ask)
        cost = cfg.order_size * price * (1.0 + cfg.fee_rate)
        if bal["quote"] < cost:
            state.last_skip_reason = "insufficient_quote"
            return None
    else:
        price = float(best_bid)
        if bal["base"] < cfg.order_size:
            state.last_skip_reason = "insufficient_base"
            return None

    order = exchange.create_taker_order(symbol, side, cfg.order_size, price)
    state.last_trade_at = now
    state.last_side = side
    state.trades += 1
    state.volume_base += cfg.order_size
    state.volume_quote += cfg.order_size * price
    state.fees_paid += cfg.order_size * price * cfg.fee_rate
    state.last_skip_reason = ""
    logger.info(
        "volume_gen %s %s @ %.8f size=%s spread=%.6f%%",
        side,
        symbol,
        price,
        cfg.order_size,
        float(sp),
    )
    return order
