"""Directional momentum scalp (spot long-only).

User ask: profit on pump AND dump by following Bybit + book + tape, then
market (IOC) buy/sell — not passive fee-floor MM.

Spot cannot short. Both-way PnL works as:
  PUMP → IOC buy → TP / trail sell
  DUMP while long → IOC sell early (avoid bigger loss / bank relative)
  After dump → wait → buy dip on bounce signal → sell into next pump

Taker fee ~0.1% each side → need clear edge before firing.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal

Action = Literal["buy", "sell", "hold"]


@dataclass
class MomentumConfig:
    maker_fee: float = 0.001  # used as fee estimate; taker often same tier
    taker_fee: float = 0.001
    min_edge_bps: float = 25.0  # min expected move vs round-trip fees
    buy_score: float = 0.55
    sell_score: float = -0.45
    bounce_buy_score: float = 0.40  # after dump cooloff
    position_frac: float = 0.45  # fraction of free quote per entry
    max_position_frac: float = 0.70  # of equity in base
    take_profit_bps: float = 35.0  # after 2× fee (~20) need ~15 net
    stop_loss_bps: float = 45.0
    cooloff_sec: float = 45.0
    dump_cooloff_sec: float = 60.0
    vol_brake_sigma: float = 0.0035
    bybit_lead_bps: float = 10.0
    bybit_ret_bps: float = 12.0
    tick_size: float = 0.00001
    min_notional: float = 6.0


@dataclass
class MomentumState:
    entry_px: float = 0.0
    entry_ts: float = 0.0
    inv_base: float = 0.0
    cooloff_until: float = 0.0
    last_action: str = ""
    last_reason: str = ""
    last_score: float = 0.0
    trades: int = 0
    wins: int = 0
    realized_pnl: float = 0.0
    bybit_mid: float | None = None
    bybit_basis_bps: float = 0.0
    bybit_ret_bps: float = 0.0
    bybit_last_mid: float | None = None
    flow: float = 0.0
    trend_bps: float = 0.0
    regime: str = "range"
    sigma: float = 0.0005
    last_mid: float | None = None
    dump_cooloff_until: float = 0.0
    signals: dict[str, float] = field(default_factory=dict)


def update_vol(state: MomentumState, mid: float, alpha: float = 0.12) -> None:
    if mid <= 0:
        return
    if state.last_mid and state.last_mid > 0:
        import math

        ret = abs(math.log(mid / state.last_mid))
        state.sigma = max(0.0001, (1 - alpha) * state.sigma + alpha * ret)
    state.last_mid = mid


def update_bybit(state: MomentumState, binance_mid: float, bybit_mid: float | None) -> None:
    state.bybit_basis_bps = 0.0
    if not bybit_mid or bybit_mid <= 0 or binance_mid <= 0:
        state.bybit_mid = bybit_mid
        return
    state.bybit_mid = bybit_mid
    state.bybit_basis_bps = (bybit_mid - binance_mid) / binance_mid * 10_000
    if state.bybit_last_mid and state.bybit_last_mid > 0:
        ret = (bybit_mid - state.bybit_last_mid) / state.bybit_last_mid * 10_000
        if abs(ret) >= 0.5:
            state.bybit_ret_bps = 0.65 * state.bybit_ret_bps + 0.35 * ret
    state.bybit_last_mid = bybit_mid


def fuse_score(
    state: MomentumState,
    *,
    flow: float,
    imbalance: float,
    trend_bps: float,
    cfg: MomentumConfig,
) -> float:
    """Blend Bybit lead + tape + book + local trend → [-1, 1]."""
    state.flow = flow
    state.trend_bps = trend_bps
    bybit_basis_n = max(-1.0, min(1.0, state.bybit_basis_bps / max(cfg.bybit_lead_bps, 1.0)))
    bybit_ret_n = max(-1.0, min(1.0, state.bybit_ret_bps / max(cfg.bybit_ret_bps, 1.0)))
    trend_n = max(-1.0, min(1.0, trend_bps / 20.0))
    flow_n = max(-1.0, min(1.0, flow))
    imb_n = max(-1.0, min(1.0, imbalance))
    score = (
        0.30 * bybit_ret_n
        + 0.25 * bybit_basis_n
        + 0.25 * flow_n
        + 0.12 * imb_n
        + 0.08 * trend_n
    )
    state.last_score = max(-1.0, min(1.0, score))
    state.signals = {
        "bybit_basis_n": bybit_basis_n,
        "bybit_ret_n": bybit_ret_n,
        "flow_n": flow_n,
        "imb_n": imb_n,
        "trend_n": trend_n,
        "score": state.last_score,
    }
    if trend_bps > 8:
        state.regime = "bull"
    elif trend_bps < -8:
        state.regime = "bear"
    else:
        state.regime = "range"
    return state.last_score


def decide(
    state: MomentumState,
    *,
    mid: float,
    inventory: float,
    quote_free: float,
    equity: float,
    cfg: MomentumConfig,
    score: float,
) -> tuple[Action, str, float]:
    """Return (action, reason, size_base)."""
    now = time.time()
    state.inv_base = inventory
    fee_rt_bps = (cfg.taker_fee * 2.0) * 10_000  # ~20 bps

    if mid <= 0:
        return "hold", "bad_mid", 0.0
    if state.sigma >= cfg.vol_brake_sigma:
        return "hold", "vol_brake", 0.0
    if now < state.cooloff_until:
        return "hold", "cooloff", 0.0

    inv_notional = inventory * mid
    long = inv_notional >= cfg.min_notional

    if long and state.entry_px > 0:
        pnl_bps = (mid - state.entry_px) / state.entry_px * 10_000
        if pnl_bps >= cfg.take_profit_bps:
            return "sell", f"take_profit_{pnl_bps:.0f}bps", inventory
        if pnl_bps <= -cfg.stop_loss_bps:
            return "sell", f"stop_loss_{pnl_bps:.0f}bps", inventory
        # Dump signal while long → exit early (profit-on-down path vs holding)
        if score <= cfg.sell_score:
            return "sell", f"dump_exit_score_{score:.2f}", inventory

    if long:
        return "hold", "hold_long", 0.0

    # Flat — look for entries
    if now < state.dump_cooloff_until:
        # After a dump exit, only bounce buys
        if score >= cfg.bounce_buy_score and score > 0:
            size = _buy_size(quote_free, equity, mid, cfg)
            if size > 0:
                return "buy", f"bounce_buy_{score:.2f}", size
        return "hold", "dump_cooloff", 0.0

    if score >= cfg.buy_score:
        # Need expected edge > fees
        if abs(score) * 40.0 < fee_rt_bps + cfg.min_edge_bps * 0.25:
            return "hold", "edge_too_thin", 0.0
        size = _buy_size(quote_free, equity, mid, cfg)
        if size > 0:
            return "buy", f"pump_buy_{score:.2f}", size

    return "hold", f"wait_score_{score:.2f}", 0.0


def _buy_size(quote_free: float, equity: float, mid: float, cfg: MomentumConfig) -> float:
    if mid <= 0 or quote_free < cfg.min_notional:
        return 0.0
    budget = min(quote_free * cfg.position_frac, equity * cfg.max_position_frac)
    if budget < cfg.min_notional:
        return 0.0
    return budget / mid


def note_momentum_fill(
    state: MomentumState,
    *,
    side: str,
    price: float,
    amount: float,
    cfg: MomentumConfig,
) -> None:
    now = time.time()
    side_l = side.lower()
    px = float(price)
    amt = float(amount)
    if amt <= 0 or px <= 0:
        return
    state.trades += 1
    state.cooloff_until = now + cfg.cooloff_sec
    if side_l == "buy":
        new_inv = state.inv_base + amt
        if new_inv > 0:
            if state.inv_base > 0 and state.entry_px > 0:
                state.entry_px = (state.entry_px * state.inv_base + px * amt) / new_inv
            else:
                state.entry_px = px
        state.inv_base = new_inv
        state.entry_ts = now
        state.last_action = "buy"
    elif side_l == "sell":
        if state.entry_px > 0:
            pnl = (px - state.entry_px) * amt
            state.realized_pnl += pnl
            if px > state.entry_px * (1 + 1e-12):
                state.wins += 1
            # Dump-ish exit → bounce cooloff
            if px < state.entry_px:
                state.dump_cooloff_until = now + cfg.dump_cooloff_sec
        state.inv_base = max(0.0, state.inv_base - amt)
        if state.inv_base * px < cfg.min_notional:
            state.inv_base = 0.0
            state.entry_px = 0.0
            state.entry_ts = 0.0
        state.last_action = "sell"


def momentum_status(state: MomentumState, cfg: MomentumConfig, mid: float, inventory: float) -> dict[str, Any]:
    u = 0.0
    if state.entry_px > 0 and mid > 0 and inventory * mid >= cfg.min_notional:
        u = (mid - state.entry_px) / state.entry_px * 10_000
    return {
        "enabled": True,
        "style": "momentum_scalp_ioc",
        "score": state.last_score,
        "signals": state.signals,
        "regime": state.regime,
        "trend_bps": state.trend_bps,
        "flow": state.flow,
        "sigma": state.sigma,
        "bybit_mid": state.bybit_mid,
        "bybit_basis_bps": state.bybit_basis_bps,
        "bybit_ret_bps": state.bybit_ret_bps,
        "entry_px": state.entry_px,
        "unrealized_bps": u,
        "inventory": inventory,
        "trades": state.trades,
        "wins": state.wins,
        "realized_pnl": state.realized_pnl,
        "last_action": state.last_action,
        "last_reason": state.last_reason,
        "cooloff_until": state.cooloff_until,
        "dump_cooloff_until": state.dump_cooloff_until,
        "take_profit_bps": cfg.take_profit_bps,
        "stop_loss_bps": cfg.stop_loss_bps,
        "note": (
            "Directional IOC scalp: fuse Bybit+tape+book → market buy on pump, "
            "market sell on dump/TP/SL; bounce re-entry after dump. Spot long-only."
        ),
    }
