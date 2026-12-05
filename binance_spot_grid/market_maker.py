"""Trend-aware fee-aware market maker (practical Avellaneda–Stoikov + regime).

Problem on thin alts (XPL): classic fee-floor bids sit ~13–50bps under mid.
In a bullish tape price never comes back → zero fills.

Regime design (user request):
  BULL  — chase touch on bids (get filled), hold more inventory, trail asks high
          (let winners run → more profit in uptrend).
  BEAR  — lose-safe: cut bids, exit inventory near touch, widen, low target.
  RANGE — classic fee-floor AS + cost-basis asks.

Safe-alpha upgrades:
  mark-out gate, quote-skip on toxicity, vol brake, time-in-inventory stop.
Bybit lead-lag: when Bybit moves first, skew/chase Binance quotes the same way
  (Bybit pump → Binance buy; Bybit dump → Binance sell) — still post-only.

Fair = microprice; reservation skewed to regime target inventory.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, Literal

Regime = Literal["bull", "bear", "range"]


@dataclass
class MMConfig:
    gamma: float = 0.15
    kappa: float = 1.5
    tau: float = 1.0
    maker_fee: float = 0.001
    min_edge: float = 0.0003
    edge_tight: float = 0.0001
    edge_wide: float = 0.0006
    vol_ewma_alpha: float = 0.08
    vol_floor: float = 0.00015
    vol_widen_mult: float = 2.5
    quote_levels: int = 3
    level_spacing_bps: float = 5.0
    order_size: float = 500.0
    size_decay: float = 0.7
    tick_size: float = 0.00001
    requote_threshold_bps: float = 6.0
    max_inventory: float = 2500.0
    skew_cap_bps: float = 35.0
    target_inventory_frac: float = 0.45  # range default
    bull_target_frac: float = 0.55  # was 0.78 — less inventory blowups
    bear_target_frac: float = 0.12  # nearly flat in downtrend
    imbalance_weight: float = 0.65
    starve_cycles: int = 12
    # Trend EMAs (in poll units; poll~5s → fast~30s, slow~2–3min)
    ema_fast_alpha: float = 0.25
    ema_slow_alpha: float = 0.06
    bull_trend_bps: float = 8.0  # fast>slow by this → bull
    bear_trend_bps: float = 8.0
    # How far under best_bid we join in bull (0 = join/improve touch)
    bull_bid_join_ticks: int = 0
    # Bull ask trail above fair (bps) — don't sell early in uptrend
    bull_ask_trail_bps: float = 25.0
    # Inventory stops vs avg_cost (soft NEVER sells below cost+fees)
    inv_soft_stop_bps: float = 25.0  # pause buys; wait for breakeven+fee exit
    inv_hard_stop_bps: float = 90.0  # crash dump only — was 55 (too itchy)
    bear_stop_bps: float = 90.0
    bull_chase_lag_bps: float = 12.0
    # Don't deploy full book in one shot (churn/fee death)
    max_quote_frac: float = 0.40
    # Below this notional, inventory is dust — clear avg_cost / ignore stops
    min_stop_notional_usdt: float = 5.0
    # --- Safe alpha ---
    safe_alpha: bool = True
    vol_brake_sigma: float = 0.0025  # pause both sides when EWMA σ spikes
    markout_pause_bps: float = 18.0  # pause side if rolling mark-out this adverse
    markout_min_fills: int = 3
    max_hold_sec: float = 900.0  # time-in-inventory soft exit
    quote_skip_toxicity: float = 0.65  # skip quoting when flow this toxic
    hard_cooloff_sec: float = 300.0  # no new buys after hard flatten
    no_average_down: bool = True  # never buy more while underwater
    # --- Bybit lead-lag (Binance execution only) ---
    bybit_lead: bool = True
    bybit_lead_bps: float = 12.0  # basis |Bybit−Binance| trigger (stricter)
    bybit_ret_bps: float = 15.0  # Bybit short-term move trigger
    bybit_lead_alpha: float = 0.35  # EWMA for Bybit mid returns
    bybit_buy_needs_uptrend: bool = True  # ignore buy-lead in local bear


@dataclass
class MMState:
    last_mid: float | None = None
    sigma: float = 0.0005
    last_bid: float | None = None
    last_ask: float | None = None
    last_quotes: list[dict[str, Any]] = field(default_factory=list)
    round_trips: int = 0
    maker_fills: int = 0
    last_skip: str = ""
    avg_cost: float = 0.0
    inv_base: float = 0.0
    cycles_since_fill: int = 0
    last_imbalance: float = 0.0
    last_fair: float | None = None
    adaptive_edge: float = 0.0003
    ema_fast: float | None = None
    ema_slow: float | None = None
    regime: Regime = "range"
    trend_bps: float = 0.0
    stop_level: str = ""  # "" | soft | hard
    unrealized_bps: float = 0.0
    depth_imb: float = 0.0
    trade_flow: float = 0.0
    large_flow: float = 0.0
    flow_signal: float = 0.0
    toxicity: float = 0.0  # |flow| when fighting our inventory — widen
    # Safe alpha / lead
    inv_open_ts: float = 0.0
    recent_fills: list[dict[str, Any]] = field(default_factory=list)
    markout_bps: float = 0.0
    pause_buys: bool = False
    pause_sells: bool = False
    vol_brake: bool = False
    bybit_mid: float | None = None
    bybit_basis_bps: float = 0.0
    bybit_ret_bps: float = 0.0
    bybit_last_mid: float | None = None
    lead_side: str = ""  # "" | buy | sell
    cooloff_until: float = 0.0
    last_hard_px: float = 0.0


def _round_tick(price: float, tick: float, *, side: str) -> float:
    if tick <= 0:
        return price
    n = price / tick
    if side == "buy":
        return math.floor(n + 1e-12) * tick
    return math.ceil(n - 1e-12) * tick


def _level_qty_px(lvl: Any) -> tuple[float, float]:
    if isinstance(lvl, (list, tuple)) and len(lvl) >= 2:
        return float(lvl[0]), float(lvl[1])
    if isinstance(lvl, dict):
        px = float(lvl.get("price") or 0)
        qty = float(lvl.get("qty") or lvl.get("amount") or 0)
        return px, qty
    return 0.0, 0.0


def book_imbalance(bids: list[Any] | None, asks: list[Any] | None, *, depth: int = 10) -> float:
    """Multi-level depth imbalance (+1 bid-heavy). Near levels weigh more."""

    def _w_notional(levels: list[Any], n: int) -> float:
        total = 0.0
        for i, lvl in enumerate((levels or [])[:n]):
            px, qty = _level_qty_px(lvl)
            if px <= 0 or qty <= 0:
                continue
            w = 0.85**i
            total += px * qty * w
        return total

    b = _w_notional(bids, depth)
    a = _w_notional(asks, depth)
    if b + a <= 0:
        return 0.0
    return max(-1.0, min(1.0, (b - a) / (b + a)))


def l1_microprice(best_bid: float, best_ask: float, bid_qty: float, ask_qty: float) -> float:
    """Stoikov L1 microprice: (Qb·Pa + Qa·Pb) / (Qa + Qb)."""
    den = bid_qty + ask_qty
    if den <= 0 or best_ask <= best_bid:
        return 0.5 * (best_bid + best_ask)
    return (bid_qty * best_ask + ask_qty * best_bid) / den


def microprice(
    mid: float,
    imbalance: float,
    best_bid: float | None,
    best_ask: float | None,
    weight: float,
    *,
    bid_qty: float = 0.0,
    ask_qty: float = 0.0,
    trade_flow: float = 0.0,
) -> float:
    if mid <= 0:
        return mid
    if best_bid and best_ask and best_ask > best_bid:
        if bid_qty > 0 and ask_qty > 0:
            mp = l1_microprice(best_bid, best_ask, bid_qty, ask_qty)
        else:
            mp = best_bid * (1 + imbalance) / 2 + best_ask * (1 - imbalance) / 2
        half = 0.5 * (best_ask - best_bid)
        signal = max(-1.0, min(1.0, 0.55 * imbalance + 0.45 * trade_flow))
        mp2 = mid + signal * half * 3.0
        fair = 0.5 * (mp + mp2)
    else:
        fair = mid
    w = max(0.0, min(1.0, weight))
    return (1 - w) * mid + w * fair


def combine_flow_signal(*, depth_imb: float, trade_flow: float, large_flow: float) -> float:
    """Blend multi-level depth + tape + large prints → one pressure signal."""
    return max(
        -1.0,
        min(1.0, 0.45 * depth_imb + 0.40 * trade_flow + 0.15 * large_flow),
    )


def update_vol(state: MMState, mid: float, cfg: MMConfig) -> float:
    if mid <= 0:
        return state.sigma
    if state.last_mid and state.last_mid > 0:
        ret = abs(math.log(mid / state.last_mid))
        a = cfg.vol_ewma_alpha
        state.sigma = max(cfg.vol_floor, (1 - a) * state.sigma + a * ret)
    state.last_mid = mid
    return state.sigma


def update_trend(state: MMState, mid: float, cfg: MMConfig, imbalance: float = 0.0) -> Regime:
    """Update dual EMA trend and set regime bull/bear/range."""
    if mid <= 0:
        return state.regime
    if state.ema_fast is None:
        state.ema_fast = mid
        state.ema_slow = mid
    else:
        state.ema_fast = cfg.ema_fast_alpha * mid + (1 - cfg.ema_fast_alpha) * state.ema_fast
        state.ema_slow = cfg.ema_slow_alpha * mid + (1 - cfg.ema_slow_alpha) * state.ema_slow
    assert state.ema_fast is not None and state.ema_slow is not None
    trend = (state.ema_fast - state.ema_slow) / mid
    state.trend_bps = trend * 10_000
    # Imbalance confirms regime (bid-heavy helps bull, ask-heavy helps bear)
    bull_cut = cfg.bull_trend_bps / 10_000.0
    bear_cut = cfg.bear_trend_bps / 10_000.0
    if trend > bull_cut or (trend > -bull_cut * 0.15 and imbalance > 0.35) or (
        trend > bull_cut * 0.25 and imbalance > 0.2
    ):
        state.regime = "bull"
    elif trend < -bear_cut or (trend < bear_cut * 0.15 and imbalance < -0.35) or (
        trend < -bear_cut * 0.25 and imbalance < -0.2
    ):
        state.regime = "bear"
    else:
        state.regime = "range"
    return state.regime


def note_fill(
    state: MMState,
    *,
    side: str,
    price: float,
    amount: float,
    mid: float | None = None,
) -> None:
    state.maker_fills += 1
    state.cycles_since_fill = 0
    px = float(price)
    amt = float(amount)
    if amt <= 0 or px <= 0:
        return
    side_l = side.lower()
    mark_mid = float(mid) if mid and mid > 0 else px
    state.recent_fills.append(
        {
            "side": side_l,
            "price": px,
            "amount": amt,
            "mid": mark_mid,
            "ts": time.time(),
        }
    )
    if len(state.recent_fills) > 40:
        state.recent_fills = state.recent_fills[-40:]
    if side_l == "buy":
        new_inv = state.inv_base + amt
        if new_inv > 0:
            state.avg_cost = (state.avg_cost * state.inv_base + px * amt) / new_inv
        state.inv_base = new_inv
        if state.inv_open_ts <= 0:
            state.inv_open_ts = time.time()
    elif side_l == "sell":
        if state.inv_base > 0 and px > state.avg_cost * (1 + 1e-12):
            state.round_trips += 1
        state.inv_base = max(0.0, state.inv_base - amt)
        if state.inv_base <= 1e-12:
            state.inv_base = 0.0
            state.avg_cost = 0.0
            state.inv_open_ts = 0.0


def update_bybit_lead(
    state: MMState,
    *,
    binance_mid: float,
    bybit_mid: float | None,
    cfg: MMConfig,
) -> str:
    """Update Bybit lead signals. Returns lead_side: ''|buy|sell."""
    state.lead_side = ""
    state.bybit_basis_bps = 0.0
    if not cfg.bybit_lead or not bybit_mid or bybit_mid <= 0 or binance_mid <= 0:
        state.bybit_mid = bybit_mid
        return ""
    state.bybit_mid = bybit_mid
    state.bybit_basis_bps = (bybit_mid - binance_mid) / binance_mid * 10_000
    if state.bybit_last_mid and state.bybit_last_mid > 0:
        ret = (bybit_mid - state.bybit_last_mid) / state.bybit_last_mid * 10_000
        # Only update EWMA on real moves — flat ticks must not erase lead memory
        if abs(ret) >= 0.5:
            a = cfg.bybit_lead_alpha
            state.bybit_ret_bps = (1 - a) * state.bybit_ret_bps + a * ret
    state.bybit_last_mid = bybit_mid

    # Buy lead needs confirmation (basis AND positive ret) — noise basis in dumps
    # was causing knife-catching. Sell lead can fire on either signal (lose-safe).
    buy_hit = (
        state.bybit_basis_bps >= cfg.bybit_lead_bps
        and state.bybit_ret_bps >= max(3.0, cfg.bybit_ret_bps * 0.35)
    ) or (
        state.bybit_ret_bps >= cfg.bybit_ret_bps
        and state.bybit_basis_bps >= 0
    )
    sell_hit = (
        state.bybit_basis_bps <= -cfg.bybit_lead_bps
        or state.bybit_ret_bps <= -cfg.bybit_ret_bps
    )
    if cfg.bybit_buy_needs_uptrend and state.regime == "bear":
        buy_hit = False
    if buy_hit and not sell_hit:
        state.lead_side = "buy"
    elif sell_hit and not buy_hit:
        state.lead_side = "sell"
    return state.lead_side


def _update_markout_gates(state: MMState, mid: float, cfg: MMConfig) -> None:
    state.pause_buys = False
    state.pause_sells = False
    state.markout_bps = 0.0
    if not cfg.safe_alpha or mid <= 0:
        return
    now = time.time()
    scored: list[float] = []
    for f in state.recent_fills[-12:]:
        age = now - float(f.get("ts") or 0)
        if age < 8.0 or age > 180.0:
            continue
        fmid = float(f.get("mid") or 0)
        if fmid <= 0:
            continue
        move = (mid - fmid) / fmid * 10_000
        # buy filled then mid down → adverse (−); sell filled then mid up → adverse (−)
        signed = -move if f.get("side") == "buy" else move
        scored.append(signed)
    if len(scored) < cfg.markout_min_fills:
        return
    state.markout_bps = sum(scored) / len(scored)
    # markout_bps negative = adverse
    if state.markout_bps <= -cfg.markout_pause_bps:
        # Recent buys got picked off → pause buys; sells got lifted → pause sells
        buys = sum(1 for f in state.recent_fills[-8:] if f.get("side") == "buy")
        sells = sum(1 for f in state.recent_fills[-8:] if f.get("side") == "sell")
        if buys >= sells:
            state.pause_buys = True
        if sells >= buys:
            state.pause_sells = True


def _regime_target_frac(cfg: MMConfig, regime: Regime) -> float:
    if regime == "bull":
        return cfg.bull_target_frac
    if regime == "bear":
        return cfg.bear_target_frac
    return cfg.target_inventory_frac


def _adaptive_edge(state: MMState, cfg: MMConfig, inv_error: float) -> float:
    edge = cfg.min_edge
    if state.cycles_since_fill >= cfg.starve_cycles:
        edge = cfg.edge_tight
    if abs(inv_error) > 0.55:
        edge = max(edge, cfg.edge_wide)
    if state.regime == "bear":
        edge = max(edge, cfg.edge_wide)
    state.adaptive_edge = edge
    return edge


def compute_quotes(
    *,
    mid: float,
    inventory: float,
    cfg: MMConfig,
    state: MMState,
    imbalance: float = 0.0,
    best_bid: float | None = None,
    best_ask: float | None = None,
    bid_qty: float = 0.0,
    ask_qty: float = 0.0,
    trade_flow: float = 0.0,
    large_flow: float = 0.0,
    bybit_mid: float | None = None,
) -> list[dict[str, Any]]:
    if mid <= 0 or cfg.order_size <= 0:
        state.last_skip = "invalid mid/size"
        return []

    flow = combine_flow_signal(
        depth_imb=imbalance, trade_flow=trade_flow, large_flow=large_flow
    )
    state.last_imbalance = imbalance
    state.depth_imb = imbalance
    state.trade_flow = trade_flow
    state.large_flow = large_flow
    state.flow_signal = flow

    if abs(state.inv_base - inventory) > max(1.0, 0.05 * max(inventory, 1.0)):
        state.inv_base = inventory
        if inventory <= 0:
            state.avg_cost = 0.0
            state.inv_open_ts = 0.0

    # Dust leftover after flatten must not keep hard-stop locked forever
    inv_notional = inventory * mid if mid > 0 else 0.0
    if inv_notional < cfg.min_stop_notional_usdt:
        inventory = 0.0
        state.inv_base = 0.0
        state.avg_cost = 0.0
        state.inv_open_ts = 0.0
    elif inventory > 0 and state.inv_open_ts <= 0:
        state.inv_open_ts = time.time()

    update_vol(state, mid, cfg)
    update_bybit_lead(state, binance_mid=mid, bybit_mid=bybit_mid, cfg=cfg)
    _update_markout_gates(state, mid, cfg)

    # Vol brake: stand down when realized move is violent
    state.vol_brake = bool(cfg.safe_alpha and state.sigma >= cfg.vol_brake_sigma)
    if state.vol_brake:
        state.last_skip = "vol_brake"
        state.last_quotes = []
        state.last_bid = None
        state.last_ask = None
        return []

    # Quote-skip when tape is extremely one-sided against us
    if cfg.safe_alpha and abs(flow) >= cfg.quote_skip_toxicity:
        if inventory <= 0 and flow < -cfg.quote_skip_toxicity:
            state.last_skip = "skip_toxic_sell_tape"
            state.last_quotes = []
            return []
        if inventory > 0 and flow > cfg.quote_skip_toxicity and state.lead_side != "sell":
            # Don't keep selling into a violent buy tape unless Bybit already dumping
            pass
    # Regime uses combined flow (depth + tape), not depth alone
    regime = update_trend(state, mid, cfg, flow)
    sigma = max(state.sigma, cfg.vol_floor)

    target_frac = _regime_target_frac(cfg, regime)
    target = cfg.max_inventory * target_frac
    inv_error = 0.0
    if cfg.max_inventory > 0:
        inv_error = max(-1.0, min(1.0, (inventory - target) / cfg.max_inventory))

    fair = microprice(
        mid,
        imbalance,
        best_bid,
        best_ask,
        cfg.imbalance_weight,
        bid_qty=bid_qty,
        ask_qty=ask_qty,
        trade_flow=trade_flow,
    )
    state.last_fair = fair

    skew_price = inv_error * cfg.gamma * max(sigma, 0.0004) * cfg.tau * fair * 8.0
    skew_price -= flow * fair * (cfg.skew_cap_bps / 10_000.0) * 0.45
    if regime == "bull":
        skew_price -= fair * 0.0008  # lean long (higher reservation → higher bids)
    elif regime == "bear":
        skew_price += fair * 0.0012  # lean short / exit
    # Bybit lead: pump first → lean long on Binance; dump first → lean exit
    if state.lead_side == "buy":
        skew_price -= fair * 0.0015
    elif state.lead_side == "sell":
        skew_price += fair * 0.0015
    max_skew = fair * (cfg.skew_cap_bps / 10_000.0)
    skew_price = max(-max_skew, min(max_skew, skew_price))
    reservation = fair - skew_price

    edge = _adaptive_edge(state, cfg, inv_error)
    # Adverse selection: when tape fights our inventory, widen (HFT-book style AdvSel)
    toxic = 0.0
    if inventory > 0 and flow < -0.15:
        toxic = abs(flow)
    elif inventory <= target * 0.5 and flow > 0.35:
        # Chasing into strong buy tape → mild toxicity on bids
        toxic = abs(flow) * 0.35
    state.toxicity = toxic

    fee_floor = fair * (cfg.maker_fee + edge)
    vol_widen = fair * sigma * cfg.vol_widen_mult
    inv_widen = fair * abs(inv_error) * (cfg.skew_cap_bps / 10_000.0) * 0.45
    adv_widen = fair * toxic * 0.0015  # up to ~15bps extra when fully toxic
    half_range = max(
        fee_floor,
        fee_floor * 0.5 + vol_widen * 0.5,
        fee_floor + inv_widen + adv_widen,
    )

    # --- Regime-specific half-spreads (asymmetric) ---
    if regime == "bull":
        # Chase fills: bids near touch; asks trail for trend profit
        half_bid = max(cfg.tick_size, fair * 0.00015)  # ~1.5 bps
        half_ask = max(fee_floor * 1.2, fair * (cfg.bull_ask_trail_bps / 10_000.0))
        buy_tilt, sell_tilt = 1.4, 0.25
    elif regime == "bear":
        half_bid = half_range * 1.6  # stay away — don't catch knives
        half_ask = max(cfg.tick_size * 2, fair * 0.0002)  # exit near touch
        # Holding → cut buys; flat → still place discounted bids (re-entry)
        buy_tilt, sell_tilt = (0.2, 1.45) if inventory > 0 else (0.75, 0.0)
    else:
        half_bid = half_range
        half_ask = half_range
        buy_tilt = max(0.2, 1.0 - max(0.0, inv_error) * 1.4)
        sell_tilt = max(0.2, 1.0 + min(0.0, inv_error) * 1.4)

    # Bybit lead overrides: chase Binance when Bybit already moved
    if state.lead_side == "buy":
        half_bid = max(cfg.tick_size, fair * 0.0001)
        buy_tilt = max(buy_tilt, 1.35)
        sell_tilt = min(sell_tilt, 0.35)
        if regime == "bear":
            # Lead beats local bear for re-entry when flat
            if inventory <= 0:
                buy_tilt = max(buy_tilt, 1.1)
                half_bid = max(cfg.tick_size, fair * 0.0002)
    elif state.lead_side == "sell":
        half_ask = max(cfg.tick_size * 2, fair * 0.00015)
        sell_tilt = max(sell_tilt, 1.4)
        buy_tilt = min(buy_tilt, 0.15)

    if inv_error < -0.15 and regime != "bear":
        buy_tilt = min(1.5, buy_tilt + 0.3)
    if inv_error > 0.15:
        sell_tilt = min(1.5, sell_tilt + 0.3)
        buy_tilt = max(0.15, buy_tilt * 0.55)

    # Stops vs avg_cost — soft waits for fee-aware breakeven; hard dumps only on crash
    stop_dump = False
    soft_stop = False
    state.stop_level = ""
    state.unrealized_bps = 0.0
    if inventory > 0 and state.avg_cost > 0 and mid > 0:
        state.unrealized_bps = (mid - state.avg_cost) / state.avg_cost * 10_000
        hard_bps = max(cfg.inv_hard_stop_bps, cfg.bear_stop_bps)
        soft_bps = min(cfg.inv_soft_stop_bps, hard_bps - 5.0)
        if state.unrealized_bps <= -hard_bps:
            # Crash flatten — accept loss to stop bleeding, then cool off
            stop_dump = True
            state.stop_level = "hard"
            half_ask = cfg.tick_size
            sell_tilt = 2.0
            buy_tilt = 0.0
            half_bid = fair
            state.cooloff_until = max(
                state.cooloff_until, time.time() + cfg.hard_cooloff_sec
            )
            state.last_hard_px = mid
        elif state.unrealized_bps <= -soft_bps or regime == "bear":
            # Do NOT sell below cost+fees — wait for recovery / breakeven exit
            # Bybit buy-lead must NOT override this (knife-catch bug)
            soft_stop = True
            state.stop_level = "soft" if state.unrealized_bps <= -soft_bps else "bear"
            buy_tilt = 0.0
            sell_tilt = max(sell_tilt, 1.0)

        # Time-in-inventory: held too long without edge → fee-aware soft exit
        if (
            cfg.safe_alpha
            and cfg.max_hold_sec > 0
            and state.inv_open_ts > 0
            and not stop_dump
            and (time.time() - state.inv_open_ts) >= cfg.max_hold_sec
            and state.unrealized_bps < cfg.min_edge * 10_000
        ):
            soft_stop = True
            state.stop_level = state.stop_level or "time"
            buy_tilt = 0.0
            sell_tilt = max(sell_tilt, 1.2)

    # Never average down while underwater — root of fee death spiral
    if cfg.no_average_down and inventory > 0 and state.unrealized_bps < 0:
        buy_tilt = 0.0
        state.pause_buys = True

    # Post-hard-stop cool-off: no new longs until timer / price recovers
    now = time.time()
    if now < state.cooloff_until:
        buy_tilt = 0.0
        state.pause_buys = True
        if not state.stop_level:
            state.stop_level = "cooloff"
    elif state.last_hard_px > 0 and mid < state.last_hard_px * (1.0 + 2.0 * cfg.maker_fee):
        # Still below last hard-exit + fees — don't re-enter
        buy_tilt = 0.0
        state.pause_buys = True
        if not state.stop_level:
            state.stop_level = "cooloff"
    elif state.last_hard_px > 0 and mid >= state.last_hard_px * (1.0 + 2.0 * cfg.maker_fee):
        state.last_hard_px = 0.0  # recovered — allow entries again

    # Mark-out gates (safe alpha)
    if state.pause_buys:
        buy_tilt = 0.0
    if state.pause_sells and not stop_dump:
        sell_tilt = min(sell_tilt, 0.25)

    # Kill Bybit buy-chase while any stop/cooloff is active
    if buy_tilt <= 0 and state.lead_side == "buy":
        state.lead_side = ""

    # Fee-aware ask floor: never take a RT that loses to fees (except hard dump)
    cost_ask_floor = 0.0
    if inventory > 0 and state.avg_cost > 0 and not stop_dump:
        if soft_stop or regime == "bear":
            # Breakeven after round-trip fees (both legs)
            cost_ask_floor = state.avg_cost * (1.0 + 2.0 * cfg.maker_fee + cfg.edge_tight)
        else:
            trail = cfg.min_edge + (
                cfg.bull_ask_trail_bps / 10_000.0 if regime == "bull" else 0.0
            )
            cost_ask_floor = state.avg_cost * (1.0 + 2.0 * cfg.maker_fee + trail)

    quotes: list[dict[str, Any]] = []
    spacing = fair * (cfg.level_spacing_bps / 10_000.0)
    inv_left = inventory
    tick = cfg.tick_size

    for i in range(max(1, cfg.quote_levels)):
        offset_bid = half_bid + i * spacing
        offset_ask = half_ask + i * spacing
        size = cfg.order_size * (cfg.size_decay**i)
        if size <= 0:
            continue

        bid_px = _round_tick(reservation - offset_bid, tick, side="buy")
        ask_px = _round_tick(reservation + offset_ask, tick, side="sell")

        # BULL / Bybit-buy-lead / bid-heavy: join touch so fills happen fast
        chase = (
            regime == "bull"
            or state.lead_side == "buy"
            or flow > 0.25
            or imbalance > 0.35
            or state.cycles_since_fill >= cfg.starve_cycles
        )
        if (
            chase
            and best_bid
            and best_ask
            and not stop_dump
            and (regime != "bear" or state.lead_side == "buy")
        ):
            join = best_bid + tick * max(0, cfg.bull_bid_join_ticks)
            # post-only: must stay strictly below best ask
            join = min(join, best_ask - tick)
            if i == 0:
                bid_px = max(bid_px, _round_tick(join, tick, side="buy"))
            else:
                bid_px = max(bid_px, _round_tick(join - i * max(spacing, tick * 2), tick, side="buy"))

        # Hard dump or Bybit-sell-lead: join ask touch (still post-only)
        if (stop_dump or state.lead_side == "sell") and best_ask and best_bid:
            join_ask = max(best_ask, best_bid + tick)
            ask_px = min(ask_px, _round_tick(join_ask, tick, side="sell"))
            ask_px = max(ask_px, best_bid + tick)

        bid_px = min(bid_px, fair - tick, mid - tick)
        if best_ask:
            bid_px = min(bid_px, best_ask - tick)
        ask_px = max(ask_px, fair + tick, mid + tick)
        if best_bid:
            ask_px = max(ask_px, best_bid + tick)
        if cost_ask_floor > 0:
            ask_px = max(ask_px, _round_tick(cost_ask_floor, tick, side="sell"))

        buy_size = size * buy_tilt
        sell_size = min(size * sell_tilt, max(0.0, inv_left))
        if ask_px > 0 and inv_left * ask_px >= 5.0:
            min_sell = math.ceil((5.0 / ask_px) * 10 - 1e-12) / 10
            sell_size = max(sell_size, min(inv_left, min_sell))
            if regime == "bull" and inv_error < -0.05 and i > 0:
                sell_size = 0.0  # don't bleed inventory in uptrend on outer asks
            if regime == "bear":
                # Dump as much as possible on first levels
                sell_size = min(inv_left, max(sell_size, size * sell_tilt))

        # Stop / bear: suppress buys hard
        if stop_dump:
            buy_size = 0.0
        elif (soft_stop or regime == "bear") and i > 0:
            buy_size = 0.0
        if stop_dump:
            # Flatten: sell as much inventory as possible on each level
            sell_size = min(inv_left, max(sell_size, size * 1.5))

        can_buy = inventory + buy_size <= cfg.max_inventory + 1e-12
        buy_size = math.floor(buy_size * 10 + 1e-12) / 10
        sell_size = math.floor(sell_size * 10 + 1e-12) / 10

        if can_buy and bid_px > 0 and buy_size >= 0.1 and buy_size * bid_px >= 5.0:
            quotes.append(
                {
                    "side": "buy",
                    "price": round(bid_px, 8),
                    "amount": buy_size,
                    "level_index": i,
                }
            )
        if sell_size >= 0.1 and ask_px > 0 and sell_size * ask_px >= 5.0:
            quotes.append(
                {
                    "side": "sell",
                    "price": round(ask_px, 8),
                    "amount": sell_size,
                    "level_index": i,
                }
            )
            inv_left -= sell_size

    state.last_skip = "" if quotes else "no quotable sides"
    state.last_quotes = quotes
    if quotes:
        buys = [q["price"] for q in quotes if q["side"] == "buy"]
        sells = [q["price"] for q in quotes if q["side"] == "sell"]
        state.last_bid = max(buys) if buys else None
        state.last_ask = min(sells) if sells else None
    return quotes


def should_requote(
    *,
    mid: float,
    new_quotes: list[dict[str, Any]],
    open_orders: list[Any],
    cfg: MMConfig,
    state: MMState | None = None,
) -> bool:
    if not open_orders or not new_quotes or mid <= 0:
        return True
    open_bids = [float(o.price) for o in open_orders if str(o.side).lower() == "buy"]
    open_asks = [float(o.price) for o in open_orders if str(o.side).lower() == "sell"]
    new_bids = [q["price"] for q in new_quotes if q["side"] == "buy"]
    new_asks = [q["price"] for q in new_quotes if q["side"] == "sell"]
    thr = mid * (cfg.requote_threshold_bps / 10_000.0)

    # Bull / Bybit-buy lead: if resting bid lagged mid badly, force requote
    if state and open_bids and (state.regime == "bull" or state.lead_side == "buy"):
        lag_bps = (mid - max(open_bids)) / mid * 10_000
        if lag_bps > cfg.bull_chase_lag_bps:
            return True
        thr = mid * (3.0 / 10_000.0)  # chase tighter
    if state and state.lead_side:
        return True  # lead flips need immediate quote shift

    if bool(open_bids) != bool(new_bids) or bool(open_asks) != bool(new_asks):
        return True
    if abs(len(open_bids) - len(new_bids)) > 1 or abs(len(open_asks) - len(new_asks)) > 1:
        return True
    if open_bids and new_bids and abs(max(open_bids) - max(new_bids)) > thr:
        return True
    if open_asks and new_asks and abs(min(open_asks) - min(new_asks)) > thr:
        return True
    return False


def mm_status_dict(cfg: MMConfig, state: MMState, inventory: float, mid: float) -> dict[str, Any]:
    target = cfg.max_inventory * _regime_target_frac(cfg, state.regime)
    return {
        "enabled": True,
        "style": "safe_alpha_bybit_lead_mm",
        "regime": state.regime,
        "trend_bps": state.trend_bps,
        "mid": mid,
        "fair": state.last_fair,
        "sigma": state.sigma,
        "imbalance": state.last_imbalance,
        "depth_imb": state.depth_imb,
        "trade_flow": state.trade_flow,
        "large_flow": state.large_flow,
        "flow_signal": state.flow_signal,
        "toxicity": state.toxicity,
        "inventory": inventory,
        "target_inventory": target,
        "avg_cost": state.avg_cost,
        "max_inventory": cfg.max_inventory,
        "inv_frac": (inventory / cfg.max_inventory) if cfg.max_inventory else 0.0,
        "best_bid": state.last_bid,
        "best_ask": state.last_ask,
        "half_spread_floor_bps": (cfg.maker_fee + state.adaptive_edge) * 10_000,
        "adaptive_edge_bps": state.adaptive_edge * 10_000,
        "maker_fee_bps": cfg.maker_fee * 10_000,
        "min_edge_bps": cfg.min_edge * 10_000,
        "quote_levels": cfg.quote_levels,
        "order_size": cfg.order_size,
        "maker_fills": state.maker_fills,
        "round_trips": state.round_trips,
        "cycles_since_fill": state.cycles_since_fill,
        "stop_level": state.stop_level,
        "unrealized_bps": state.unrealized_bps,
        "inv_soft_stop_bps": cfg.inv_soft_stop_bps,
        "inv_hard_stop_bps": cfg.inv_hard_stop_bps,
        "safe_alpha": cfg.safe_alpha,
        "vol_brake": state.vol_brake,
        "markout_bps": state.markout_bps,
        "pause_buys": state.pause_buys,
        "pause_sells": state.pause_sells,
        "cooloff_until": state.cooloff_until,
        "last_hard_px": state.last_hard_px,
        "bybit_mid": state.bybit_mid,
        "bybit_basis_bps": state.bybit_basis_bps,
        "bybit_ret_bps": state.bybit_ret_bps,
        "lead_side": state.lead_side,
        "last_skip": state.last_skip,
        "quotes": state.last_quotes,
        "note": (
            "Safe-alpha AS MM + Bybit lead-lag: Bybit pump→Binance buy chase; "
            "Bybit dump→Binance sell. Mark-out gate, vol brake, time-hold, "
            "fee-aware soft stop / hard crash flatten. Post-only only."
        ),
    }
