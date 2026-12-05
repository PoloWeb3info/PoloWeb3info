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
    min_edge_bps: float = 18.0  # smaller-but-real: consensus trades
    buy_score: float = 0.48
    sell_score: float = -0.40
    bounce_buy_score: float = 0.35  # after dump cooloff
    position_frac: float = 0.35  # smaller size = survive fees better
    max_position_frac: float = 0.55
    take_profit_bps: float = 28.0  # modest TP above ~20bps RT fees
    stop_loss_bps: float = 40.0
    cooloff_sec: float = 50.0
    dump_cooloff_sec: float = 70.0
    vol_brake_sigma: float = 0.0035
    bybit_lead_bps: float = 10.0
    bybit_ret_bps: float = 12.0
    venue_basis_bps: float = 6.0
    venue_ret_bps: float = 8.0
    min_venue_agree: int = 2  # ≥2 of Bybit/MEXC/OKX/Coinbase must agree
    bounce_arm_sec: float = 180.0  # after flat-dump, watch for rebound buy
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
    bounce_armed_until: float = 0.0
    signals: dict[str, float] = field(default_factory=dict)
    venue_mids: dict[str, float] = field(default_factory=dict)
    venue_last: dict[str, float] = field(default_factory=dict)
    venue_ret: dict[str, float] = field(default_factory=dict)
    venue_votes_buy: int = 0
    venue_votes_sell: int = 0
    venue_consensus_ret: float = 0.0
    venue_consensus_basis: float = 0.0
    venues_ok: int = 0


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


def update_multi_venue(
    state: MomentumState,
    *,
    binance_mid: float,
    venue_mids: dict[str, float],
    cfg: MomentumConfig,
) -> None:
    """Update per-venue EWMA returns + buy/sell votes (consensus filter)."""
    state.venue_mids = dict(venue_mids or {})
    state.venues_ok = len(state.venue_mids)
    if "bybit" in state.venue_mids:
        update_bybit(state, binance_mid, state.venue_mids["bybit"])
    votes_buy = votes_sell = 0
    rets: list[float] = []
    bases: list[float] = []
    for name, mid in state.venue_mids.items():
        if mid <= 0 or binance_mid <= 0:
            continue
        last = state.venue_last.get(name)
        if last and last > 0:
            r = (mid - last) / last * 10_000
            if abs(r) >= 0.5:
                prev = state.venue_ret.get(name, 0.0)
                state.venue_ret[name] = 0.65 * prev + 0.35 * r
        state.venue_last[name] = mid
        ret = float(state.venue_ret.get(name, 0.0))
        basis = (mid - binance_mid) / binance_mid * 10_000
        rets.append(ret)
        bases.append(basis)
        if ret >= cfg.venue_ret_bps * 0.5 or basis >= cfg.venue_basis_bps:
            votes_buy += 1
        if ret <= -cfg.venue_ret_bps * 0.5 or basis <= -cfg.venue_basis_bps:
            votes_sell += 1
    state.venue_votes_buy = votes_buy
    state.venue_votes_sell = votes_sell
    state.venue_consensus_ret = sum(rets) / len(rets) if rets else 0.0
    state.venue_consensus_basis = sum(bases) / len(bases) if bases else 0.0


def fuse_score(
    state: MomentumState,
    *,
    flow: float,
    imbalance: float,
    trend_bps: float,
    cfg: MomentumConfig,
) -> float:
    """Blend multi-venue consensus + tape + book + local trend → [-1, 1]."""
    state.flow = flow
    state.trend_bps = trend_bps
    bybit_basis_n = max(-1.0, min(1.0, state.bybit_basis_bps / max(cfg.bybit_lead_bps, 1.0)))
    bybit_ret_n = max(-1.0, min(1.0, state.bybit_ret_bps / max(cfg.bybit_ret_bps, 1.0)))
    cons_ret_n = max(
        -1.0, min(1.0, state.venue_consensus_ret / max(cfg.venue_ret_bps, 1.0))
    )
    cons_basis_n = max(
        -1.0, min(1.0, state.venue_consensus_basis / max(cfg.venue_basis_bps, 1.0))
    )
    vote_n = 0.0
    if state.venues_ok > 0:
        vote_n = (state.venue_votes_buy - state.venue_votes_sell) / max(
            state.venues_ok, 1
        )
    trend_n = max(-1.0, min(1.0, trend_bps / 20.0))
    flow_n = max(-1.0, min(1.0, flow))
    imb_n = max(-1.0, min(1.0, imbalance))
    # Research: venue consensus outweighs single-lead noise
    score = (
        0.22 * cons_ret_n
        + 0.18 * cons_basis_n
        + 0.15 * vote_n
        + 0.12 * bybit_ret_n
        + 0.08 * bybit_basis_n
        + 0.15 * flow_n
        + 0.06 * imb_n
        + 0.04 * trend_n
    )
    state.last_score = max(-1.0, min(1.0, score))
    state.signals = {
        "cons_ret_n": cons_ret_n,
        "cons_basis_n": cons_basis_n,
        "vote_n": vote_n,
        "votes_buy": float(state.venue_votes_buy),
        "votes_sell": float(state.venue_votes_sell),
        "venues_ok": float(state.venues_ok),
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

    agree = max(1, int(cfg.min_venue_agree))

    if long and state.entry_px > 0:
        pnl_bps = (mid - state.entry_px) / state.entry_px * 10_000
        if pnl_bps >= cfg.take_profit_bps:
            return "sell", f"take_profit_{pnl_bps:.0f}bps", inventory
        if pnl_bps <= -cfg.stop_loss_bps:
            return "sell", f"stop_loss_{pnl_bps:.0f}bps", inventory
        # Dump exit: score OR multi-venue sell votes (safer than single Bybit)
        if score <= cfg.sell_score and state.venue_votes_sell >= max(1, agree - 1):
            return "sell", f"dump_exit_score_{score:.2f}_v{state.venue_votes_sell}", inventory
        if state.venue_votes_sell >= agree and score < 0:
            return "sell", f"dump_venue_votes_{state.venue_votes_sell}", inventory

    if long:
        return "hold", "hold_long", 0.0

    # Flat + multi-venue dump → arm bounce window (how we trade downs when flat)
    if state.venue_votes_sell >= agree:
        state.bounce_armed_until = max(
            state.bounce_armed_until, now + cfg.bounce_arm_sec
        )
        return "hold", f"dump_watch_arm_v{state.venue_votes_sell}", 0.0

    bounce_armed = now < state.bounce_armed_until or now < state.dump_cooloff_until
    need_votes = max(1, agree - 1) if bounce_armed else agree

    # Rebound after dump: sell votes gone, score recovering, ≥1–2 buy votes
    if bounce_armed and state.venue_votes_sell == 0:
        if score >= cfg.bounce_buy_score and state.venue_votes_buy >= need_votes:
            size = _buy_size(quote_free, equity, mid, cfg)
            if size > 0:
                return "buy", f"bounce_buy_{score:.2f}_v{state.venue_votes_buy}", size
        if score < cfg.bounce_buy_score:
            return "hold", f"bounce_wait_score_{score:.2f}", 0.0

    # Fresh pump — full consensus
    if state.venues_ok >= 2 and state.venue_votes_buy < need_votes:
        return "hold", f"wait_venue_votes_{state.venue_votes_buy}/{need_votes}", 0.0

    if score >= cfg.buy_score and state.venue_votes_buy >= need_votes:
        if abs(score) * 50.0 < fee_rt_bps + cfg.min_edge_bps * 0.2:
            return "hold", "edge_too_thin", 0.0
        size = _buy_size(quote_free, equity, mid, cfg)
        if size > 0:
            tag = "bounce" if bounce_armed else "pump_consensus"
            return "buy", f"{tag}_{score:.2f}_v{state.venue_votes_buy}", size

    return "hold", f"wait_score_{score:.2f}_v{state.venue_votes_buy}", 0.0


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
        "style": "multi_venue_consensus_ioc",
        "score": state.last_score,
        "signals": state.signals,
        "regime": state.regime,
        "trend_bps": state.trend_bps,
        "flow": state.flow,
        "sigma": state.sigma,
        "bybit_mid": state.bybit_mid,
        "bybit_basis_bps": state.bybit_basis_bps,
        "bybit_ret_bps": state.bybit_ret_bps,
        "venue_mids": state.venue_mids,
        "venues_ok": state.venues_ok,
        "venue_votes_buy": state.venue_votes_buy,
        "venue_votes_sell": state.venue_votes_sell,
        "venue_consensus_ret": state.venue_consensus_ret,
        "venue_consensus_basis": state.venue_consensus_basis,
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
        "bounce_armed_until": state.bounce_armed_until,
        "take_profit_bps": cfg.take_profit_bps,
        "stop_loss_bps": cfg.stop_loss_bps,
        "min_venue_agree": cfg.min_venue_agree,
        "note": (
            "Multi-venue consensus IOC (Bybit+MEXC+OKX+Coinbase): ≥2 venues must "
            "agree before buy; dump/TP/SL sell. Smaller size/TP — reliability over "
            "ms lead-lag (not tradeable on public API)."
        ),
    }
