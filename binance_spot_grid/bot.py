"""Bot orchestration: market-maker (default), grid, optional volume-gen."""

from __future__ import annotations

import logging
import math
import os
import signal
import time
from typing import Any

from .config import BotConfig
from .exchange import BinanceExchange, Exchange, Order, PaperExchange
from .grid import (
    build_levels,
    initial_orders,
    paired_order_after_fill,
)
from .market_data import (
    fetch_bybit_mid,
    fetch_orderbook_for_symbol,
    fetch_recent_trades,
    summarize_trade_flow,
)
from .market_maker import (
    MMConfig,
    MMState,
    book_imbalance,
    compute_quotes,
    mm_status_dict,
    note_fill,
    should_requote,
    update_vol,
    _regime_target_frac,
)
from .momentum import (
    MomentumConfig,
    MomentumState,
    decide as momentum_decide,
    fuse_score,
    momentum_status,
    note_momentum_fill,
    update_multi_venue,
    update_vol as momentum_update_vol,
)
from .venues import fetch_multi_venue_mids
from .hot_scanner import (
    HotScannerConfig,
    HotScannerState,
    current_is_hot,
    hot_status,
    maybe_pick_switch,
    pick_multi_hot,
)
from .smart_grid import (
    MultiGridBook,
    SmartGridConfig,
    SmartGridState,
    allocate_pair_slots,
    multi_grid_status,
    plan_grid,
    smart_grid_status,
    symbol_tradeable,
    tick_bps as sg_tick_bps,
)
from .risk import RiskManager
from .status import write_status
from .trades import append_trade, list_trades, trades_path_from_status
from .volume_gen import VolumeGenConfig, VolumeGenState, evaluate_and_trade

logger = logging.getLogger(__name__)


class GridBot:
    def __init__(self, config: BotConfig, exchange: Exchange | None = None) -> None:
        self.config = config
        self.levels = build_levels(
            config.grid.lower_price,
            config.grid.upper_price,
            config.grid.levels,
            geometric=config.grid.geometric,
        )
        self.risk = RiskManager(config.risk)
        self.exchange = exchange or self._make_exchange()
        self._running = False
        self._fills = 0
        self._cycle = 0
        self._buy_cost_basis: dict[int, float] = {}  # level -> avg buy price
        self._vg_state = VolumeGenState()
        size = config.volume_gen.order_size or config.grid.order_size
        self._vg_cfg = VolumeGenConfig(
            enabled=config.strategy == "volume_gen" or config.volume_gen.enabled,
            max_spread_pct=config.volume_gen.max_spread_pct,
            min_interval_sec=config.volume_gen.min_interval_sec,
            order_size=size,
        )
        self._mm_state = MMState()
        mm = config.market_maker
        self._mm_cfg = MMConfig(
            gamma=mm.gamma,
            kappa=mm.kappa,
            tau=mm.tau,
            maker_fee=mm.maker_fee,
            min_edge=mm.min_edge,
            quote_levels=mm.quote_levels,
            order_size=float(mm.order_size or config.grid.order_size),
            max_inventory=float(mm.max_inventory or config.risk.max_position),
            tick_size=mm.tick_size,
            target_inventory_frac=float(getattr(mm, "target_inventory_frac", 0.45) or 0.45),
            requote_threshold_bps=float(getattr(mm, "requote_threshold_bps", 6.0) or 6.0),
            level_spacing_bps=float(getattr(mm, "level_spacing_bps", 5.0) or 5.0),
            inv_soft_stop_bps=float(os.getenv("MM_SOFT_STOP_BPS") or 25.0),
            inv_hard_stop_bps=float(os.getenv("MM_HARD_STOP_BPS") or 90.0),
            bear_stop_bps=float(os.getenv("MM_HARD_STOP_BPS") or 90.0),
            bull_target_frac=float(os.getenv("MM_BULL_TARGET_FRAC") or 0.45),
            max_quote_frac=float(os.getenv("MM_MAX_QUOTE_FRAC") or 0.40),
            safe_alpha=str(os.getenv("MM_SAFE_ALPHA") or "1").strip().lower()
            in {"1", "true", "yes", "on"},
            vol_brake_sigma=float(os.getenv("MM_VOL_BRAKE_SIGMA") or 0.0025),
            markout_pause_bps=float(os.getenv("MM_MARKOUT_PAUSE_BPS") or 18.0),
            max_hold_sec=float(os.getenv("MM_MAX_HOLD_SEC") or 900.0),
            hard_cooloff_sec=float(os.getenv("MM_HARD_COOLOFF_SEC") or 300.0),
            no_average_down=str(os.getenv("MM_NO_AVERAGE_DOWN") or "1").strip().lower()
            in {"1", "true", "yes", "on"},
            bybit_lead=str(os.getenv("BYBIT_LEAD") or "1").strip().lower()
            in {"1", "true", "yes", "on"},
            bybit_lead_bps=float(os.getenv("BYBIT_LEAD_BPS") or 12.0),
            bybit_ret_bps=float(os.getenv("BYBIT_RET_BPS") or 15.0),
            bybit_buy_needs_uptrend=str(os.getenv("BYBIT_BUY_NEEDS_UPTREND") or "1")
            .strip()
            .lower()
            in {"1", "true", "yes", "on"},
        )
        self._mm_enabled = config.strategy == "market_maker"
        self._momentum_enabled = config.strategy == "momentum"
        self._smart_grid_enabled = config.strategy == "smart_grid"
        self._last_lead_side = ""
        self._mom_state = MomentumState()
        self._mom_cfg = MomentumConfig(
            taker_fee=float(os.getenv("MOM_TAKER_FEE") or mm.maker_fee or 0.001),
            min_edge_bps=float(os.getenv("MOM_MIN_EDGE_BPS") or 12.0),
            buy_score=float(os.getenv("MOM_BUY_SCORE") or 0.28),
            sell_score=float(os.getenv("MOM_SELL_SCORE") or -0.30),
            bounce_buy_score=float(os.getenv("MOM_BOUNCE_BUY_SCORE") or 0.20),
            strong_buy_score=float(os.getenv("MOM_STRONG_BUY_SCORE") or 0.15),
            position_frac=float(os.getenv("MOM_POSITION_FRAC") or 0.65),
            max_position_frac=float(os.getenv("MOM_MAX_POSITION_FRAC") or 0.90),
            take_profit_bps=float(os.getenv("MOM_TAKE_PROFIT_BPS") or 45.0),
            stop_loss_bps=float(os.getenv("MOM_STOP_LOSS_BPS") or 120.0),
            min_hold_sec=float(os.getenv("MOM_MIN_HOLD_SEC") or 90.0),
            cooloff_sec=float(os.getenv("MOM_COOLOFF_SEC") or 45.0),
            dump_cooloff_sec=float(os.getenv("MOM_DUMP_COOLOFF_SEC") or 60.0),
            vol_brake_sigma=float(os.getenv("MOM_VOL_BRAKE_SIGMA") or 0.0045),
            bybit_lead_bps=float(os.getenv("BYBIT_LEAD_BPS") or 10.0),
            bybit_ret_bps=float(os.getenv("BYBIT_RET_BPS") or 12.0),
            venue_basis_bps=float(os.getenv("VENUE_BASIS_BPS") or 4.0),
            venue_ret_bps=float(os.getenv("VENUE_RET_BPS") or 5.0),
            min_venue_agree=int(float(os.getenv("MIN_VENUE_AGREE") or 2)),
            bounce_arm_sec=float(os.getenv("MOM_BOUNCE_ARM_SEC") or 60.0),
            local_pump_bps=float(os.getenv("MOM_LOCAL_PUMP_BPS") or 6.0),
            local_flow_buy=float(os.getenv("MOM_LOCAL_FLOW_BUY") or 0.25),
            local_pump_enabled=str(os.getenv("MOM_LOCAL_PUMP") or "0").strip().lower()
            in {"1", "true", "yes", "on"},
            tick_size=float(mm.tick_size or 0.00001),
            min_notional=float(os.getenv("MOM_MIN_NOTIONAL") or 10.0),
            ioc_slip_bps=float(os.getenv("MOM_IOC_SLIP_BPS") or 25.0),
        )
        deny = tuple(
            x.strip().upper()
            for x in str(os.getenv("HOT_DENYLIST") or "").split(",")
            if x.strip()
        )
        allow = tuple(
            x.strip().upper()
            for x in str(os.getenv("HOT_ALLOWLIST") or "").split(",")
            if x.strip()
        )
        self._hot_cfg = HotScannerConfig(
            enabled=str(os.getenv("AUTO_HOT_PAIR") or "0").strip().lower()
            in {"1", "true", "yes", "on"},
            min_quote_volume_24h=float(os.getenv("HOT_MIN_QUOTE_VOL_24H") or 100_000),
            min_trades_24h=int(float(os.getenv("HOT_MIN_TRADES_24H") or 200)),
            candidate_pool=int(float(os.getenv("HOT_CANDIDATE_POOL") or 250)),
            kline_workers=int(float(os.getenv("HOT_KLINE_WORKERS") or 12)),
            min_vol_ratio_5m=float(os.getenv("HOT_MIN_VOL_RATIO_5M") or 1.30),
            min_hot_score=float(os.getenv("HOT_MIN_SCORE") or 1.10),
            min_prev_quote_vol_5m=float(os.getenv("HOT_MIN_PREV_VOL_5M") or 1000),
            min_now_quote_vol_5m=float(os.getenv("HOT_MIN_NOW_VOL_5M") or 2000),
            max_vol_ratio=float(os.getenv("HOT_MAX_VOL_RATIO") or 12),
            max_tick_bps=float(os.getenv("HOT_MAX_TICK_BPS") or 40),
            min_last_price=float(os.getenv("HOT_MIN_LAST_PRICE") or 0.02),
            min_vol_ratio_30m=float(os.getenv("HOT_MIN_VOL_RATIO_30M") or 1.5),
            min_vol_ratio_1h=float(os.getenv("HOT_MIN_VOL_RATIO_1H") or 1.5),
            min_gain_bps=float(os.getenv("HOT_MIN_GAIN_BPS") or 100),  # ≥1% / 15m (live: catch pumps)
            # Prefer HOT_MAX_SPREAD_PCT (e.g. 0.25 → 0.25% = 25bps); else BPS.
            max_spread_bps=(
                float(os.getenv("HOT_MAX_SPREAD_PCT")) * 100.0
                if (os.getenv("HOT_MAX_SPREAD_PCT") or "").strip()
                else float(os.getenv("HOT_MAX_SPREAD_BPS") or 25)
            ),
            strict_vol_gain=str(os.getenv("HOT_STRICT") or "1").strip().lower()
            in {"1", "true", "yes", "on"},
            require_green=str(os.getenv("HOT_REQUIRE_GREEN") or "1").strip().lower()
            in {"1", "true", "yes", "on"},
            scan_interval_sec=float(os.getenv("HOT_SCAN_SEC") or 45),
            flat_scan_interval_sec=float(os.getenv("HOT_FLAT_SCAN_SEC") or 30),
            switch_cooloff_sec=float(os.getenv("HOT_SWITCH_COOLOFF_SEC") or 120),
            min_hold_before_switch_sec=float(
                os.getenv("HOT_MIN_HOLD_SYMBOL_SEC") or 120
            ),
            max_active_pairs=int(float(os.getenv("HOT_MAX_ACTIVE_PAIRS") or 2)),
            block_cold_rebuy=str(os.getenv("HOT_BLOCK_COLD_REBUY") or "1")
            .strip()
            .lower()
            in {"1", "true", "yes", "on"},
            rotate_cold_position=str(os.getenv("HOT_ROTATE_COLD") or "0")
            .strip()
            .lower()
            in {"1", "true", "yes", "on"},
            denylist=deny,
            allowlist=allow,
        )
        self._hot_state = HotScannerState(current_symbol=config.symbol)
        self._sg_state = SmartGridState()
        self._sg_book = MultiGridBook()
        _budgets = tuple(
            float(x)
            for x in str(os.getenv("SG_PAIR_BUDGETS") or "25,25").split(",")
            if x.strip()
        ) or (25.0, 25.0)
        _levels = tuple(
            int(float(x))
            for x in str(os.getenv("SG_PAIR_LEVELS") or "2,2").split(",")
            if x.strip()
        ) or (2, 2)
        self._sg_cfg = SmartGridConfig(
            maker_fee=float(os.getenv("MM_MAKER_FEE") or mm.maker_fee or 0.001),
            taker_fee=float(os.getenv("MOM_TAKER_FEE") or 0.001),
            fee_mult=float(os.getenv("SG_FEE_MULT") or 3.0),
            min_step_bps=float(os.getenv("SG_MIN_STEP_BPS") or 60.0),
            levels=int(float(os.getenv("SG_LEVELS") or 2)),
            quote_frac=float(os.getenv("SG_QUOTE_FRAC") or 0.85),
            max_tick_bps=float(os.getenv("SG_MAX_TICK_BPS") or 40.0),
            range_stop_bps=float(os.getenv("SG_RANGE_STOP_BPS") or 180.0),
            requote_bps=float(os.getenv("SG_REQUOTE_BPS") or 25.0),
            min_notional=float(
                os.getenv("SG_MIN_NOTIONAL") or os.getenv("MOM_MIN_NOTIONAL") or 10.0
            ),
            first_bid_bps=float(os.getenv("SG_FIRST_BID_BPS") or 45.0),  # deeper = less chase
            multi_enabled=str(os.getenv("SG_MULTI_PAIR") or "1").strip().lower()
            in {"1", "true", "yes", "on"},
            max_active_pairs=int(float(os.getenv("HOT_MAX_ACTIVE_PAIRS") or 2)),
            pair_budgets_usdt=_budgets,
            pair_levels=_levels,
            reserve_frac=float(os.getenv("SG_RESERVE_FRAC") or 0.20),
            pause_buys_when_long=str(os.getenv("SG_PAUSE_BUYS_LONG") or "1")
            .strip()
            .lower()
            in {"1", "true", "yes", "on"},
            use_maker_tp=str(os.getenv("SG_USE_MAKER_TP") or "0").strip().lower()
            in {"1", "true", "yes", "on"},
            take_profit_bps=float(os.getenv("SG_TAKE_PROFIT_BPS") or 35.0),
            trail_sl_bps=float(os.getenv("SG_TRAIL_SL_BPS") or 25.0),
            trail_arm_bps=float(os.getenv("SG_TRAIL_ARM_BPS") or 70.0),  # stricter arm
            hard_sl_bps=float(os.getenv("SG_HARD_SL_BPS") or 100.0),
            breakeven_bps=float(os.getenv("SG_BREAKEVEN_BPS") or 25.0),
            giveback_bps=float(os.getenv("SG_GIVEBACK_BPS") or 25.0),
            stop_loss_bps=float(
                os.getenv("SG_HARD_SL_BPS") or os.getenv("SG_STOP_LOSS_BPS") or 100.0
            ),
            max_hold_sec=float(os.getenv("SG_MAX_HOLD_SEC") or 0.0),
            max_inv_frac=float(os.getenv("SG_MAX_INV_FRAC") or 0.50),
            exit_cooloff_sec=float(os.getenv("SG_EXIT_COOLOFF_SEC") or 180.0),
            max_round_trips_day=int(float(os.getenv("SG_MAX_RT_DAY") or 8)),
        )

    def _make_exchange(self) -> Exchange:
        if self.config.market_source == "alpha" and not self.config.paper:
            raise ValueError(
                "Live Binance Alpha venue orders are not available via API keys "
                "(official Alpha API is market-data only). Use PAPER=true for "
                f"{self.config.symbol}, or wait until the token lists on Spot."
            )
        if self.config.paper:
            logger.info("using PaperExchange (no API keys required)")
            return PaperExchange(
                start_price=self.config.paper_start_price,
                base_balance=self.config.paper_base_balance,
                quote_balance=self.config.paper_quote_balance,
            )
        logger.warning("using LIVE BinanceExchange — real funds at risk")
        return BinanceExchange.from_symbol(
            self.config.api_key, self.config.api_secret, self.config.symbol
        )

    def equity_usdt(self, price: float) -> float:
        """Mark-to-market equity in USDT.

        Multi-pair smart_grid holds several bases at once — counting only the
        active symbol understates equity and lies about session PnL. Mark USDT
        cash plus known bag symbols (trail book / active), not every dust lot
        (avoids Binance weight spikes).
        """
        bal = self.exchange.fetch_balance()
        quote = float(bal.get("quote") or 0.0)
        base = float(bal.get("base") or 0.0)
        single = quote + base * float(price or 0.0)
        # Paper / single-symbol path
        if self.config.paper or not getattr(self, "_smart_grid_enabled", False):
            return single
        raw_ex = getattr(self.exchange, "_exchange", None)
        if raw_ex is None or not hasattr(raw_ex, "fetch_balance"):
            return single
        try:
            raw = raw_ex.fetch_balance()
            totals = raw.get("total") or {}
            eq = float(totals.get("USDT") or 0.0) + float(totals.get("USDC") or 0.0)
            watch: set[str] = set()
            cur = str(self.config.symbol or "")
            if "/" in cur:
                watch.add(cur.split("/", 1)[0].upper())
            book = getattr(self, "_sg_book", None)
            if book is not None:
                for sym in getattr(book, "pairs", {}) or {}:
                    if isinstance(sym, str) and "/" in sym:
                        watch.add(sym.split("/", 1)[0].upper())
            # Persist file may list bags not currently in book
            try:
                path = self._trail_state_path()
                if path.exists():
                    import json

                    blob = json.loads(path.read_text(encoding="utf-8") or "{}")
                    if isinstance(blob, dict):
                        for sym in blob:
                            if isinstance(sym, str) and "/" in sym:
                                watch.add(sym.split("/", 1)[0].upper())
            except Exception:
                pass
            for asset in sorted(watch):
                q = float(totals.get(asset) or 0.0)
                if q <= 0:
                    continue
                sym = f"{asset}/USDT"
                try:
                    if asset == cur.split("/", 1)[0].upper() and price > 0:
                        px = float(price)
                    else:
                        t = raw_ex.fetch_ticker(sym)
                        px = float(t.get("last") or t.get("close") or 0.0)
                except Exception:
                    continue
                notional = q * px
                if notional < 0.30:
                    continue
                eq += notional
            if eq >= max(1.0, single * 0.5):
                return eq
        except Exception:
            logger.debug("portfolio equity mark failed", exc_info=True)
        return single

    def bootstrap(self) -> None:
        if (self._momentum_enabled or self._smart_grid_enabled) and not self._vg_cfg.enabled:
            if self._hot_cfg.enabled:
                persisted = self._load_persisted_symbol()
                if persisted and persisted != self.config.symbol:
                    # Never restore coarse-tick / BREAK markets (FIRO/CREAM/BANK)
                    trading_ok = True
                    if hasattr(self.exchange, "is_market_trading"):
                        try:
                            trading_ok = bool(
                                self.exchange.is_market_trading(persisted)  # type: ignore[attr-defined]
                            )
                        except Exception:
                            trading_ok = False
                    self._switch_trading_symbol(persisted, "restore_probe")
                    probe_mid = self._current_price()
                    probe_tick = self._resolve_tick_size(probe_mid)
                    ok_p, why_p = symbol_tradeable(probe_mid, probe_tick, self._sg_cfg)
                    if not trading_ok or not ok_p:
                        why = why_p if not ok_p else "market_not_trading"
                        fallback = str(os.getenv("SYMBOL") or "XPL/USDT")
                        logger.warning(
                            "skip restore %s (%s) — falling back to %s",
                            persisted,
                            why,
                            fallback,
                        )
                        self._switch_trading_symbol(fallback, "reject_bad_restore")
                        self._persist_active_symbol(fallback)
                    else:
                        logger.info("restoring hot active symbol %s", persisted)
            price = self._current_price()
            self.risk.bootstrap_equity(self.equity_usdt(price))
            if hasattr(self.exchange, "cancel_all"):
                n = self.exchange.cancel_all(self.config.symbol)  # type: ignore[attr-defined]
                if n:
                    logger.info("canceled %d orders before strategy start", n)
            if self._smart_grid_enabled and not self._momentum_enabled:
                tick = self._resolve_tick_size(price)
                ok_sym, why = symbol_tradeable(price, tick, self._sg_cfg)
                logger.info(
                    "smart_grid start symbol=%s tick_bps=%.1f step>=%.0fbps ok=%s %s auto_hot=%s",
                    self.config.symbol,
                    sg_tick_bps(tick, price),
                    max(self._sg_cfg.min_step_bps, self._sg_cfg.fee_mult * 20),
                    ok_sym,
                    why,
                    self._hot_cfg.enabled,
                )
                return
            bal = self.exchange.fetch_balance()
            inv = float(bal.get("base") or 0.0)
            if inv * price >= self._mom_cfg.min_notional:
                self._mom_state.inv_base = inv
                entry = price
                # Prefer last buy only if near current mid (old ledger buys caused
                # fake −700bps stop-loss and panic sells on restart).
                try:
                    ledger = list_trades(
                        trades_path_from_status(self.config.status_path), limit=50
                    )
                    for t in reversed(ledger.get("trades") or []):
                        if str(t.get("side") or "").lower() != "buy":
                            continue
                        px = float(t.get("price") or 0.0)
                        if px > 0 and abs(px - price) / price <= 0.003:
                            entry = px
                            break
                except OSError:
                    pass
                self._mom_state.entry_px = entry
                self._mom_state.entry_ts = time.time()
                self._mom_state.entry_is_seed = True
                # Don't inherit stale realized from a previous process crash path
                self._mom_state.realized_pnl = 0.0
                self.risk.state.realized_pnl_usdt = 0.0
            logger.info(
                "momentum advanced IOC — buy>=%.2f strong>=%.2f sell<=%.2f "
                "tp=%.0fbps sl=%.0fbps hold=%.0fs slip=%.0fbps frac=%.2f min_venues=%d "
                "auto_hot=%s",
                self._mom_cfg.buy_score,
                self._mom_cfg.strong_buy_score,
                self._mom_cfg.sell_score,
                self._mom_cfg.take_profit_bps,
                self._mom_cfg.stop_loss_bps,
                self._mom_cfg.min_hold_sec,
                self._mom_cfg.ioc_slip_bps,
                self._mom_cfg.position_frac,
                self._mom_cfg.min_venue_agree,
                self._hot_cfg.enabled,
            )
            return

        if self._mm_enabled and not self._vg_cfg.enabled:
            price = self._current_price()
            self.risk.bootstrap_equity(self.equity_usdt(price))
            logger.info(
                "market_maker mode — fee floor=%.1fbps edge=%.1fbps levels=%d size=%s max_inv=%s",
                self._mm_cfg.maker_fee * 1e4,
                self._mm_cfg.min_edge * 1e4,
                self._mm_cfg.quote_levels,
                self._mm_cfg.order_size,
                self._mm_cfg.max_inventory,
            )
            # Clear leftover grid orders so MM owns the book
            if hasattr(self.exchange, "cancel_all"):
                n = self.exchange.cancel_all(self.config.symbol)  # type: ignore[attr-defined]
                if n:
                    logger.info("canceled %d pre-existing orders before MM start", n)
            # Seed avg_cost from mid only for real inventory (ignore dust leftovers)
            bal0 = self.exchange.fetch_balance()
            inv0 = float(bal0.get("base") or 0.0)
            if inv0 * price >= 5.0 and self._mm_state.avg_cost <= 0:
                self._mm_state.avg_cost = price
                self._mm_state.inv_base = inv0
                logger.info("seeded avg_cost=%.8f from mid for inv=%.4f", price, inv0)
            elif inv0 * price < 5.0:
                self._mm_state.avg_cost = 0.0
                self._mm_state.inv_base = 0.0
            self._mm_requote(force=True)
            return

        if self._vg_cfg.enabled:
            logger.info(
                "volume_gen mode — no grid bootstrap (max_spread=%.4f%% interval=%.0fs)",
                self._vg_cfg.max_spread_pct,
                self._vg_cfg.min_interval_sec,
            )
            price = self._current_price()
            self.risk.bootstrap_equity(self.equity_usdt(price))
            self._write_status(price, {"strategy": "volume_gen", "volume_gen": self._vg_status()})
            return

        price = self.exchange.fetch_ticker_price(self.config.symbol)
        equity = self.equity_usdt(price)
        self.risk.bootstrap_equity(equity)

        # Cancel stale orders far from mid (e.g. after a wide auto-grid) so we
        # can re-seed a tight band that can actually fill.
        stale_pct = 0.025  # 2.5%
        open_orders = self.exchange.fetch_open_orders(self.config.symbol)
        kept = 0
        for order in open_orders:
            try:
                dist = abs(float(order.price) - price) / price if price > 0 else 0.0
            except (TypeError, ValueError, ZeroDivisionError):
                dist = 1.0
            if dist > stale_pct:
                logger.warning(
                    "canceling stale %s @ %.8f (%.2f%% from mid %.8f)",
                    order.side,
                    float(order.price),
                    dist * 100.0,
                    price,
                )
                try:
                    self.exchange.cancel_order(order.id, self.config.symbol)
                except Exception:
                    logger.exception("failed to cancel stale order %s", order.id)
            else:
                kept += 1
        if kept:
            logger.info(
                "keeping %d open order(s) within %.1f%% of mid — skip re-bootstrap",
                kept,
                stale_pct * 100.0,
            )
            return

        specs = initial_orders(price, self.levels, self.config.grid.order_size)
        logger.info(
            "bootstrapping %d grid orders around mid=%.8f", len(specs), price
        )
        bal = self.exchange.fetch_balance()
        for spec in specs:
            # Inventory first — paper often starts quote-only (buys only).
            if spec["side"] == "sell" and bal["base"] < spec["amount"]:
                logger.debug("skip sell (no inventory) @ %.2f", spec["price"])
                continue
            if spec["side"] == "buy" and bal["quote"] < spec["amount"] * spec["price"]:
                logger.debug("skip buy (no quote) @ %.2f", spec["price"])
                continue
            ok, reason = self.risk.check(
                equity_usdt=equity,
                base_position=bal["base"],
                open_orders=len(self.exchange.fetch_open_orders(self.config.symbol)),
                proposed_side=spec["side"],
                proposed_amount=spec["amount"],
            )
            if not ok:
                logger.warning("skip order %s: %s", spec, reason)
                continue
            try:
                self.exchange.create_limit_order(
                    self.config.symbol,
                    spec["side"],
                    spec["amount"],
                    spec["price"],
                    level_index=spec["level_index"],
                )
            except Exception:
                logger.exception(
                    "skip bootstrap order %s %s @ %s — exchange rejected",
                    spec["side"],
                    spec["amount"],
                    spec["price"],
                )
                continue
            bal = self.exchange.fetch_balance()

    def _current_price(self) -> float:
        try:
            book = fetch_orderbook_for_symbol(
                self.config.symbol,
                market_source=self.config.market_source,
                limit=5,
            )
            if book.get("mid"):
                mid = float(book["mid"])
                if self.config.paper and hasattr(self.exchange, "set_price"):
                    self.exchange.set_price(mid)  # type: ignore[attr-defined]
                return mid
        except Exception:
            logger.debug("book price unavailable; falling back to ticker", exc_info=True)
        return self.exchange.fetch_ticker_price(self.config.symbol)

    def _vg_status(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "mode": "round_trip",
            "intent": "fee_only",
            "max_spread_pct": self._vg_cfg.max_spread_pct,
            "min_interval_sec": self._vg_cfg.min_interval_sec,
            "order_size": self._vg_cfg.order_size,
            "trades": self._vg_state.trades,
            "round_trips": self._vg_state.round_trips,
            "volume_base": self._vg_state.volume_base,
            "volume_quote": self._vg_state.volume_quote,
            "fees_paid_est": self._vg_state.fees_paid,
            "skipped_wide": self._vg_state.skipped_wide,
            "skipped_rate": self._vg_state.skipped_rate,
            "skipped_liquidity": self._vg_state.skipped_liquidity,
            "partial_or_stuck": self._vg_state.partial_or_stuck,
            "last_skip_reason": self._vg_state.last_skip_reason,
            "last_spread_pct": self._vg_state.last_spread_pct,
            "last_latency_ms": self._vg_state.last_latency_ms,
            "last_bid_qty": self._vg_state.last_bid_qty,
            "last_ask_qty": self._vg_state.last_ask_qty,
            "last_side": self._vg_state.last_side,
            "market_source": self.config.market_source,
            "tos_note": (
                "Opt-in fee-only round-trip: buy ask + sell bid when spread ≤ limit and "
                "same size is on both best levels. Takes external liquidity (not self-match). "
                "Residual risk: partial fills, latency, tiny spread loss. "
                "Abusive volume generation may violate exchange ToS — use responsibly."
            ),
        }

    def _record_fill(self, order: Order, *, strategy: str | None = None) -> None:
        fee_rate = float(getattr(self.exchange, "fee_rate", 0.001) or 0.001)
        fee = float(order.filled or order.amount) * float(order.price) * fee_rate
        source = "paper" if self.config.paper else "binance"
        if (strategy or self.config.strategy) == "volume_gen":
            source = "volume_gen_paper" if self.config.paper else "volume_gen_live"
        try:
            append_trade(
                trades_path_from_status(self.config.status_path),
                symbol=order.symbol,
                side=order.side,
                price=float(order.price),
                amount=float(order.filled or order.amount),
                fee=fee,
                fee_asset="USDT",
                order_id=str(order.id),
                source=source,
                strategy=strategy or ("volume_gen" if self._vg_cfg.enabled else "grid"),
                extra={"level_index": order.level_index},
            )
        except OSError:
            logger.exception("failed to persist trade")

    def _handle_fill(self, order: Order) -> None:
        self._fills += 1
        self._record_fill(order, strategy="grid")
        level_index = order.level_index
        if level_index is None:
            logger.warning("fill without level_index: %s", order.id)
            return

        if order.side == "buy":
            self._buy_cost_basis[level_index] = order.price
        elif order.side == "sell":
            buy_level = level_index - 1
            cost = self._buy_cost_basis.pop(buy_level, None)
            if cost is not None:
                pnl = (order.price - cost) * order.amount
                self.risk.record_realized_pnl(pnl)
                logger.info("realized pnl ≈ %.4f USDT", pnl)

        paired = paired_order_after_fill(
            order.side,  # type: ignore[arg-type]
            level_index,
            self.levels,
            self.config.grid.order_size,
        )
        if not paired:
            logger.info("no paired order at grid edge (level %s)", level_index)
            return

        price = self.exchange.fetch_ticker_price(self.config.symbol)
        bal = self.exchange.fetch_balance()
        equity = bal["quote"] + bal["base"] * price
        open_n = len(self.exchange.fetch_open_orders(self.config.symbol))
        ok, reason = self.risk.check(
            equity_usdt=equity,
            base_position=bal["base"],
            open_orders=open_n,
            proposed_side=paired["side"],
            proposed_amount=paired["amount"],
        )
        if not ok:
            logger.warning("blocked paired order: %s", reason)
            return

        self.exchange.create_limit_order(
            self.config.symbol,
            paired["side"],
            paired["amount"],
            paired["price"],
            level_index=paired["level_index"],
        )
        logger.info(
            "placed paired %s @ %.2f (level %s)",
            paired["side"],
            paired["price"],
            paired["level_index"],
        )

    def _write_status(self, price: float, extra: dict[str, Any] | None = None) -> None:
        bal = self.exchange.fetch_balance()
        try:
            open_orders = self.exchange.fetch_open_orders(self.config.symbol)
        except Exception:
            logger.debug("open orders unavailable", exc_info=True)
            open_orders = []
        equity = float(self.equity_usdt(price))
        start_eq = float(self.risk.state.starting_equity_usdt or 0.0)
        session_pnl = equity - start_eq if start_eq > 0 else 0.0
        realized = float(self.risk.state.realized_pnl_usdt or 0.0)
        if self._momentum_enabled and abs(self._mom_state.realized_pnl) > abs(realized):
            realized = float(self._mom_state.realized_pnl)
        strategy = (
            "volume_gen"
            if self._vg_cfg.enabled
            else (
                "smart_grid"
                if self._smart_grid_enabled
                else (
                    "momentum"
                    if self._momentum_enabled
                    else ("market_maker" if self._mm_enabled else "grid")
                )
            )
        )
        payload: dict[str, Any] = {
            "mode": "paper" if self.config.paper else "live",
            "symbol": self.config.symbol,
            "running": self._running,
            "price": price,
            "cycle": self._cycle,
            "fills": self._fills,
            "base": bal["base"],
            "quote": bal["quote"],
            "equity_usdt": equity,
            "equity": equity,
            "starting_equity_usdt": start_eq,
            "session_pnl_usdt": session_pnl,
            "open_orders": len(open_orders),
            "grid_levels": len(self.levels),
            "lower": self.config.grid.lower_price,
            "upper": self.config.grid.upper_price,
            "order_size": self.config.grid.order_size,
            "risk_halted": self.risk.state.halted,
            "halt_reason": self.risk.state.halt_reason,
            "realized_pnl_usdt": realized,
            "kill_switch": self.config.risk.kill_switch,
            "strategy": strategy,
            "market_source": self.config.market_source,
        }
        if self._vg_cfg.enabled:
            payload["volume_gen"] = self._vg_status()
        if self._momentum_enabled and "momentum" not in (extra or {}):
            try:
                payload["momentum"] = momentum_status(
                    self._mom_state,
                    self._mom_cfg,
                    price,
                    float(bal.get("base") or 0.0),
                )
            except Exception:
                logger.debug("momentum status unavailable", exc_info=True)
        if getattr(self, "_hot_cfg", None) is not None:
            try:
                payload["hot_scanner"] = hot_status(self._hot_state, self._hot_cfg)
            except Exception:
                logger.debug("hot scanner status unavailable", exc_info=True)
        try:
            ledger = list_trades(trades_path_from_status(self.config.status_path), limit=20)
            summary = ledger.get("summary") or {}
            payload["last_trade"] = summary.get("last_trade")
            payload["trade_summary"] = summary
            payload["recent_trades"] = ledger.get("trades") or []
            payload["fees_usdt"] = float(summary.get("fees_total") or 0.0)
            payload["trade_count"] = int(summary.get("count") or 0)
        except OSError:
            payload["last_trade"] = None
            payload["trade_summary"] = None
            payload["recent_trades"] = []
            payload["fees_usdt"] = 0.0
            payload["trade_count"] = 0
        if extra:
            payload.update(extra)
        # Recompute PnL fields after extra merge (momentum may update realized)
        if self._momentum_enabled:
            mom = payload.get("momentum") or {}
            if mom.get("realized_pnl") is not None:
                payload["realized_pnl_usdt"] = float(mom.get("realized_pnl") or 0.0)
            payload["unrealized_bps"] = mom.get("unrealized_bps")
            payload["entry_px"] = mom.get("entry_px")
        eq2 = float(payload.get("equity_usdt") or equity)
        if start_eq > 0:
            payload["session_pnl_usdt"] = eq2 - start_eq
        if self._mm_enabled and "market_maker" not in payload:
            try:
                payload["market_maker"] = self._mm_status()
            except Exception:
                logger.debug("mm status unavailable", exc_info=True)
        write_status(self.config.status_path, payload)

    def _run_volume_gen_once(self) -> None:
        self._cycle += 1
        try:
            book = fetch_orderbook_for_symbol(
                self.config.symbol,
                market_source=self.config.market_source,
                limit=5,
            )
        except Exception as exc:
            logger.warning("orderbook fetch failed: %s", exc)
            price = self.exchange.fetch_ticker_price(self.config.symbol)
            self._vg_state.last_skip_reason = f"book_error:{exc}"
            self._write_status(price)
            return

        price = float(book.get("mid") or book.get("best_ask") or book.get("best_bid") or 0)
        if price <= 0:
            price = self.exchange.fetch_ticker_price(self.config.symbol)
        elif self.config.paper and hasattr(self.exchange, "set_price"):
            self.exchange.set_price(price)  # type: ignore[attr-defined]

        bal = self.exchange.fetch_balance()
        equity = bal["quote"] + bal["base"] * price
        ok, reason = self.risk.check(
            equity_usdt=equity,
            base_position=bal["base"],
            open_orders=0,
        )
        if not ok and self.risk.state.halted:
            logger.error("halted: %s", reason)
            self._write_status(price, {"halted": True})
            self._running = False
            return

        def _refresh() -> dict[str, Any]:
            return fetch_orderbook_for_symbol(
                self.config.symbol,
                market_source=self.config.market_source,
                limit=5,
            )

        orders = evaluate_and_trade(
            exchange=self.exchange,
            symbol=self.config.symbol,
            book=book,
            cfg=self._vg_cfg,
            state=self._vg_state,
            # Paper: no mid-flight refresh (instant). Live: re-check before leg 2.
            refresh_book=None if self.config.paper else _refresh,
        )
        for order in orders:
            if order.filled > 0:
                self._fills += 1
                self._record_fill(order, strategy="volume_gen")

        self._write_status(price)
        if self._cycle % 12 == 0:
            logger.info(
                "vg cycle=%d price=%.6f spread=%s rts=%d latency=%sms skip=%s",
                self._cycle,
                price,
                self._vg_state.last_spread_pct,
                self._vg_state.round_trips,
                self._vg_state.last_latency_ms,
                self._vg_state.last_skip_reason or "ok",
            )

    def _mm_book_ctx(self, mid: float) -> dict[str, Any]:
        """Depth + public tape + Bybit lead context for flow-aware quotes."""
        out: dict[str, Any] = {
            "imbalance": 0.0,
            "best_bid": None,
            "best_ask": None,
            "bid_qty": 0.0,
            "ask_qty": 0.0,
            "trade_flow": 0.0,
            "large_flow": 0.0,
            "bybit_mid": None,
        }
        try:
            book = fetch_orderbook_for_symbol(
                self.config.symbol,
                market_source=self.config.market_source,
                limit=20,
            )
            bids = book.get("bids") or []
            asks = book.get("asks") or []
            out["imbalance"] = book_imbalance(bids, asks, depth=10)
            bb = book.get("best_bid")
            ba = book.get("best_ask")
            if bb is None and bids:
                bb = float(bids[0]["price"] if isinstance(bids[0], dict) else bids[0][0])
            if ba is None and asks:
                ba = float(asks[0]["price"] if isinstance(asks[0], dict) else asks[0][0])
            out["best_bid"] = float(bb) if bb is not None else None
            out["best_ask"] = float(ba) if ba is not None else None
            if bids:
                out["bid_qty"] = float(
                    bids[0]["qty"] if isinstance(bids[0], dict) else bids[0][1]
                )
            if asks:
                out["ask_qty"] = float(
                    asks[0]["qty"] if isinstance(asks[0], dict) else asks[0][1]
                )
        except Exception:
            logger.debug("mm book unavailable", exc_info=True)
        if self.config.market_source != "alpha":
            try:
                tape = fetch_recent_trades(self.config.symbol, limit=80)
                flow = summarize_trade_flow(tape)
                out["trade_flow"] = float(flow.get("flow") or 0.0)
                out["large_flow"] = float(flow.get("large_flow") or 0.0)
            except Exception:
                logger.debug("mm tape unavailable", exc_info=True)
        if self._mm_cfg.bybit_lead or self._momentum_enabled:
            try:
                bb = fetch_bybit_mid(self.config.symbol)
                out["bybit_mid"] = float(bb["mid"])
            except Exception:
                logger.debug("bybit lead unavailable", exc_info=True)
        return out

    def _mm_compute(self, mid: float, inv: float) -> list[dict[str, Any]]:
        ctx = self._mm_book_ctx(mid)
        return compute_quotes(
            mid=mid,
            inventory=inv,
            cfg=self._mm_cfg,
            state=self._mm_state,
            imbalance=float(ctx["imbalance"]),
            best_bid=ctx["best_bid"],
            best_ask=ctx["best_ask"],
            bid_qty=float(ctx["bid_qty"]),
            ask_qty=float(ctx["ask_qty"]),
            trade_flow=float(ctx["trade_flow"]),
            large_flow=float(ctx["large_flow"]),
            bybit_mid=ctx.get("bybit_mid"),
        )

    def _mm_status(self) -> dict[str, Any]:
        mid = self._current_price()
        bal = self.exchange.fetch_balance()
        return mm_status_dict(self._mm_cfg, self._mm_state, bal["base"], mid)

    def _mm_requote(self, *, force: bool = False) -> None:
        mid = self._current_price()
        update_vol(self._mm_state, mid, self._mm_cfg)
        bal = self.exchange.fetch_balance()
        inv = float(bal.get("base") or 0.0)
        quote_free = float(bal.get("quote_free", bal.get("quote") or 0.0))
        quotes = self._mm_compute(mid, inv)
        # Cap buy budget toward regime target inventory
        target = self._mm_cfg.max_inventory * _regime_target_frac(
            self._mm_cfg, self._mm_state.regime
        )
        open_orders = self.exchange.fetch_open_orders(self.config.symbol)
        if not force and not should_requote(
            mid=mid,
            new_quotes=quotes,
            open_orders=open_orders,
            cfg=self._mm_cfg,
            state=self._mm_state,
        ):
            self._mm_state.last_skip = "hold quotes"
            self._write_status(
                mid,
                {"strategy": "market_maker", "market_maker": self._mm_status()},
            )
            return

        if open_orders and hasattr(self.exchange, "cancel_all"):
            self.exchange.cancel_all(self.config.symbol)  # type: ignore[attr-defined]
            open_orders = []
            # After cancel, free balances unlock — requote against full book
            bal = self.exchange.fetch_balance()
            inv = float(bal.get("base") or 0.0)
            quote_free = float(bal.get("quote_free", bal.get("quote") or 0.0))
            quotes = self._mm_compute(mid, inv)

        equity = self.equity_usdt(mid)
        # XPL LOT_SIZE step 0.1 — truncate locally before exchange precision
        lot_step = max(float(self._mm_cfg.tick_size), 0.1)  # amount step ≈ 0.1 for alts
        # Prefer exchange step when available
        if hasattr(self.exchange, "_exchange"):
            try:
                market = self.exchange._exchange.market(self.config.symbol)  # type: ignore[attr-defined]
                step = float((market.get("precision") or {}).get("amount") or 0) or None
                if step and step > 0:
                    lot_step = step
            except Exception:
                pass

        def _floor_lot(qty: float) -> float:
            if lot_step <= 0:
                return qty
            return math.floor(qty / lot_step + 1e-12) * lot_step

        # Deploy free quote toward target inventory (leave dust buffer)
        buy_specs = [q for q in quotes if q.get("side") == "buy"]
        raw_buy_notional = sum(
            float(q["amount"]) * float(q["price"]) for q in buy_specs if float(q["price"]) > 0
        )
        # Cap quote deploy — full-book all-in then stop-out was the fee death spiral
        below_target = inv < target * 0.9
        cap = float(getattr(self._mm_cfg, "max_quote_frac", 0.55) or 0.55)
        # Stops / cooloff / underwater NEVER allow buys (Bybit lead must not override)
        if self._mm_state.stop_level in {"soft", "hard", "time", "cooloff", "bear"}:
            quote_frac = 0.0
        elif self._mm_state.pause_buys:
            quote_frac = 0.0
        elif self._mm_state.lead_side == "buy":
            quote_frac = min(cap, 0.45 if below_target else 0.30)
        elif self._mm_state.regime == "bull":
            quote_frac = min(cap, 0.45 if below_target else 0.30)
        elif self._mm_state.regime == "bear":
            quote_frac = 0.10
        else:
            quote_frac = min(cap, 0.40 if below_target else 0.25)
        quote_budget = max(0.0, quote_free * quote_frac)
        # Also don't buy more than remaining room to max_inventory
        room_to_target = max(0.0, self._mm_cfg.max_inventory - inv)
        if mid > 0 and room_to_target * mid < quote_budget:
            quote_budget = max(0.0, room_to_target * mid * 0.98)
        if buy_specs and raw_buy_notional > 0 and quote_budget > 0:
            scale = quote_budget / raw_buy_notional
            # Cap scale-up so a single level stays within inventory room
            room = max(0.0, self._mm_cfg.max_inventory - inv)
            for q in buy_specs:
                amt = float(q["amount"]) * scale
                q["amount"] = max(0.0, amt)
            total_buy_amt = sum(float(q["amount"]) for q in buy_specs)
            if room > 0 and total_buy_amt > room:
                inv_scale = room / total_buy_amt
                for q in buy_specs:
                    q["amount"] = float(q["amount"]) * inv_scale

        for spec in quotes:
            side = spec["side"]
            amount = float(spec["amount"])
            price = float(spec["price"])
            if side == "buy" and quote_free < amount * price:
                # Scale down to available quote
                amount = max(0.0, (quote_free * 0.98) / price) if price > 0 else 0.0
            if side == "sell":
                base_free = float(bal.get("base_free", bal.get("base") or 0.0))
                amount = min(amount, base_free)
            amount = _floor_lot(amount)
            if amount < lot_step - 1e-12:
                continue  # dust / below LOT_SIZE
            if amount * price < 5.0:
                continue  # Binance min notional
            ok, reason = self.risk.check(
                equity_usdt=equity,
                base_position=inv,
                open_orders=len(open_orders),
                proposed_side=side,
                proposed_amount=amount,
            )
            if not ok:
                logger.warning("mm skip %s: %s", side, reason)
                continue
            try:
                # post-only when supported (live Binance)
                try:
                    order = self.exchange.create_limit_order(
                        self.config.symbol,
                        side,
                        amount,
                        price,
                        level_index=spec.get("level_index"),
                        post_only=True,  # type: ignore[call-arg]
                    )
                except TypeError:
                    order = self.exchange.create_limit_order(
                        self.config.symbol,
                        side,
                        amount,
                        price,
                        level_index=spec.get("level_index"),
                    )
                open_orders.append(order)
                if side == "buy":
                    quote_free -= amount * price
                    inv += amount  # track pending inventory for risk on later buys
                else:
                    inv -= amount
                    if "base_free" in bal:
                        bal["base_free"] = float(bal["base_free"]) - amount
            except Exception:
                logger.exception("mm place %s @ %s failed", side, price)
                continue

        self._write_status(
            mid,
            {"strategy": "market_maker", "market_maker": self._mm_status()},
        )

    def _run_market_maker_once(self) -> None:
        self._cycle += 1
        self._mm_state.cycles_since_fill += 1
        mid = self._current_price()
        update_vol(self._mm_state, mid, self._mm_cfg)
        bal = self.exchange.fetch_balance()
        equity = self.equity_usdt(mid)
        open_orders = self.exchange.fetch_open_orders(self.config.symbol)
        ok, reason = self.risk.check(
            equity_usdt=equity,
            base_position=bal["base"],
            open_orders=len(open_orders),
        )
        if not ok and self.risk.state.halted:
            logger.error("halted: %s — canceling open orders", reason)
            if hasattr(self.exchange, "cancel_all"):
                self.exchange.cancel_all(self.config.symbol)  # type: ignore[attr-defined]
            self._write_status(
                mid,
                {
                    "halted": True,
                    "strategy": "market_maker",
                    "market_maker": self._mm_status(),
                },
            )
            self._running = False
            return

        fills = self.exchange.poll_fills(self.config.symbol)
        got_fill = False
        for fill in fills:
            self._fills += 1
            got_fill = True
            amt = float(fill.filled or fill.amount)
            note_fill(
                self._mm_state,
                side=str(fill.side),
                price=float(fill.price),
                amount=amt,
                mid=mid,
            )
            self._record_fill(fill, strategy="market_maker")
            logger.info(
                "mm fill %s %.4f @ %.8f avg_cost=%.8f rts=%d",
                fill.side,
                amt,
                float(fill.price),
                self._mm_state.avg_cost,
                self._mm_state.round_trips,
            )

        # Pre-compute once so stop_level / Bybit lead are fresh before requote
        self._mm_compute(mid, float(bal.get("base") or 0.0))
        # Only HARD stop forces cancel/replace; soft waits for fee-aware breakeven
        force_stop = self._mm_state.stop_level == "hard"
        lead_flip = self._mm_state.lead_side != self._last_lead_side
        if lead_flip and self._mm_state.lead_side:
            logger.info(
                "bybit lead=%s basis=%.1fbps ret=%.1fbps bybit=%.8f binance=%.8f",
                self._mm_state.lead_side,
                self._mm_state.bybit_basis_bps,
                self._mm_state.bybit_ret_bps,
                float(self._mm_state.bybit_mid or 0),
                mid,
            )
        self._last_lead_side = self._mm_state.lead_side
        if self._mm_state.vol_brake:
            logger.warning("vol brake sigma=%.5f — cancel quotes", self._mm_state.sigma)
            if hasattr(self.exchange, "cancel_all"):
                self.exchange.cancel_all(self.config.symbol)  # type: ignore[attr-defined]
        if self._mm_state.stop_level == "soft":
            logger.info(
                "soft-stop unrealized=%.1fbps — hold for breakeven+fee asks (no panic sell)",
                self._mm_state.unrealized_bps,
            )
        elif force_stop:
            logger.warning(
                "HARD stop-loss unrealized=%.1fbps — forcing flatten",
                self._mm_state.unrealized_bps,
            )
        else:
            # Dust/flat: ensure stale avg_cost cannot block new bids
            base_now = float(bal.get("base") or 0.0)
            if base_now * mid < 5.0 and self._mm_state.avg_cost > 0:
                self._mm_state.avg_cost = 0.0
                self._mm_state.inv_base = 0.0
                self._mm_state.stop_level = ""
        self._mm_requote(
            force=got_fill or force_stop or lead_flip or self._mm_state.vol_brake
        )
        if self._cycle % 12 == 0:
            st = self._mm_status()
            logger.info(
                "mm cycle=%d mid=%.8f sigma=%.5f inv=%.4f bid=%s ask=%s open=%d fills=%d",
                self._cycle,
                mid,
                st["sigma"],
                st["inventory"],
                st["best_bid"],
                st["best_ask"],
                len(open_orders),
                self._fills,
            )

    def _persist_active_symbol(self, symbol: str) -> None:
        """Remember auto-switched pair across restarts (without rewriting secrets .env)."""
        try:
            from pathlib import Path

            path = Path(self.config.status_path).resolve().parent / "active_symbol.txt"
            path.write_text(symbol.strip() + "\n", encoding="utf-8")
        except OSError:
            logger.debug("active_symbol persist failed", exc_info=True)

    def _load_persisted_symbol(self) -> str | None:
        try:
            from pathlib import Path

            path = Path(self.config.status_path).resolve().parent / "active_symbol.txt"
            if not path.exists():
                return None
            sym = path.read_text(encoding="utf-8").strip().upper()
            if "/" not in sym or not sym.endswith("/USDT"):
                return None
            return sym
        except OSError:
            return None

    def _trail_state_path(self) -> "Path":
        from pathlib import Path

        return Path(self.config.status_path).resolve().parent / "sg_trail_state.json"

    def _persist_trail_states(self) -> None:
        """Keep peak/trail SL across restarts so stop keeps ratcheting up."""
        try:
            import json
            from pathlib import Path

            out: dict[str, Any] = {}
            for sym, st in self._sg_book.pairs.items():
                if float(st.entry_px or 0) <= 0:
                    continue
                out[sym] = {
                    "entry_px": float(st.entry_px),
                    "entry_ts": float(st.entry_ts or 0),
                    "entry_is_seed": bool(st.entry_is_seed),
                    "peak_px": float(st.peak_px or 0),
                    "peak_bps": float(st.peak_bps or 0),
                    "trail_sl_px": float(st.trail_sl_px or 0),
                    "trail_armed": bool(st.trail_armed),
                    "last_exit_ts": float(st.last_exit_ts or 0),
                }
            path = self._trail_state_path()
            path.write_text(json.dumps(out, indent=0), encoding="utf-8")
        except OSError:
            logger.debug("trail state persist failed", exc_info=True)

    def _load_trail_state(self, symbol: str, state: SmartGridState) -> None:
        """Restore peak/trail for a symbol if memory was wiped (restart/halt)."""
        if float(state.entry_px or 0) > 0 and float(state.peak_px or 0) > 0:
            return
        try:
            import json

            path = self._trail_state_path()
            if not path.exists():
                return
            raw = json.loads(path.read_text(encoding="utf-8"))
            row = raw.get(symbol) or {}
            entry = float(row.get("entry_px") or 0)
            peak = float(row.get("peak_px") or 0)
            sl = float(row.get("trail_sl_px") or 0)
            if entry <= 0 or peak <= 0:
                return
            state.entry_px = entry
            state.entry_ts = float(row.get("entry_ts") or time.time())
            state.entry_is_seed = bool(row.get("entry_is_seed") or False)
            state.peak_px = peak
            state.peak_bps = float(row.get("peak_bps") or 0)
            state.trail_sl_px = sl if sl > 0 else peak * (
                1.0 - float(self._sg_cfg.trail_sl_bps or 25.0) / 10_000
            )
            state.trail_armed = bool(row.get("trail_armed") or False)
            state.last_exit_ts = float(row.get("last_exit_ts") or 0)
            logger.info(
                "restored trail %s entry=%.6g peak=%.6g sl=%.6g armed=%s",
                symbol,
                state.entry_px,
                state.peak_px,
                state.trail_sl_px,
                state.trail_armed,
            )
        except Exception:
            logger.debug("trail state load failed", exc_info=True)

    def _switch_trading_symbol(self, new_symbol: str, reason: str) -> None:
        """Safely move momentum bot to another Binance spot USDT pair (flat only)."""
        old = self.config.symbol
        if new_symbol == old:
            return
        if hasattr(self.exchange, "cancel_all"):
            try:
                self.exchange.cancel_all(old)  # type: ignore[attr-defined]
            except Exception:
                logger.debug("cancel_all on switch failed", exc_info=True)
        self.config.symbol = new_symbol
        if isinstance(self.exchange, BinanceExchange):
            base, quote = new_symbol.split("/")
            self.exchange.base_asset = base
            self.exchange.quote_asset = quote
        elif isinstance(self.exchange, PaperExchange):
            # Paper: jump to a fresh mid for the new name
            self.exchange.price = max(1e-8, float(self.exchange.price))
        # Reset signal state; keep realized session PnL
        realized = float(self._mom_state.realized_pnl)
        self._mom_state = MomentumState(realized_pnl=realized)
        self._mm_state = MMState()
        self._hot_state.current_symbol = new_symbol
        self._hot_state.last_switch_ts = time.time()
        self._hot_state.last_reason = reason
        self._persist_active_symbol(new_symbol)
        logger.info("HOT PAIR SWITCH %s → %s (%s)", old, new_symbol, reason)

    def _maybe_hot_pair_switch(self, *, mid: float, inv: float) -> bool:
        """Scan/switch hot volume pairs. Returns True if symbol changed this cycle."""
        if not self._hot_cfg.enabled:
            return False
        flat = inv * mid < self._mom_cfg.min_notional
        new_sym, reason = maybe_pick_switch(
            self._hot_state,
            self._hot_cfg,
            current_symbol=self.config.symbol,
            flat=flat,
            force_scan=flat,
        )
        self._hot_state.last_reason = reason
        if new_sym and flat:
            self._switch_trading_symbol(new_sym, reason)
            return True
        return False

    def _hot_should_block_buy(self) -> bool:
        """Avoid rebuying a cold pair (e.g. XPL) when hotter names exist."""
        if not self._hot_cfg.enabled or not self._hot_cfg.block_cold_rebuy:
            return False
        if not self._hot_state.top:
            return False
        return not current_is_hot(self._hot_state, self.config.symbol, top_n=5)

    def _hot_should_rotate_sell(self, *, mid: float, inv: float) -> bool:
        """Sell a cold bag so we can switch (user: XPL thaka switch hoy nai)."""
        if not self._hot_cfg.enabled or not self._hot_cfg.rotate_cold_position:
            return False
        if inv * mid < self._mom_cfg.min_notional:
            return False
        if not self._hot_state.top:
            return False
        best = self._hot_state.top[0]
        if best.symbol == self.config.symbol:
            return False
        if current_is_hot(self._hot_state, self.config.symbol, top_n=3):
            return False
        # Don't cut a strong winner just to rotate
        entry = float(self._mom_state.entry_px or 0.0)
        if entry > 0 and mid > 0:
            u_bps = (mid - entry) / entry * 10_000
            if u_bps >= self._mom_cfg.take_profit_bps * 0.6:
                return False
        return best.score >= self._hot_cfg.min_hot_score

    def _run_momentum_once(self) -> None:
        """Directional IOC: follow Bybit+tape+book → market buy/sell."""
        self._cycle += 1
        mid = self._current_price()
        bal = self.exchange.fetch_balance()
        inv0 = float(bal.get("base") or 0.0)
        if self._maybe_hot_pair_switch(mid=mid, inv=inv0):
            # Symbol changed — refresh price/balance for new market this cycle
            mid = self._current_price()
            bal = self.exchange.fetch_balance()
        equity = self.equity_usdt(mid)
        open_orders = self.exchange.fetch_open_orders(self.config.symbol)
        ok, reason = self.risk.check(
            equity_usdt=equity,
            base_position=float(bal.get("base") or 0.0),
            open_orders=len(open_orders),
        )
        if not ok and self.risk.state.halted:
            logger.error("momentum halted: %s", reason)
            if hasattr(self.exchange, "cancel_all"):
                self.exchange.cancel_all(self.config.symbol)  # type: ignore[attr-defined]
            self._write_status(
                mid,
                {
                    "strategy": "momentum",
                    "halted": True,
                    "halt_reason": self.risk.state.halt_reason,
                    "momentum": momentum_status(
                        self._mom_state,
                        self._mom_cfg,
                        mid,
                        float(bal.get("base") or 0.0),
                    ),
                },
            )
            self._running = False
            return

        if open_orders and hasattr(self.exchange, "cancel_all"):
            self.exchange.cancel_all(self.config.symbol)  # type: ignore[attr-defined]

        inv = float(bal.get("base") or 0.0)
        quote_free = float(bal.get("quote_free", bal.get("quote") or 0.0))
        momentum_update_vol(self._mom_state, mid)

        ctx = self._mm_book_ctx(mid)
        try:
            venue_mids = fetch_multi_venue_mids(self.config.symbol)
        except Exception:
            logger.debug("multi-venue fetch failed", exc_info=True)
            venue_mids = {}
        if not venue_mids and ctx.get("bybit_mid"):
            venue_mids = {"bybit": float(ctx["bybit_mid"])}
        update_multi_venue(
            self._mom_state,
            binance_mid=mid,
            venue_mids=venue_mids,
            cfg=self._mom_cfg,
        )

        # Local trend from MM dual-EMA helper state (lightweight)
        update_vol(self._mm_state, mid, self._mm_cfg)
        from .market_maker import update_trend

        regime = update_trend(
            self._mm_state, mid, self._mm_cfg, float(ctx.get("imbalance") or 0.0)
        )
        score = fuse_score(
            self._mom_state,
            flow=float(ctx.get("trade_flow") or 0.0) * 0.6
            + float(ctx.get("large_flow") or 0.0) * 0.4,
            imbalance=float(ctx.get("imbalance") or 0.0),
            trend_bps=float(self._mm_state.trend_bps),
            cfg=self._mom_cfg,
        )
        self._mom_state.regime = regime

        action, reason, size = momentum_decide(
            self._mom_state,
            mid=mid,
            inventory=inv,
            quote_free=quote_free,
            equity=equity,
            cfg=self._mom_cfg,
            score=score,
        )
        # Hot-pair policy: don't keep rebuying cold XPL; rotate out to switch
        if action == "buy" and self._hot_should_block_buy():
            best = (self._hot_state.top or [None])[0]
            tip = best.symbol if best else "?"
            action, reason, size = "hold", f"await_hot_pair_{tip}", 0.0
        elif action in {"hold", "buy"} and self._hot_should_rotate_sell(mid=mid, inv=inv):
            best = self._hot_state.top[0]
            action, reason, size = "sell", f"rotate_to_{best.symbol}", inv

        tick = self._resolve_tick_size(mid)
        self._mom_cfg.tick_size = tick
        # Coarse-tick pairs (BANK 100bps/tick) make bps stops meaningless — refuse buys
        if action == "buy" and sg_tick_bps(tick, mid) > float(
            getattr(self._hot_cfg, "max_tick_bps", 10) or 10
        ):
            action, reason, size = (
                "hold",
                f"tick_too_coarse_{sg_tick_bps(tick, mid):.1f}bps",
                0.0,
            )
        self._mom_state.last_reason = reason

        best_bid = ctx.get("best_bid") or mid * 0.999
        best_ask = ctx.get("best_ask") or mid * 1.001

        if action == "buy" and size > 0 and hasattr(self.exchange, "create_taker_order"):
            # Thin XPL book: IOC at ask + slip (old +2 ticks → dust partials ~$5)
            slip = max(float(best_ask) * self._mom_cfg.ioc_slip_bps / 10_000.0, 8 * tick)
            px = float(best_ask) + slip
            try:
                size = math.floor(size * 10) / 10
                target = size
                filled_total = 0.0
                vwap_num = 0.0
                if size * px >= self._mom_cfg.min_notional:
                    for attempt in range(2):
                        order = self.exchange.create_taker_order(
                            self.config.symbol, "buy", size, px
                        )
                        filled = float(order.filled or 0.0)
                        if filled <= 0:
                            break
                        filled_total += filled
                        vwap_num += float(order.price) * filled
                        self._fills += 1
                        self._record_fill(order, strategy="momentum")
                        remain = target - filled_total
                        if remain * px < self._mom_cfg.min_notional:
                            break
                        # Top-up once if partial (common on thin alts)
                        size = math.floor(remain * 10) / 10
                        px = px + slip
                        bal_q = self.exchange.fetch_balance()
                        qf = float(bal_q.get("quote_free", bal_q.get("quote") or 0.0))
                        if qf < self._mom_cfg.min_notional:
                            break
                    if filled_total > 0:
                        fill_px = vwap_num / filled_total
                        note_momentum_fill(
                            self._mom_state,
                            side="buy",
                            price=fill_px,
                            amount=filled_total,
                            cfg=self._mom_cfg,
                        )
                        logger.info(
                            "momentum BUY %.1f @ %.8f score=%.2f reason=%s target=%.1f",
                            filled_total,
                            fill_px,
                            score,
                            reason,
                            target,
                        )
                    else:
                        logger.info("momentum buy IOC unfilled reason=%s", reason)
            except Exception:
                logger.exception("momentum buy failed")

        elif action == "sell" and size > 0 and hasattr(self.exchange, "create_taker_order"):
            slip = max(float(best_bid) * self._mom_cfg.ioc_slip_bps / 10_000.0, 8 * tick)
            px = max(tick, float(best_bid) - slip)
            try:
                size = math.floor(min(size, inv) * 10) / 10
                if size * px >= self._mom_cfg.min_notional:
                    order = self.exchange.create_taker_order(
                        self.config.symbol, "sell", size, px
                    )
                    filled = float(order.filled or 0.0)
                    if filled > 0:
                        fill_px = float(order.price)
                        prev_pnl = float(self._mom_state.realized_pnl)
                        note_momentum_fill(
                            self._mom_state,
                            side="sell",
                            price=fill_px,
                            amount=filled,
                            cfg=self._mom_cfg,
                        )
                        delta = float(self._mom_state.realized_pnl) - prev_pnl
                        if abs(delta) > 0:
                            self.risk.record_realized_pnl(delta)
                        self._fills += 1
                        self._record_fill(order, strategy="momentum")
                        logger.info(
                            "momentum SELL %.1f @ %.8f score=%.2f reason=%s pnl=%.4f",
                            filled,
                            fill_px,
                            score,
                            reason,
                            self._mom_state.realized_pnl,
                        )
                    else:
                        logger.info("momentum sell IOC unfilled reason=%s", reason)
            except Exception:
                logger.exception("momentum sell failed")

        bal2 = self.exchange.fetch_balance()
        self._write_status(
            mid,
            {
                "strategy": "momentum",
                "momentum": momentum_status(
                    self._mom_state,
                    self._mom_cfg,
                    mid,
                    float(bal2.get("base") or 0.0),
                ),
                "equity": self.equity_usdt(mid),
            },
        )
        if self._cycle % 10 == 0:
            logger.info(
                "mom cycle=%d mid=%.8f score=%.2f inv=%.1f reason=%s trades=%d pnl=%.4f",
                self._cycle,
                mid,
                score,
                float(bal2.get("base") or 0.0),
                reason,
                self._mom_state.trades,
                self._mom_state.realized_pnl,
            )

    def _resolve_tick_size(self, mid: float, symbol: str | None = None) -> float:
        sym = symbol or self.config.symbol
        tick = float(self._mom_cfg.tick_size or 0.0) if sym == self.config.symbol else 0.0
        if hasattr(self.exchange, "fetch_tick_size"):
            try:
                t = float(self.exchange.fetch_tick_size(sym))  # type: ignore[attr-defined]
                if t > 0:
                    tick = t
            except Exception:
                logger.debug("tick fetch failed %s", sym, exc_info=True)
        if tick <= 0:
            tick = max(mid * 1e-4, 1e-8)
        return tick

    def _bal_for_symbol(self, symbol: str) -> dict[str, float]:
        if hasattr(self.exchange, "fetch_balance_for_symbol"):
            try:
                return self.exchange.fetch_balance_for_symbol(symbol)  # type: ignore[attr-defined]
            except Exception:
                logger.debug("balance_for_symbol failed", exc_info=True)
        # Fallback: only accurate for primary symbol
        if symbol == self.config.symbol:
            return self.exchange.fetch_balance()
        return {"base": 0.0, "quote": 0.0, "base_free": 0.0, "quote_free": 0.0}

    def _price_for_symbol(self, symbol: str) -> float:
        if symbol == self.config.symbol:
            return self._current_price()
        return float(self.exchange.fetch_ticker_price(symbol))

    def _quote_grid_on_symbol(
        self,
        *,
        symbol: str,
        state: SmartGridState,
        budget_usdt: float,
        levels: int,
        quote_free: float,
        equity: float,
    ) -> tuple[int, dict[str, Any]]:
        """Cancel+requote one symbol's post-only ladder. Returns (placed, row)."""
        mid = self._price_for_symbol(symbol)
        tick = self._resolve_tick_size(mid, symbol)
        bal = self._bal_for_symbol(symbol)
        inv = float(bal.get("base") or 0.0)
        state.symbol = symbol
        # Restore peak/trail from disk before seeding (survives halt/restart)
        if inv * mid >= self._sg_cfg.min_notional:
            self._load_trail_state(symbol, state)
        # Seed entry from last buy fill (exact SL base). Mid-only = orphan → flatten.
        if inv * mid >= self._sg_cfg.min_notional and state.entry_px <= 0:
            entry = 0.0
            # 1) local ledger
            try:
                ledger = list_trades(
                    trades_path_from_status(self.config.status_path), limit=120
                )
                for t in reversed(ledger.get("trades") or []):
                    if str(t.get("symbol") or "") != symbol:
                        continue
                    if str(t.get("side") or "").lower() != "buy":
                        continue
                    px = float(t.get("price") or 0.0)
                    if px > 0:
                        entry = px
                        break
            except OSError:
                pass
            # 2) exchange myTrades fallback (orphan bags often missing from ledger)
            if entry <= 0 and hasattr(self.exchange, "_exchange"):
                try:
                    raw = self.exchange._exchange.fetch_my_trades(  # type: ignore[attr-defined]
                        symbol, limit=30
                    )
                    for t in reversed(raw or []):
                        if str(t.get("side") or "").lower() != "buy":
                            continue
                        px = float(t.get("price") or 0.0)
                        if px > 0:
                            entry = px
                            break
                except Exception:
                    logger.debug("myTrades seed %s failed", symbol, exc_info=True)
            trail = float(self._sg_cfg.trail_sl_bps or 25.0)
            if entry > 0:
                state.entry_px = entry
                state.entry_is_seed = False
                state.peak_px = max(float(state.peak_px or 0.0), entry, mid)
                state.trail_sl_px = max(
                    float(state.trail_sl_px or 0.0),
                    state.peak_px * (1.0 - trail / 10_000),
                )
            else:
                state.entry_px = mid
                state.entry_is_seed = True
                state.peak_px = max(float(state.peak_px or 0.0), mid)
                state.trail_sl_px = max(
                    float(state.trail_sl_px or 0.0),
                    mid * (1.0 - trail / 10_000),
                )
            state.entry_ts = time.time()
        prev_peak = float(state.peak_px or 0.0)
        prev_sl = float(state.trail_sl_px or 0.0)
        min_n = float(self._sg_cfg.min_notional)
        if hasattr(self.exchange, "fetch_min_notional"):
            try:
                min_n = max(min_n, float(self.exchange.fetch_min_notional(symbol)))  # type: ignore[attr-defined]
            except Exception:
                pass
        # Shrink level count so each rung clears exchange min notional (+5% buffer)
        safe_levels = max(1, int(budget_usdt // (min_n * 1.05))) if budget_usdt > 0 else levels
        levels = max(1, min(levels, safe_levels))
        ok_sym, why = symbol_tradeable(mid, tick, self._sg_cfg)
        if not ok_sym:
            state.last_reason = why
            if hasattr(self.exchange, "cancel_all"):
                try:
                    self.exchange.cancel_all(symbol)  # type: ignore[attr-defined]
                except Exception:
                    pass
            return 0, smart_grid_status(state, self._sg_cfg, mid, inv)

        desired = plan_grid(
            mid=mid,
            inventory=inv,
            quote_free=quote_free,
            equity=equity,
            tick_size=tick,
            cfg=self._sg_cfg,
            state=state,
            budget_usdt=budget_usdt,
            levels_override=levels,
            min_notional=min_n,
        )
        # Prove trail ratchets with pump (user audit)
        if (
            inv * mid >= min_n
            and float(state.peak_px or 0) > prev_peak * 1.00005
        ):
            logger.info(
                "trail ratchet %s peak %.6g→%.6g sl %.6g→%.6g mid=%.6g",
                symbol,
                prev_peak,
                float(state.peak_px),
                prev_sl,
                float(state.trail_sl_px),
                mid,
            )
        if inv * mid >= self._sg_cfg.min_notional * 0.35:
            self._persist_trail_states()
        if desired and desired[0].get("taker") and desired[0]["side"] == "sell":
            if hasattr(self.exchange, "cancel_all"):
                self.exchange.cancel_all(symbol)  # type: ignore[attr-defined]
            d0 = desired[0]
            try:
                size = math.floor(float(d0["amount"]) * 1000) / 1000
                reason = str(d0.get("reason") or "stop")
                if size * mid < min_n:
                    logger.warning(
                        "smart_grid STOP skip %s size*mid below min_notional "
                        "(size=%.6g mid=%.6g)",
                        symbol,
                        size,
                        mid,
                    )
                elif hasattr(self.exchange, "create_taker_order"):
                    prev = self.config.symbol
                    self.config.symbol = symbol
                    if isinstance(self.exchange, BinanceExchange):
                        self.exchange.base_asset, self.exchange.quote_asset = symbol.split(
                            "/"
                        )
                    filled_total = 0.0
                    # Aggressive IOC retries — dumps move fast; mid*0.9995 often misses
                    for attempt in range(1, 4):
                        live_mid = self._price_for_symbol(symbol)
                        # Sweep through book: 15 / 35 / 60 bps below mid
                        slip = (15.0, 35.0, 60.0)[attempt - 1]
                        px = live_mid * (1.0 - slip / 10_000)
                        left = size - filled_total
                        if left * live_mid < min_n * 0.5:
                            break
                        order = self.exchange.create_taker_order(
                            symbol, "sell", left, px
                        )
                        got = float(order.filled or 0)
                        if got > 0:
                            filled_total += got
                            self._record_fill(order, strategy="smart_grid")
                            logger.info(
                                "smart_grid RANGE STOP %s sell %.4f "
                                "attempt=%d slip=%.0fbps reason=%s rt_today=%d",
                                symbol,
                                got,
                                attempt,
                                slip,
                                reason,
                                self._sg_book.round_trips_today,
                            )
                        else:
                            logger.warning(
                                "smart_grid STOP IOC unfilled %s attempt=%d "
                                "px=%.6g mid=%.6g left=%.6g reason=%s",
                                symbol,
                                attempt,
                                px,
                                live_mid,
                                left,
                                reason,
                            )
                        bal_left = self._bal_for_symbol(symbol)
                        rem = float(bal_left.get("base") or 0.0)
                        if rem * live_mid < min_n:
                            break
                        size = math.floor(rem * 1000) / 1000
                    if filled_total > 0:
                        self._note_smart_grid_round_trip()
                        # Clear trail so a later rebuy doesn't inherit old peak/SL
                        bal_left = self._bal_for_symbol(symbol)
                        rem = float(bal_left.get("base") or 0.0)
                        if rem * self._price_for_symbol(symbol) < min_n:
                            state.entry_px = 0.0
                            state.peak_px = 0.0
                            state.trail_sl_px = 0.0
                            state.trail_armed = False
                            state.peak_bps = 0.0
                            self._persist_trail_states()
                    self.config.symbol = prev
                    if isinstance(self.exchange, BinanceExchange):
                        self.exchange.base_asset, self.exchange.quote_asset = prev.split(
                            "/"
                        )
            except Exception:
                logger.exception("smart_grid range stop %s failed", symbol)
            bal_now = self._bal_for_symbol(symbol)
            return 0, smart_grid_status(
                state, self._sg_cfg, mid, float(bal_now.get("base") or 0.0)
            )

        if hasattr(self.exchange, "cancel_all"):
            try:
                self.exchange.cancel_all(symbol)  # type: ignore[attr-defined]
            except Exception:
                logger.debug("cancel_all %s failed", symbol, exc_info=True)

        placed = 0
        for d in desired:
            try:
                amt = float(d["amount"])
                px = float(d["price"])
                # Bump size slightly so precision truncation still clears NOTIONAL
                if amt * px < min_n * 1.02:
                    amt = (min_n * 1.05) / max(px, 1e-12)
                if amt * px < min_n:
                    continue
                self.exchange.create_limit_order(
                    symbol,
                    str(d["side"]),
                    amt,
                    px,
                    level_index=int(d.get("level") or 0),
                    post_only=True,
                )
                placed += 1
            except Exception as exc:
                logger.info("smart_grid place %s failed: %s", symbol, exc)
        bal2 = self._bal_for_symbol(symbol)
        row = smart_grid_status(
            state, self._sg_cfg, mid, float(bal2.get("base") or 0.0)
        )
        row["placed"] = placed
        row["budget_usdt"] = budget_usdt
        row["levels"] = levels
        return placed, row

    def _rollover_sg_day(self) -> None:
        from datetime import date

        key = date.today().isoformat()
        if self._sg_book.day_key != key:
            self._sg_book.day_key = key
            self._sg_book.round_trips_today = 0

    def _note_smart_grid_round_trip(self) -> None:
        self._rollover_sg_day()
        self._sg_book.round_trips_today += 1

    def _smart_grid_rt_capped(self) -> bool:
        self._rollover_sg_day()
        cap = int(getattr(self._sg_cfg, "max_round_trips_day", 0) or 0)
        return cap > 0 and self._sg_book.round_trips_today >= cap

    def _run_smart_grid_once(self) -> None:
        """Multi-pair fee-aware grids on concurrent hot names (2×$25 focus)."""
        self._cycle += 1
        self._rollover_sg_day()
        mid = self._current_price()
        bal = self.exchange.fetch_balance()
        quote_free = float(bal.get("quote_free", bal.get("quote") or 0.0))
        equity = self.equity_usdt(mid)

        open_n = len(self.exchange.fetch_open_orders(self.config.symbol))
        ok, reason = self.risk.check(
            equity_usdt=equity,
            base_position=float(bal.get("base") or 0.0),
            open_orders=open_n,
        )
        if not ok and self.risk.state.halted:
            logger.error("smart_grid halted: %s — cancel orders (exits only via trail SL)", reason)
            for sym in list(self._sg_book.pairs.keys()) + [self.config.symbol]:
                if hasattr(self.exchange, "cancel_all"):
                    try:
                        self.exchange.cancel_all(sym)  # type: ignore[attr-defined]
                    except Exception:
                        pass
            # One more bag pass: sell ONLY if trail SL already hit (no forced dump)
            if hasattr(self.exchange, "list_spot_base_holdings"):
                try:
                    holdings = self.exchange.list_spot_base_holdings(  # type: ignore[attr-defined]
                        quote="USDT", min_notional=self._sg_cfg.min_notional
                    )
                except Exception:
                    holdings = []
                for sym, _qty, _mid in holdings[:12]:
                    st = self._sg_book.pairs.get(sym) or SmartGridState(symbol=sym)
                    self._sg_book.pairs[sym] = st
                    try:
                        self._quote_grid_on_symbol(
                            symbol=sym,
                            state=st,
                            budget_usdt=0.0,
                            levels=1,
                            quote_free=quote_free,
                            equity=equity,
                        )
                    except Exception:
                        logger.exception("halt trail-check %s failed", sym)
            self._running = False
            return

        pair_rows: list[dict[str, Any]] = []
        total_placed = 0

        # Priority: free stuck bags across ALL held bases (no-hold / max-hold / SL)
        if hasattr(self.exchange, "list_spot_base_holdings"):
            try:
                holdings = self.exchange.list_spot_base_holdings(  # type: ignore[attr-defined]
                    quote="USDT", min_notional=self._sg_cfg.min_notional
                )
            except Exception:
                holdings = []
                logger.debug("list holdings failed", exc_info=True)
            for sym, _qty, _mid in holdings[:24]:
                st = self._sg_book.pairs.get(sym) or SmartGridState(symbol=sym)
                self._sg_book.pairs[sym] = st
                placed, row = self._quote_grid_on_symbol(
                    symbol=sym,
                    state=st,
                    budget_usdt=0.0,
                    levels=2,
                    quote_free=quote_free,
                    equity=equity,
                )
                row["bag_exit"] = True
                pair_rows.append(row)
                total_placed += placed
            # Refresh quote after possible taker sells
            quote_free = float(
                self.exchange.fetch_balance().get("quote_free")
                or self.exchange.fetch_balance().get("quote")
                or 0.0
            )
            mid = self._current_price()
            equity = self.equity_usdt(mid)

        if self._sg_cfg.multi_enabled and self._hot_cfg.enabled:
            # Only open new buy slots when we have free quote (avoid bag spiral)
            if self._smart_grid_rt_capped():
                self._sg_book.last_reason = (
                    f"daily_rt_cap_{self._sg_book.round_trips_today}"
                )
                hot = []
                logger.info(
                    "smart_grid daily RT cap hit (%d) — exits only",
                    self._sg_book.round_trips_today,
                )
            elif quote_free < self._sg_cfg.min_notional * 1.2:
                self._sg_book.last_reason = f"pause_buys_quote_{quote_free:.2f}"
                hot = []
            else:
                # Never force-scan every cycle — a full 250-pair scan blocks
                # ~20–40s and delays stop checks. Respect HOT_*_SCAN_SEC.
                hot = pick_multi_hot(
                    self._hot_state, self._hot_cfg, force_scan=False
                )
            # Filter coarse ticks before allocating capital
            meta: list[dict[str, Any]] = []
            for p in hot:
                try:
                    if hasattr(self.exchange, "is_market_trading"):
                        if not self.exchange.is_market_trading(p.symbol):  # type: ignore[attr-defined]
                            logger.info("skip hot %s (market_not_trading)", p.symbol)
                            continue
                    px = float(p.last_price or self._price_for_symbol(p.symbol))
                    tick = self._resolve_tick_size(px, p.symbol)
                    ok_t, why_t = symbol_tradeable(px, tick, self._sg_cfg)
                    if not ok_t:
                        logger.info("skip hot %s (%s)", p.symbol, why_t)
                        continue
                    meta.append(
                        {
                            "symbol": p.symbol,
                            "score": p.score,
                            "change_15m_bps": p.change_15m_bps,
                            "vol_ratio_30m": p.vol_ratio_30m,
                        }
                    )
                except Exception:
                    logger.debug("hot filter %s failed", p.symbol, exc_info=True)

            slots = allocate_pair_slots(
                symbols_meta=meta, equity=equity, cfg=self._sg_cfg
            )
            want = {s.symbol for s in slots}

            # Keep inventory on cold pairs until sold (asks only / no new bids)
            for sym, st in list(self._sg_book.pairs.items()):
                if sym in want:
                    continue
                b = self._bal_for_symbol(sym)
                px = self._price_for_symbol(sym)
                inv_n = float(b.get("base") or 0.0) * px
                if inv_n >= self._sg_cfg.min_notional:
                    placed, row = self._quote_grid_on_symbol(
                        symbol=sym,
                        state=st,
                        budget_usdt=0.0,  # no new bids — asks via inventory
                        levels=3,
                        quote_free=quote_free,
                        equity=equity,
                    )
                    row["cold"] = True
                    pair_rows.append(row)
                    total_placed += placed
                else:
                    if hasattr(self.exchange, "cancel_all"):
                        try:
                            self.exchange.cancel_all(sym)  # type: ignore[attr-defined]
                        except Exception:
                            pass
                    del self._sg_book.pairs[sym]

            # Fresh quote free after cancels
            quote_free = float(
                self.exchange.fetch_balance().get("quote_free")
                or self.exchange.fetch_balance().get("quote")
                or 0.0
            )
            for slot in slots:
                st = self._sg_book.pairs.get(slot.symbol) or SmartGridState(
                    symbol=slot.symbol
                )
                self._sg_book.pairs[slot.symbol] = st
                placed, row = self._quote_grid_on_symbol(
                    symbol=slot.symbol,
                    state=st,
                    budget_usdt=slot.budget_usdt,
                    levels=slot.levels,
                    quote_free=quote_free,
                    equity=equity,
                )
                row["rank"] = slot.rank
                row["score"] = slot.score
                row["change_15m_bps"] = slot.change_15m_bps
                row["vol_ratio_30m"] = slot.vol_ratio_30m
                pair_rows.append(row)
                total_placed += placed
                # Reduce remaining free quote estimate for next slot
                quote_free = max(0.0, quote_free - slot.budget_usdt)

            if slots:
                primary = slots[0].symbol
                if primary != self.config.symbol:
                    old = self.config.symbol
                    self.config.symbol = primary
                    if isinstance(self.exchange, BinanceExchange):
                        self.exchange.base_asset, self.exchange.quote_asset = primary.split(
                            "/"
                        )
                    self._hot_state.current_symbol = primary
                    self._persist_active_symbol(primary)
                    logger.info(
                        "MULTI HOT primary %s → %s slots=%s",
                        old,
                        primary,
                        [(s.symbol, s.budget_usdt, s.levels) for s in slots],
                    )
            else:
                # No hot volume+gain names — wait. Do NOT fallback-buy XPL (bag spiral).
                self._sg_book.last_reason = (
                    f"waiting_hot_scan err={self._hot_state.last_error or '-'}"
                    f" reason={self._hot_state.last_reason or '-'}"
                )
                logger.info("multi_grid waiting for hot volume+gain pairs")

            if slots:
                self._sg_book.last_reason = (
                    f"multi_{len(slots)}_placed_{total_placed}_"
                    + ",".join(f"{s.symbol}:{s.budget_usdt:g}" for s in slots)
                )
            mid = self._current_price()
            open_total = 0
            for r in pair_rows:
                sym = str(r.get("symbol") or "")
                if not sym:
                    continue
                try:
                    open_total += len(self.exchange.fetch_open_orders(sym))
                except Exception:
                    pass
            self._write_status(
                mid,
                {
                    "strategy": "smart_grid",
                    "smart_grid": multi_grid_status(
                        self._sg_book, self._sg_cfg, pair_rows
                    ),
                    "hot_scanner": hot_status(self._hot_state, self._hot_cfg),
                    "open_orders": open_total,
                },
            )
            if self._cycle % 5 == 0:
                logger.info(
                    "multi_grid cycle=%d equity=%.2f placed=%d reason=%s",
                    self._cycle,
                    equity,
                    total_placed,
                    self._sg_book.last_reason,
                )
            return

        # ---- single-pair fallback (multi off) ----
        bal = self.exchange.fetch_balance()
        inv0 = float(bal.get("base") or 0.0)
        if self._maybe_hot_pair_switch(mid=mid, inv=inv0):
            mid = self._current_price()
            bal = self.exchange.fetch_balance()
        quote_free = float(bal.get("quote_free", bal.get("quote") or 0.0))
        equity = self.equity_usdt(mid)
        self._sg_state.symbol = self.config.symbol
        placed, row = self._quote_grid_on_symbol(
            symbol=self.config.symbol,
            state=self._sg_state,
            budget_usdt=min(equity * 0.7, quote_free * 0.85),
            levels=self._sg_cfg.levels,
            quote_free=quote_free,
            equity=equity,
        )
        self._write_status(
            mid,
            {
                "strategy": "smart_grid",
                "smart_grid": row,
                "hot_scanner": hot_status(self._hot_state, self._hot_cfg),
                "lower": self._sg_state.lower,
                "upper": self._sg_state.upper,
            },
        )
        if self._cycle % 10 == 0:
            logger.info(
                "smart_grid cycle=%d mid=%.8f placed=%d reason=%s",
                self._cycle,
                mid,
                placed,
                self._sg_state.last_reason,
            )

    def run_once(self) -> None:
        if self._smart_grid_enabled and not self._vg_cfg.enabled:
            self._run_smart_grid_once()
            return
        if self._momentum_enabled and not self._vg_cfg.enabled:
            self._run_momentum_once()
            return
        if self._mm_enabled and not self._vg_cfg.enabled:
            self._run_market_maker_once()
            return
        if self._vg_cfg.enabled:

            self._run_volume_gen_once()
            return

        self._cycle += 1
        price = self.exchange.fetch_ticker_price(self.config.symbol)
        bal = self.exchange.fetch_balance()
        equity = bal["quote"] + bal["base"] * price
        open_orders = self.exchange.fetch_open_orders(self.config.symbol)

        ok, reason = self.risk.check(
            equity_usdt=equity,
            base_position=bal["base"],
            open_orders=len(open_orders),
        )
        if not ok and self.risk.state.halted:
            logger.error("halted: %s — canceling open orders", reason)
            if hasattr(self.exchange, "cancel_all"):
                self.exchange.cancel_all(self.config.symbol)  # type: ignore[attr-defined]
            self._write_status(price, {"halted": True})
            self._running = False
            return

        fills = self.exchange.poll_fills(self.config.symbol)
        for fill in fills:
            self._handle_fill(fill)

        self._write_status(price)
        if self._cycle % 12 == 0:
            logger.info(
                "cycle=%d price=%.2f equity=%.2f open=%d fills=%d",
                self._cycle,
                price,
                equity,
                len(open_orders),
                self._fills,
            )

    def run(self, max_cycles: int | None = None) -> None:
        self._running = True

        def _stop(signum: int, _frame: Any) -> None:
            logger.info("signal %s received — stopping", signum)
            self._running = False

        signal.signal(signal.SIGINT, _stop)
        signal.signal(signal.SIGTERM, _stop)

        strat = (
            "volume_gen"
            if self._vg_cfg.enabled
            else (
                "smart_grid"
                if self._smart_grid_enabled
                else (
                    "momentum"
                    if self._momentum_enabled
                    else ("market_maker" if self._mm_enabled else "grid")
                )
            )
        )
        logger.info(
            "starting bot strategy=%s symbol=%s paper=%s market_source=%s",
            strat,
            self.config.symbol,
            self.config.paper,
            self.config.market_source,
        )
        self.bootstrap()

        while self._running:
            try:
                self.run_once()
            except Exception:
                logger.exception("cycle error")
                self._write_status(
                    getattr(self.exchange, "price", 0.0)
                    if self.config.paper
                    else 0.0,
                    {"error": "cycle_exception"},
                )
            if max_cycles is not None and self._cycle >= max_cycles:
                logger.info("reached max_cycles=%d", max_cycles)
                break
            time.sleep(self.config.poll_interval_sec)

        self._running = False
        try:
            price = self.exchange.fetch_ticker_price(self.config.symbol)
        except Exception:
            price = 0.0
        self._write_status(price, {"stopped": True})
        logger.info("bot stopped")
