"""Orchestrator — PRD System Workflow + Architecture B engines."""

from __future__ import annotations

import logging
import os
import time
from typing import Any

from spot_ta_bot.config import SystemConfig, load_config
from spot_ta_bot.db.service import DatabaseService
from spot_ta_bot.engines import BACKEND_ENGINES
from spot_ta_bot.engines.runtime import BackendRuntime
from spot_ta_bot.modules.account_overview import (
    account_overview_from_portfolio,
    merge_live_binance_overview,
)
from spot_ta_bot.modules.backtest import run_backtest
from spot_ta_bot.modules.execution import ExecutionEngine
from spot_ta_bot.modules import market_scanner as market_scanner_mod
from spot_ta_bot.modules.exchange_credentials import credentials_present, fetch_live_spot_balances
from spot_ta_bot.modules.multi_pair import select_cycle_symbol
from spot_ta_bot.modules.performance_metrics import (
    performance_from_live_binance,
    performance_from_portfolio,
)
from spot_ta_bot.modules.risk import RiskEngine
from spot_ta_bot.modules.strategy_controls import load_controls
from spot_ta_bot.modules.system_status import system_status_from_runtime
from spot_ta_bot.security import live_execution_authorized, security_state
from spot_ta_bot.status_io import write_status
from spot_ta_bot.workflow import WORKFLOW_STAGES, SystemWorkflow

logger = logging.getLogger(__name__)


def _mtf_status_block(mtf: dict[str, Any] | None) -> dict[str, Any]:
    """Compact PRD §8 payload for status.json (avoid huge candle dumps)."""
    if not mtf:
        return {"ready": False, "section": "8_multi_timeframe_analysis"}
    frames = mtf.get("timeframes") or {}
    slim_frames = {
        tf: {
            "ready": (frames.get(tf) or {}).get("ready"),
            "bias": (frames.get(tf) or {}).get("bias"),
            "purpose": (frames.get(tf) or {}).get("purpose"),
            "candle_count": (frames.get(tf) or {}).get("candle_count"),
            "structure_trend": ((frames.get(tf) or {}).get("structure") or {}).get("trend"),
            "regression": (frames.get(tf) or {}).get("regression"),
        }
        for tf in frames
    }
    return {
        "ready": bool(mtf.get("ready")),
        "section": "8_multi_timeframe_analysis",
        "sync": mtf.get("sync"),
        "direction": mtf.get("direction"),
        "confirmation": mtf.get("confirmation"),
        "entry": mtf.get("entry"),
        "execution": mtf.get("execution"),
        "confluence": mtf.get("confluence"),
        "timeframes": slim_frames,
        "features": mtf.get("features"),
        "config": mtf.get("config"),
        "note": mtf.get("note"),
    }


def _strategies_status_block(
    evaluation: dict[str, Any] | None,
    scored: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """PRD §10 Strategy Management status payload."""
    try:
        from spot_ta_bot.modules.strategy_management import as_status_block

        block = as_status_block(evaluation if isinstance(evaluation, dict) else None)
    except Exception:  # noqa: BLE001
        block = {"section": "10_strategy_management", "strategies": [], "evaluation": None}
    scored = scored or {}
    block["active_strategy_id"] = scored.get("strategy_id")
    block["min_signal_score_applied"] = scored.get("strategy_min_signal_score")
    return block


class SpotTABot:
    def __init__(self, cfg: SystemConfig | None = None) -> None:
        self.cfg = cfg or load_config()
        self.cfg.validate()
        mode = self.cfg.trading_mode
        from spot_ta_bot.security import live_execution_authorized, security_state

        sec = security_state()
        live_ok, live_reason = live_execution_authorized()
        if mode == "live" and not live_ok:
            logger.warning(
                "trading_mode=live requested but live orders gated (%s; spot_sec=%s)",
                live_reason,
                sec.reason,
            )
            effective_mode = "simulation"
        elif mode == "live" and live_ok:
            logger.warning(
                "LIVE TRADING AUTHORIZED — market=%s reason=%s (spot LIVE flag stays %s)",
                self.cfg.market_type,
                live_reason,
                sec.live_trading_enabled_flag,
            )
            effective_mode = "live"
        else:
            effective_mode = mode if mode in {"simulation", "paper", "backtest", "live"} else "simulation"
        self.execution = ExecutionEngine(
            starting_capital_usdt=self.cfg.starting_capital_usdt,
            trading_mode=effective_mode,
        )
        self._requested_mode = mode
        # Live: seed quote from Binance free USDT so sizing matches the real wallet.
        if effective_mode == "live":
            try:
                from spot_ta_bot.modules.exchange_credentials import fetch_live_spot_balances

                bal = fetch_live_spot_balances(force=True, quote_asset="USDT", base_asset=None) or {}
                free = float(bal.get("quote_free") or bal.get("usdt_free") or bal.get("available_usdt") or 0)
                if free > 0:
                    self.execution.portfolio.quote_usdt = free
                    self.execution.portfolio.starting_capital_usdt = free
                    logger.info("live wallet seeded quote_usdt=%.4f", free)
                # Never carry a corrupted local fill book into live Performance.
                self.execution.portfolio.fills = []
                self.execution.portfolio.realized_pnl_usdt = 0.0
                self.execution.portfolio.fees_usdt = 0.0
                hydrated = self._hydrate_live_open_positions(bal)
                if hydrated:
                    logger.info("live positions hydrated count=%s symbols=%s", len(hydrated), hydrated)
                dropped = self._drop_dust_live_positions(min_notional_usdt=5.0)
                if dropped:
                    logger.info("live dust positions dropped symbols=%s", dropped)
            except Exception as exc:  # noqa: BLE001
                logger.warning("live wallet seed failed: %s", exc)
        # Risk baseline must match seeded live equity (not stale STARTING_CAPITAL_USDT).
        self.core_risk = RiskEngine(
            float(self.execution.portfolio.starting_capital_usdt or self.cfg.starting_capital_usdt),
            stop_loss_pct=self.cfg.stop_loss_pct,
            take_profit_pct=self.cfg.take_profit_pct,
            risk_per_trade_pct=self.cfg.risk_per_trade_pct,
            max_drawdown_pct=self.cfg.max_drawdown_pct,
            max_position_frac=self.cfg.max_position_frac,
        )
        self.backend = BackendRuntime(self.cfg, self.execution, self.core_risk)
        self.workflow = SystemWorkflow(self.backend)
        self.db = DatabaseService()
        self.db_startup: dict[str, Any] = {}
        self.startup_reconcile: dict[str, Any] = {}
        self.cycle = 0
        self.running = False
        self.last_backtest: dict[str, Any] | None = None
        self.last_error: str = ""
        self._restart_marked = False
        self._session_started_at = time.time()
        # Recently evaluated symbols that rejected — rotate away briefly to hunt setups.
        self._signal_hunt_cooldown: list[str] = []
        # PRD §14 Mode 3: restart never promotes live — execution stays sim until gates pass.
        _live_ok, _live_reason = live_execution_authorized()
        if self._requested_mode == "live" and not _live_ok:
            logger.warning(
                "Mode 3 live requested but blocked (%s); never auto-enabled after restart",
                _live_reason,
            )

    def _hydrate_live_open_positions(self, bal: dict[str, Any] | None = None) -> list[str]:
        """Rebuild multi-position book from Binance locked bases + protective sells."""
        from spot_ta_bot.modules.api_integration.client import SpotApiClient
        from spot_ta_bot.modules.execution.engine import OpenPosition, PendingOrder

        client = SpotApiClient()
        if not isinstance(bal, dict) or not bal.get("ok"):
            try:
                from spot_ta_bot.modules.exchange_credentials import fetch_live_spot_balances

                bal = fetch_live_spot_balances(force=True, quote_asset="USDT", base_asset=None) or {}
            except Exception:  # noqa: BLE001
                bal = {}
        assets = {
            str(a.get("asset") or "").upper(): a
            for a in (bal.get("assets") or [])
            if isinstance(a, dict) and a.get("asset")
        }
        oo = client.open_orders(force=True)
        orders = list(oo.get("orders") or []) if oo.get("ok") else []
        by_sym: dict[str, list[dict[str, Any]]] = {}
        for o in orders:
            if str(o.get("side") or "").upper() != "SELL":
                continue
            sym = str(o.get("symbol") or "").upper()
            if not sym:
                continue
            by_sym.setdefault(sym, []).append(o)

        # Also recover free bases left by PARTIALLY_FILLED entries that lost protection.
        skip_assets = {"USDT", "USD", "BUSD", "FDUSD", "BFUSD", "USDC", "BNB", "TUSD", "DAI"}
        for base, info in assets.items():
            if base in skip_assets:
                continue
            sym = f"{base}USDT"
            if sym in by_sym:
                continue
            qty = float(info.get("locked") or 0) + float(info.get("free") or 0)
            if qty <= 0:
                continue
            # Need a mark to filter dust; fall back to latest trade price if book fails.
            mark_guess = 0.0
            try:
                tick = client.best_bid_ask(sym, force=True) if hasattr(client, "best_bid_ask") else None
                bt = tick.get("book_ticker") if isinstance(tick, dict) and isinstance(tick.get("book_ticker"), dict) else tick
                bid = float(
                    (bt or {}).get("bidPrice")
                    or (bt or {}).get("best_bid")
                    or (bt or {}).get("bid")
                    or 0
                )
                ask = float(
                    (bt or {}).get("askPrice")
                    or (bt or {}).get("best_ask")
                    or (bt or {}).get("ask")
                    or 0
                )
                mark_guess = ((bid + ask) / 2.0) if bid > 0 and ask > 0 else (ask or bid)
            except Exception:  # noqa: BLE001
                mark_guess = 0.0
            if mark_guess <= 0:
                try:
                    tr = client.query_trades(sym, limit=1, force=True)
                    rows = list(tr.get("trades") or []) if tr.get("ok") else []
                    if rows:
                        mark_guess = float(rows[-1].get("price") or 0)
                except Exception:  # noqa: BLE001
                    mark_guess = 0.0
            # Keep bases ≥ ~$1 notionals; if still unpriced, still recover (main loop re-marks).
            # Ignore dust leftovers (< $5) so they don't occupy a live slot.
            if mark_guess > 0 and (qty * mark_guess) < 5.0:
                continue
            if mark_guess <= 0:
                continue
            by_sym.setdefault(sym, [])  # empty legs → unprotected free base

        hydrated: list[str] = []
        need_protection: list[str] = []
        now = time.time()
        for sym, legs in by_sym.items():
            if not sym.endswith("USDT"):
                continue
            base = sym[:-4]
            if base in skip_assets:
                continue
            info = assets.get(base) or {}
            qty = float(info.get("locked") or 0) + float(info.get("free") or 0)
            if qty <= 0:
                # Fall back to protective order qty.
                for leg in legs:
                    try:
                        qty = max(qty, float(leg.get("origQty") or 0))
                    except (TypeError, ValueError):
                        pass
            if qty <= 0:
                continue
            stop_px = 0.0
            take_px = 0.0
            for leg in legs:
                typ = str(leg.get("type") or "").upper()
                try:
                    px = float(leg.get("price") or 0)
                    sp = float(leg.get("stopPrice") or 0)
                except (TypeError, ValueError):
                    px, sp = 0.0, 0.0
                if typ in {"STOP_LOSS_LIMIT", "STOP_LOSS"}:
                    stop_px = sp or px or stop_px
                elif typ in {"LIMIT_MAKER", "LIMIT", "TAKE_PROFIT_LIMIT", "TAKE_PROFIT"}:
                    take_px = px or take_px
            mark = 0.0
            try:
                tick = client.best_bid_ask(sym, force=True) if hasattr(client, "best_bid_ask") else None
                if isinstance(tick, dict):
                    bt = tick.get("book_ticker") if isinstance(tick.get("book_ticker"), dict) else tick
                    bid = float(bt.get("bidPrice") or bt.get("best_bid") or bt.get("bid") or 0)
                    ask = float(bt.get("askPrice") or bt.get("best_ask") or bt.get("ask") or 0)
                    if bid > 0 and ask > 0:
                        mark = (bid + ask) / 2.0
                    else:
                        mark = ask or bid
            except Exception:  # noqa: BLE001
                mark = 0.0
            if mark <= 0:
                mark = float(stop_px or take_px or 0) or 1.0
            entry = mark
            # Prefer latest unmatched buys from myTrades for THIS symbol only.
            try:
                tr = client.query_trades(sym, limit=50, force=True)
                trades = list(tr.get("trades") or []) if tr.get("ok") else []
                # Walk newest→oldest buys until covering current qty.
                buy_qty = 0.0
                buy_notional = 0.0
                for t in sorted(trades, key=lambda x: int(x.get("time") or 0), reverse=True):
                    if not bool(t.get("isBuyer")):
                        continue
                    q = float(t.get("qty") or 0.0)
                    p = float(t.get("price") or 0.0)
                    if q <= 0 or p <= 0:
                        continue
                    take = min(q, max(0.0, qty - buy_qty))
                    if take <= 0:
                        break
                    buy_qty += take
                    buy_notional += take * p
                    if buy_qty + 1e-12 >= qty:
                        break
                if buy_qty > 0:
                    entry = buy_notional / buy_qty
            except Exception:  # noqa: BLE001
                pass
            # Long-only book: SL must sit below entry, TP above. Exchange legs can
            # look inverted vs mark after a move — normalize for local risk math.
            if stop_px <= 0 or stop_px >= entry:
                stop_px = entry * 0.99
            if take_px <= 0 or take_px <= entry:
                take_px = entry * 1.015
            if take_px <= stop_px:
                take_px = entry * 1.015
                stop_px = entry * 0.99
            display = f"{base}/USDT"
            if self.execution.portfolio.position_for(display) is not None:
                continue
            pos = OpenPosition(
                symbol=display,
                qty=float(qty),
                entry_px=float(entry),
                stop_px=float(stop_px),
                take_px=float(take_px),
                opened_at=now,
                size_usdt=float(qty) * float(entry),
                protection_meta={"hydrated_from_exchange": True, "legs": len(legs), "unprotected": len(legs) == 0},
            )
            self.execution.portfolio.position = pos
            self.execution.portfolio.mark_prices[self.execution.portfolio._key(display)] = float(mark)
            # Mirror protective legs locally for verify_protection_active.
            for leg in legs:
                typ = str(leg.get("type") or "").upper()
                oid = str(leg.get("orderId") or f"ex_{sym}_{typ}")
                try:
                    px = float(leg.get("price") or leg.get("stopPrice") or 0)
                    q = float(leg.get("origQty") or qty)
                except (TypeError, ValueError):
                    px, q = 0.0, float(qty)
                order_type = "stop_loss" if "STOP" in typ else "take_profit"
                self.execution.portfolio.pending_orders.append(
                    PendingOrder(
                        order_id=oid,
                        symbol=display,
                        side="sell",
                        order_type=order_type,
                        qty=q,
                        price=px or (stop_px if order_type == "stop_loss" else take_px),
                        status="open",
                        created_at=now,
                        meta={"protective": True, "hydrated": True, "exchange_type": typ},
                    )
                )
            if not legs:
                need_protection.append(display)
            hydrated.append(display)
        # Place missing protective exits for free bases recovered without open sells.
        for display in need_protection:
            try:
                pos = self.execution.portfolio.position_for(display)
                if pos is None:
                    continue
                notional = float(pos.qty) * float(pos.entry_px or 0)
                if notional < 5.0:
                    logger.info(
                        "hydrate skip tiny unprotected base symbol=%s notional=%.4f",
                        display,
                        notional,
                    )
                    continue
                placed = self.execution.place_protective_exits(
                    symbol=display,
                    stop_px=float(pos.stop_px),
                    take_px=float(pos.take_px),
                    qty=float(pos.qty),
                )
                logger.info(
                    "hydrate protection placed symbol=%s ok=%s reason=%s",
                    display,
                    placed.get("ok"),
                    placed.get("reason"),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("hydrate protection failed symbol=%s err=%s", display, exc)
        # Recover open BUY entry orders so restart does not orphan resting makers.
        existing_entry_ids = {
            str(o.order_id)
            for o in (self.execution.portfolio.pending_orders or [])
            if getattr(o, "order_type", "") == "entry"
        }
        for o in orders:
            if str(o.get("side") or "").upper() != "BUY":
                continue
            status = str(o.get("status") or "").upper()
            if status not in {"NEW", "PARTIALLY_FILLED"}:
                continue
            typ = str(o.get("type") or "").upper()
            if typ not in {"LIMIT", "LIMIT_MAKER"}:
                continue
            sym = str(o.get("symbol") or "").upper()
            if not sym.endswith("USDT"):
                continue
            oid = str(o.get("orderId") or "")
            if not oid or oid in existing_entry_ids:
                continue
            base = sym[:-4]
            display = f"{base}/USDT"
            try:
                q = float(o.get("origQty") or 0)
                px = float(o.get("price") or 0)
                filled_q = float(o.get("executedQty") or 0)
            except (TypeError, ValueError):
                continue
            if q <= 0 or px <= 0:
                continue
            self.execution.portfolio.pending_orders.append(
                PendingOrder(
                    order_id=oid,
                    symbol=display,
                    side="buy",
                    order_type="entry",
                    qty=q,
                    price=px,
                    status="partial" if filled_q > 0 else "open",
                    # Age unknown after restart — treat as already stale so upgrade can run.
                    created_at=now - float(os.getenv("ENTRY_STALE_MAKER_SEC") or 60),
                    meta={
                        "style": "post_only_limit" if typ == "LIMIT_MAKER" else "limit",
                        "post_only": typ == "LIMIT_MAKER",
                        "entry_timeout_sec": float(os.getenv("ENTRY_TIMEOUT_SEC") or 60),
                        "filled_qty": filled_q,
                        "live": True,
                        "exchange_order_id": int(oid) if oid.isdigit() else oid,
                        "client_order_id": str(o.get("clientOrderId") or ""),
                        "hydrated": True,
                    },
                )
            )
            existing_entry_ids.add(oid)
            logger.info("live entry order hydrated symbol=%s order_id=%s type=%s", display, oid, typ)
        # Raise risk/start baseline to include open notionals so DD is not fake.
        try:
            eq = float(self.execution.portfolio.equity_usdt)
            if eq > float(self.execution.portfolio.starting_capital_usdt or 0):
                self.execution.portfolio.starting_capital_usdt = eq
                risk = getattr(self, "core_risk", None)
                if risk is not None:
                    risk.starting_capital_usdt = float(eq)
        except Exception:  # noqa: BLE001
            pass
        return hydrated

    def _drop_dust_live_positions(self, *, min_notional_usdt: float = 5.0) -> list[str]:
        """Remove junk leftover bases; repair cross-pair contaminated stops/marks."""
        dropped: list[str] = []
        positions = dict(getattr(self.execution.portfolio, "positions", {}) or {})
        marks = getattr(self.execution.portfolio, "mark_prices", {}) or {}
        for key, pos in list(positions.items()):
            entry = float(getattr(pos, "entry_px", 0.0) or 0.0)
            mid = float(marks.get(key) or 0.0)
            # Contaminated mark (e.g. ETH price stamped on JUP) — repair, don't value with it.
            if entry > 0 and mid > 0 and (mid > entry * 5.0 or mid < entry * 0.2):
                mid = entry
                marks[key] = entry
            if mid <= 0:
                mid = entry
            stop = float(getattr(pos, "stop_px", 0.0) or 0.0)
            take = float(getattr(pos, "take_px", 0.0) or 0.0)
            if entry > 0 and stop > 0 and (stop > entry * 5.0 or stop < entry * 0.2):
                pos.stop_px = entry * 0.99
            if entry > 0 and take > 0 and (take < entry or take > entry * 5.0):
                pos.take_px = entry * 1.015
            notional = float(getattr(pos, "qty", 0.0) or 0.0) * (mid or entry or 0.0)
            if notional >= float(min_notional_usdt):
                continue
            self.execution.portfolio._context_symbol = getattr(pos, "symbol", None)
            self.execution.portfolio.position = None
            dropped.append(str(getattr(pos, "symbol", key)))
        return dropped

    def _resync_live_positions_from_exchange(self) -> list[str]:
        """Every live cycle: sync qty/marks/protection from Binance so fills are never lost."""
        from spot_ta_bot.modules.api_integration.client import SpotApiClient
        from spot_ta_bot.modules.exchange_credentials import fetch_live_spot_balances
        from spot_ta_bot.modules.execution.engine import OpenPosition, PendingOrder

        client = SpotApiClient()
        bal = fetch_live_spot_balances(force=True, quote_asset="USDT", base_asset=None) or {}
        if not bal.get("ok"):
            return []
        # Keep free quote aligned so buys do not look like losses.
        free = float(bal.get("usdt_free") or bal.get("quote_free") or 0.0)
        if free >= 0:
            self.execution.portfolio.quote_usdt = free

        assets = {
            str(a.get("asset") or "").upper(): a
            for a in (bal.get("assets") or [])
            if isinstance(a, dict) and a.get("asset")
        }
        oo = client.open_orders(force=True)
        sell_legs: dict[str, list[dict[str, Any]]] = {}
        for o in list(oo.get("orders") or []) if oo.get("ok") else []:
            if str(o.get("side") or "").upper() != "SELL":
                continue
            sym = str(o.get("symbol") or "").upper()
            if sym:
                sell_legs.setdefault(sym, []).append(o)

        skip = {"USDT", "USD", "BUSD", "FDUSD", "BFUSD", "USDC", "BNB", "TUSD", "DAI"}
        synced: list[str] = []
        now = time.time()
        for base, info in assets.items():
            if base in skip:
                continue
            qty = float(info.get("locked") or 0) + float(info.get("free") or 0)
            if qty <= 0:
                continue
            sym = f"{base}USDT"
            display = f"{base}/USDT"
            # Mid for this symbol only.
            mark = 0.0
            try:
                tick = client.best_bid_ask(sym, force=True)
                bt = tick.get("book_ticker") if isinstance(tick, dict) and isinstance(tick.get("book_ticker"), dict) else tick
                bid = float((bt or {}).get("bidPrice") or (bt or {}).get("best_bid") or (bt or {}).get("bid") or 0)
                ask = float((bt or {}).get("askPrice") or (bt or {}).get("best_ask") or (bt or {}).get("ask") or 0)
                mark = ((bid + ask) / 2.0) if bid > 0 and ask > 0 else (ask or bid)
            except Exception:  # noqa: BLE001
                mark = 0.0
            if mark <= 0 or qty * mark < 5.0:
                continue
            self.execution.mark(mark, symbol=display)

            legs = sell_legs.get(sym) or []
            stop_px = 0.0
            take_px = 0.0
            for leg in legs:
                typ = str(leg.get("type") or "").upper()
                try:
                    px = float(leg.get("price") or 0)
                    sp = float(leg.get("stopPrice") or 0)
                except (TypeError, ValueError):
                    px, sp = 0.0, 0.0
                if "STOP" in typ:
                    stop_px = sp or px or stop_px
                elif typ in {"LIMIT_MAKER", "LIMIT", "TAKE_PROFIT_LIMIT", "TAKE_PROFIT"}:
                    take_px = px or take_px

            pos = self.execution.portfolio.position_for(display)
            entry = float(getattr(pos, "entry_px", 0.0) or 0.0) if pos else 0.0
            if entry <= 0 or (mark > 0 and (entry > mark * 5 or entry < mark * 0.2)):
                # Prefer latest buy covering qty.
                try:
                    tr = client.query_trades(sym, limit=30, force=True)
                    trades = list(tr.get("trades") or []) if tr.get("ok") else []
                    left = qty
                    cost = 0.0
                    got = 0.0
                    for t in sorted(trades, key=lambda x: int(x.get("time") or 0), reverse=True):
                        if not bool(t.get("isBuyer")):
                            continue
                        q = float(t.get("qty") or 0)
                        p = float(t.get("price") or 0)
                        if q <= 0 or p <= 0:
                            continue
                        take = min(q, left)
                        cost += take * p
                        got += take
                        left -= take
                        if left <= 1e-12:
                            break
                    if got > 0:
                        entry = cost / got
                except Exception:  # noqa: BLE001
                    entry = mark
            if entry <= 0:
                entry = mark
            if stop_px <= 0 or stop_px >= entry:
                stop_px = entry * 0.99
            if take_px <= 0 or take_px <= entry:
                take_px = entry * 1.015

            if pos is None:
                pos = OpenPosition(
                    symbol=display,
                    qty=float(qty),
                    entry_px=float(entry),
                    stop_px=float(stop_px),
                    take_px=float(take_px),
                    opened_at=now,
                    size_usdt=float(qty) * float(entry),
                    protection_meta={"resynced_from_exchange": True},
                )
                self.execution.portfolio.position = pos
            else:
                pos.qty = float(qty)
                pos.entry_px = float(entry)
                pos.stop_px = float(stop_px)
                pos.take_px = float(take_px)
                pos.size_usdt = float(qty) * float(entry)

            # Mirror protective legs locally.
            self.execution.portfolio.pending_orders = [
                o
                for o in self.execution.portfolio.pending_orders
                if not (
                    self.execution.portfolio._key(o.symbol) == self.execution.portfolio._key(display)
                    and o.order_type in {"stop_loss", "take_profit"}
                    and bool((o.meta or {}).get("hydrated") or (o.meta or {}).get("resynced"))
                )
            ]
            for leg in legs:
                typ = str(leg.get("type") or "").upper()
                oid = str(leg.get("orderId") or f"ex_{sym}_{typ}")
                try:
                    px = float(leg.get("price") or leg.get("stopPrice") or 0)
                    q = float(leg.get("origQty") or qty)
                except (TypeError, ValueError):
                    px, q = 0.0, float(qty)
                order_type = "stop_loss" if "STOP" in typ else "take_profit"
                self.execution.portfolio.pending_orders.append(
                    PendingOrder(
                        order_id=oid,
                        symbol=display,
                        side="sell",
                        order_type=order_type,
                        qty=q,
                        price=px or (stop_px if order_type == "stop_loss" else take_px),
                        status="open",
                        created_at=now,
                        meta={"protective": True, "resynced": True, "exchange_type": typ},
                    )
                )
            if not legs:
                try:
                    self.execution.place_protective_exits(
                        symbol=display,
                        stop_px=float(stop_px),
                        take_px=float(take_px),
                        qty=float(qty),
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("resync protection failed symbol=%s err=%s", display, exc)
            synced.append(display)

        # Drop local positions that no longer exist (or are dust) on the exchange —
        # e.g. TP/SL filled on Binance while local book still held the full size.
        local = list(self.execution.portfolio.open_symbols())
        marks = getattr(self.execution.portfolio, "mark_prices", {}) or {}
        for display in local:
            base = str(display).split("/")[0].upper()
            info = assets.get(base) or {}
            qty = float(info.get("locked") or 0) + float(info.get("free") or 0)
            key = self.execution.portfolio._key(display)
            pos = self.execution.portfolio.position_for(display)
            entry = float(getattr(pos, "entry_px", 0.0) or 0.0) if pos else 0.0
            mid = float(marks.get(key) or entry or 0.0)
            notional = qty * mid if mid > 0 else 0.0
            if qty <= 0 or notional < 5.0:
                logger.info(
                    "resync drop closed/dust position symbol=%s exchange_qty=%.8f notional=%.4f",
                    display,
                    qty,
                    notional,
                )
                # Record a completion so admin Trade Management shows the closed trade.
                try:
                    from spot_ta_bot.modules.trade_placement.trade_completion import (
                        TradeCompletionResult,
                        persist_trade_completion,
                    )

                    entry = float(getattr(pos, "entry_px", 0.0) or 0.0) if pos else 0.0
                    # Best-effort exit from latest sell trade on this symbol.
                    exit_px = mid or entry
                    exit_qty = float(getattr(pos, "qty", 0.0) or 0.0) if pos else 0.0
                    try:
                        tr = client.query_trades(f"{base}USDT", limit=5, force=True)
                        for t in reversed(list(tr.get("trades") or []) if tr.get("ok") else []):
                            if bool(t.get("isBuyer")):
                                continue
                            exit_px = float(t.get("price") or exit_px)
                            exit_qty = float(t.get("qty") or exit_qty)
                            break
                    except Exception:  # noqa: BLE001
                        pass
                    if entry > 0 and exit_px > 0 and exit_qty > 0 and not (
                        exit_px > entry * 5.0 or exit_px < entry * 0.2
                    ):
                        gross = (exit_px - entry) * exit_qty
                        persist_trade_completion(
                            TradeCompletionResult(
                                completed=True,
                                idle=False,
                                symbol=display,
                                exit_quantity=exit_qty,
                                exit_average_price=exit_px,
                                entry_average_price=entry,
                                gross_pnl_usdt=gross,
                                commissions_usdt=0.0,
                                execution_costs_usdt=0.0,
                                realized_net_pnl_usdt=gross,
                                exit_reason="exchange_close_resync",
                                closed_at=now,
                                reasons=["resync_closed_position"],
                                actual_exit_fills=[
                                    {
                                        "qty": exit_qty,
                                        "price": exit_px,
                                        "side": "sell",
                                        "symbol": display,
                                        "reason": "exchange_close_resync",
                                        "ts": now,
                                    }
                                ],
                            )
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("resync completion persist failed symbol=%s err=%s", display, exc)
                self.execution.portfolio.pending_orders = [
                    o
                    for o in self.execution.portfolio.pending_orders
                    if not (
                        self.execution.portfolio._key(o.symbol) == key
                        and o.order_type in {"stop_loss", "take_profit"}
                    )
                ]
                self.execution.portfolio._context_symbol = display
                self.execution.portfolio.position = None
        return synced

    def ensure_security_startup(self) -> dict[str, Any]:
        """PRD §20 rules 7–8: mark restart, reconcile orders/balances, never auto-enable live."""
        from spot_ta_bot.modules.security_failure import mark_restart
        from spot_ta_bot.modules.security_failure.failure import failure_state_snapshot
        from spot_ta_bot.modules.security_failure.ops import reconcile_on_startup

        if not self._restart_marked:
            mark_restart()
            self._restart_marked = True
        snap = failure_state_snapshot()
        if not snap.get("restart_reconcile_complete"):
            self.startup_reconcile = reconcile_on_startup()
            logger.info(
                "startup reconcile complete balances_ok=%s live_auto_enable=%s",
                (self.startup_reconcile.get("reconcile") or {}).get("balances_ok"),
                False,
            )
        return self.startup_reconcile or {"ok": True, "restart_reconcile_complete": True}

    def maybe_backtest(self, candles: list[dict[str, float]]) -> None:
        ctrl = load_controls()
        if not (self.cfg.run_backtest_on_start and ctrl.backtest_enabled):
            return
        if self.last_backtest is not None:
            return
        try:
            self.last_backtest = run_backtest(
                candles,
                symbol=self.cfg.symbol,
                starting_capital=self.cfg.starting_capital_usdt,
                indicator_cfg=self.cfg.indicator,
                regression_cfg=self.cfg.regression,
                min_confirmations=self.cfg.min_confirmations,
            )
            try:
                trips = int((self.last_backtest or {}).get("round_trips") or 0)
                if trips:
                    self.backend.trading_modes.record_simulated_trades(trips)
            except Exception:  # noqa: BLE001
                pass
        except Exception as exc:  # noqa: BLE001
            self.last_backtest = {"ok": False, "reason": str(exc)}

    def _error_status(self, *, error: str, ctrl: Any, sec: Any, stages: dict[str, Any] | None = None) -> dict[str, Any]:
        status = {
            "project": self.cfg.project_name,
            "prd_section": "system_workflow",
            "running": self.running,
            "exchange": self.cfg.exchange,
            "market_type": self.cfg.market_type,
            "trading_mode": self._requested_mode,
            "symbol": self.cfg.symbol,
            "cycle": self.cycle,
            "spot_only": False,
            "simulation_capital_usdt": self.cfg.starting_capital_usdt,
            "capital": {
                "starting_usdt": self.cfg.starting_capital_usdt,
                "equity_usdt": self.execution.portfolio.equity_usdt,
                "quote_usdt": self.execution.portfolio.quote_usdt,
            },
            "signal": {"action": "hold", "allow_trade": False, "reasons": ["workflow_error"]},
            "error": error,
            "workflow": list(WORKFLOW_STAGES),
            "workflow_stages": stages or {},
            "api_monitor": self.backend.market_data.monitor.as_dict(),
            "backend_engines": self.backend.engine_status_block(),
            "backend_engine_catalog": list(BACKEND_ENGINES),
            "security": {
                "live_orders_allowed": live_ok if mode == "live" else sec.live_orders_allowed,
                "reason": live_reason if mode == "live" else sec.reason,
                "spot_live_orders_allowed": sec.live_orders_allowed,
                "spot_reason": sec.reason,
                "legal_requirements_verified": sec.legal_requirements_verified,
                "live_trading_enabled_flag": sec.live_trading_enabled_flag,
            },
            "strategy_controls": ctrl.as_dict(),
            "modules": list(self.cfg.modules),
            "order_path": "strategy_intent → risk_approval → order_management",
            "invariant": {
                "strategy_never_sends_orders": True,
                "orders_require_risk_approval": True,
            },
        }
        write_status(self.cfg.status_path, status)
        return status

    def tick(self) -> dict[str, Any]:
        self.cycle += 1
        ctrl = load_controls()
        sec = security_state()
        self.ensure_security_startup()

        # 1) Scan liquid universe / watchlist first so we can route the best matching pair.
        scanner_snapshot: dict = {"ok": True, "skipped": True}
        scan_cfg = market_scanner_mod.load_config()
        if ctrl.scanner_enabled and (self.cycle == 1 or self.cycle % 2 == 0):
            try:
                # Universe sync on first cycle and every ~10 scans (~20 cycles).
                sync_universe = self.cycle == 1 or self.cycle % 20 == 0
                scanner_snapshot = market_scanner_mod.scan_markets(
                    self.backend.market_data.client,
                    sync_universe=sync_universe,
                )
                scan_cfg = market_scanner_mod.load_config()
            except Exception as exc:  # noqa: BLE001
                scanner_snapshot = {
                    "ok": False,
                    "error": str(exc)[:300],
                    "rows": market_scanner_mod.load_results().get("rows") or [],
                }
        else:
            scanner_snapshot = market_scanner_mod.load_results()
            scanner_snapshot["skipped"] = not ctrl.scanner_enabled

        # Live: resync book from Binance every cycle so fills/protection never drift.
        try:
            if self.execution.trading_mode == "live":
                synced = self._resync_live_positions_from_exchange()
                if synced:
                    logger.debug("live positions resynced symbols=%s", synced)
                self._drop_dust_live_positions(min_notional_usdt=5.0)
        except Exception as exc:  # noqa: BLE001
            logger.warning("live position resync failed: %s", exc)
        open_syms = []
        try:
            open_syms = list(self.execution.portfolio.open_symbols())
        except Exception:  # noqa: BLE001
            open_pos = getattr(self.execution.portfolio, "position", None)
            if open_pos is not None:
                open_syms = [getattr(open_pos, "symbol", None)]
        open_syms = [s for s in open_syms if s]
        open_sym = open_syms[0] if open_syms else None
        pending_syms: list[str] = []
        for o in list(getattr(self.execution.portfolio, "pending_orders", None) or []):
            if str(getattr(o, "order_type", "") or "") != "entry":
                continue
            if str(getattr(o, "status", "") or "") not in {"open", "partial"}:
                continue
            sym = str(getattr(o, "symbol", "") or "")
            if sym and sym not in pending_syms:
                pending_syms.append(sym)
        multi_pair = select_cycle_symbol(
            primary_symbol=self.cfg.symbol,
            scanner_rows=scanner_snapshot.get("rows") or [],
            open_position_symbol=open_sym,
            open_position_symbols=open_syms,
            pending_entry_symbols=pending_syms,
            max_open_positions=int(
                getattr(self.cfg, "max_simultaneous_positions", None)
                or getattr(self.execution, "max_positions", 6)
                or 4
            ),
            multi_pair_enabled=bool(scan_cfg.multi_pair_enabled),
            min_scanner_score=float(scan_cfg.min_scanner_score_for_route),
            max_candidates=min(40, max(12, int(scan_cfg.deep_scan_top_n or 40))),
            cycle_index=int(self.cycle),
            # Keep rotate tight — was 6–12 and diluted real volume pumps with junk.
            rotate_top_n=min(3, max(1, int(getattr(scan_cfg, "rotate_top_n", 3) or 3))),
            cooldown_symbols=set(self._signal_hunt_cooldown[-12:]),
            max_entry_change_24h_pct=float(
                getattr(scan_cfg, "max_entry_change_24h_pct", None) or 12.0
            ),
            max_scan_change_24h_pct=float(
                getattr(scan_cfg, "max_scan_change_24h_pct", None) or 28.0
            ),
        )
        active_symbol = str(multi_pair.get("active_symbol") or self.cfg.symbol)

        self.backend.ensure_ws(active_symbol)

        # Live: refresh signed balance verification every cycle so §20 Rule 4
        # does not stale-block entries after startup reconcile ages out.
        if sec.live_orders_allowed:
            try:
                from spot_ta_bot.modules.api_integration import SpotApiClient
                from spot_ta_bot.modules.security_failure.failure import note_balance_verification

                acct = SpotApiClient().account_information(force=True)
                note_balance_verification(bool(acct.get("ok")), detail={"source": "cycle_balance", "ok": acct.get("ok")})
            except Exception as exc:  # noqa: BLE001
                logger.warning("cycle balance verify failed: %s", exc)

        result = self.workflow.run(
            symbol=active_symbol,
            interval=self.cfg.kline_interval,
            limit=self.cfg.kline_limit,
            requested_mode=self._requested_mode,
        )
        if not result.get("ok"):
            self.last_error = str(result.get("error") or "workflow_failed")
            err = self._error_status(
                error=self.last_error,
                ctrl=ctrl,
                sec=sec,
                stages=result.get("stages") or {},
            )
            err["symbol"] = active_symbol
            err["primary_symbol"] = self.cfg.symbol
            err["multi_pair"] = multi_pair
            err["market_scanner"] = {
                "ok": scanner_snapshot.get("ok"),
                "scanned_at": scanner_snapshot.get("scanned_at"),
                "watchlist": scanner_snapshot.get("watchlist") or scan_cfg.watchlist,
                "error": scanner_snapshot.get("error"),
            }
            return err

        self.last_error = ""
        candles = result["candles"]
        self.maybe_backtest(candles)

        analysis = result["analysis"]
        market = result["market"]
        structure_raw = result["structure_raw"]
        scored = result["scored"]
        signal = result["signal"]
        risk = result["risk"]
        strategy_decision = result["strategy_decision"]
        fee_preview = result["fee_preview"]
        exec_result = result["execution"]
        trade_mon = result["trade_monitor"]
        pnl = result["portfolio_pnl"]
        price = float(result["price"])
        # If this hunt did not authorize a buy, cool it so rotation can cover more pairs
        # (even while other positions are open — otherwise we re-analyze the same reject).
        try:
            from spot_ta_bot.modules.market_scanner import normalize_symbol as _norm_sym

            raw_active = _norm_sym(active_symbol)
            managing_open = raw_active in {_norm_sym(s) for s in open_syms}
            # score_authorizes_trade is always False by design — use actionable buy / executable candidate.
            authorized = bool(getattr(signal, "allow_trade", False)) and str(
                getattr(signal, "action", "") or ""
            ).lower() == "buy"
            authorized = authorized or bool(scored.get("executable_buy_candidate"))
            pending_here = any(
                str(getattr(o, "order_type", "") or "") == "entry"
                and str(getattr(o, "status", "") or "") in {"open", "partial"}
                and _norm_sym(getattr(o, "symbol", "")) == raw_active
                for o in (getattr(self.execution.portfolio, "pending_orders", None) or [])
            )
            if raw_active and not authorized and not pending_here and not managing_open:
                if raw_active not in self._signal_hunt_cooldown:
                    self._signal_hunt_cooldown.append(raw_active)
                self._signal_hunt_cooldown = self._signal_hunt_cooldown[-20:]
            elif (authorized or pending_here) and raw_active in self._signal_hunt_cooldown:
                self._signal_hunt_cooldown = [s for s in self._signal_hunt_cooldown if s != raw_active]
        except Exception:  # noqa: BLE001
            pass
        # Mark active cycle symbol, then refresh marks for every other open book from scanner mids
        # so multi-pair PnL / equity stays current even when pipeline focuses one pair.
        self.execution.mark(price, symbol=active_symbol)
        try:
            from spot_ta_bot.modules.market_scanner import normalize_symbol as _norm_mark

            active_raw = _norm_mark(active_symbol)
            price_by_raw: dict[str, float] = {}
            for row in scanner_snapshot.get("rows") or []:
                if not isinstance(row, dict):
                    continue
                raw = _norm_mark(str(row.get("symbol_raw") or row.get("symbol") or ""))
                try:
                    px = float(row.get("current_price") or 0)
                except (TypeError, ValueError):
                    px = 0.0
                if raw and px > 0:
                    price_by_raw[raw] = px
            for sym in open_syms:
                raw = _norm_mark(sym)
                if not raw or raw == active_raw:
                    continue
                mid = price_by_raw.get(raw)
                if mid and mid > 0:
                    self.execution.mark(mid, symbol=sym)
        except Exception:  # noqa: BLE001
            pass
        overview = account_overview_from_portfolio(self.execution.portfolio)
        live_binance = None
        asset_mids: dict[str, float] = {}
        for key, mid in (getattr(self.execution.portfolio, "mark_prices", {}) or {}).items():
            try:
                m = float(mid)
            except (TypeError, ValueError):
                continue
            if m <= 0:
                continue
            asset = str(key).upper()
            if asset.endswith("USDT"):
                asset = asset[:-4]
            asset_mids[asset] = m
        if "/" in str(active_symbol) and price > 0:
            asset_mids[str(active_symbol).split("/")[0].upper()] = float(price)
        if credentials_present():
            base = active_symbol.split("/")[0] if "/" in active_symbol else None
            live_binance = fetch_live_spot_balances(
                force=False,
                quote_asset="USDT",
                base_asset=base,
            )
            overview = merge_live_binance_overview(
                overview,
                live_binance,
                price=price,
                symbol=active_symbol,
                asset_mids=asset_mids,
            )
            # Keep local free quote aligned to Binance so buys don't look like equity loss.
            if self.execution.trading_mode == "live" and isinstance(live_binance, dict) and live_binance.get("ok"):
                free = float(
                    live_binance.get("usdt_free")
                    or live_binance.get("quote_free")
                    or live_binance.get("available_usdt")
                    or 0.0
                )
                if free >= 0:
                    self.execution.portfolio.quote_usdt = free
        if self.execution.trading_mode == "live" and credentials_present():
            try:
                performance = performance_from_live_binance(
                    portfolio=self.execution.portfolio,
                    session_started_at=float(self._session_started_at),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("live Binance performance failed: %s", exc)
                performance = performance_from_portfolio(self.execution.portfolio)
        else:
            performance = performance_from_portfolio(self.execution.portfolio)
        ind_vals = (analysis.indicators or {}).get("values") or {}

        status = {
            "project": self.cfg.project_name,
            "prd_section": "admin_panel_3_1",
            "running": self.running,
            "exchange": self.cfg.exchange,
            "market_type": self.cfg.market_type,
            "trading_mode": self._requested_mode,
            "effective_execution_mode": self.execution.trading_mode,
            "symbol": active_symbol,
            "primary_symbol": self.cfg.symbol,
            "cycle": self.cycle,
            "price": price,
            "modules": list(self.cfg.modules),
            "primary_objective": self.cfg.primary_objective,
            "account_overview": overview,
            "live_binance": live_binance,
            "balance_source": overview.get("balance_source") or "simulation",
            "performance": performance,
            "multi_pair": {
                **multi_pair,
                "max_simultaneous_positions": self.cfg.max_simultaneous_positions,
                "universe_sync": scanner_snapshot.get("universe_sync"),
                "watchlist_size": len(scanner_snapshot.get("watchlist") or scan_cfg.watchlist or []),
                "hunt_cooldown": list(self._signal_hunt_cooldown[-12:]),
            },
            "market_scanner": {
                "ok": scanner_snapshot.get("ok"),
                "scanned_at": scanner_snapshot.get("scanned_at"),
                "watchlist": scanner_snapshot.get("watchlist") or scan_cfg.watchlist,
                "tradable_count": scanner_snapshot.get("tradable_count"),
                "passed_filter_count": scanner_snapshot.get("passed_filter_count"),
                "row_count": len(scanner_snapshot.get("rows") or []),
                "skipped": scanner_snapshot.get("skipped"),
                "error": scanner_snapshot.get("error"),
                "multi_pair_enabled": scan_cfg.multi_pair_enabled,
                "universe_sync_enabled": scan_cfg.universe_sync_enabled,
            },
            "system_status": None,  # filled below after full status fields assembled
            "capital": {
                "starting_usdt": overview["initial_capital_usdt"],
                "equity_usdt": overview["current_simulated_equity_usdt"],
                "quote_usdt": overview["available_balance_usdt"],
                "available_balance_usdt": overview["available_balance_usdt"],
                "locked_balance_usdt": overview["locked_balance_usdt"],
                "active_positions": overview["active_positions"],
                "total_trades": overview["total_trades"],
                "total_buy_orders": overview["total_buy_orders"],
                "total_sell_orders": overview["total_sell_orders"],
            },
            "analysis": {
                "ready": analysis.ready,
                "note": analysis.note,
                "indicators": {
                    k: (round(v, 6) if isinstance(v, float) else v) for k, v in ind_vals.items()
                },
                "indicator_signals": (analysis.indicators or {}).get("indicator_signals"),
                "indicator_section": (analysis.indicators or {}).get("section") or "6_technical_indicator_engine",
                "regression": {
                    "section": (analysis.regression or {}).get("section"),
                    "sections": (analysis.regression or {}).get("sections"),
                    "method": (analysis.regression or {}).get("method"),
                    "formula": (analysis.regression or {}).get("formula"),
                    "trend": (analysis.regression or {}).get("trend"),
                    "trend_direction": (analysis.regression or {}).get("trend_direction"),
                    "classification": (analysis.regression or {}).get("classification"),
                    "trend_analysis": (analysis.regression or {}).get("trend_analysis"),
                    "b0": (analysis.regression or {}).get("b0"),
                    "b1": (analysis.regression or {}).get("b1"),
                    "intercept": (analysis.regression or {}).get("intercept"),
                    "slope": (analysis.regression or {}).get("slope"),
                    "r_squared": (analysis.regression or {}).get("r_squared"),
                    "residual_std": (analysis.regression or {}).get("residual_std"),
                    "distance_to_regression": (analysis.regression or {}).get("distance_to_regression"),
                    "slope_bps_per_bar": (analysis.regression or {}).get("slope_bps_per_bar"),
                    "channel_position": (analysis.regression or {}).get("channel_position"),
                    "near_lower": (analysis.regression or {}).get("near_lower"),
                    "near_upper": (analysis.regression or {}).get("near_upper"),
                    "trendline": (analysis.regression or {}).get("trendline"),
                    "regression_line": (analysis.regression or {}).get("regression_line"),
                    "regression_channel": (analysis.regression or {}).get("regression_channel"),
                    "channel": (analysis.regression or {}).get("channel"),
                    "signals_enabled": (analysis.regression or {}).get("signals_enabled"),
                    "visibility": (analysis.regression or {}).get("visibility"),
                    "auto_drawing": (analysis.regression or {}).get("auto_drawing"),
                    "channel_signals": (analysis.regression or {}).get("channel_signals"),
                    "drawing_rules": (analysis.regression or {}).get("drawing_rules"),
                    "history_markers": (analysis.regression or {}).get("history_markers"),
                    "config": (analysis.regression or {}).get("config"),
                },
                "indicator_config": (analysis.indicators or {}).get("config"),
            },
            "market": {
                "ready": market.ready,
                "structure": market.structure,
                "support_resistance": market.support_resistance,
                "market_structure": getattr(market, "market_structure", None)
                or (structure_raw or {}).get("market_structure"),
                "order_book": market.order_book,
                "volume": market.volume,
                "volatility": market.volatility,
                "section": "7_automatic_market_structure_analysis",
            },
            "multi_timeframe": _mtf_status_block(result.get("multi_timeframe")),
            "strategies": _strategies_status_block(result.get("strategies"), scored),
            "market_detection": result.get("market_detection"),
            "buy_candidate": result.get("buy_candidate") or scored.get("buy_candidate"),
            "risk_validation": result.get("risk_validation") or scored.get("risk_validation"),
            "position_sizing": result.get("position_sizing") or scored.get("position_sizing"),
            "order_placement": result.get("order_placement") or scored.get("order_placement"),
            "fill_confirmation": result.get("fill_confirmation") or scored.get("fill_confirmation"),
            "protection_and_exit": result.get("protection_and_exit") or scored.get("protection_and_exit"),
            "stop_take_engine": result.get("stop_take_engine") or scored.get("stop_take_engine"),
            "fee_net_profit": result.get("fee_net_profit") or scored.get("fee_net_profit"),
            "trading_modes": result.get("trading_modes")
            or (result.get("stages") or {}).get("trading_modes"),
            "signal_management": result.get("signal_management"),
            "trade_completion": result.get("trade_completion") or scored.get("trade_completion"),
            "trade_placement": result.get("trade_placement")
            or {
                "section": "11_how_the_bot_should_place_a_trade",
                "current_step": "trade_completion",
                "hard_rule": "no_immediate_buy_on_single_indicator",
            },
            "signal": {
                "section": "9_signal_generation_engine",
                "sections": [
                    "9_signal_generation_engine",
                    "9.1_signal_scoring",
                    "9.2_mandatory_signal_conditions",
                ],
                "signal_id": scored.get("signal_id") or getattr(signal, "signal_id", ""),
                "strategy_id": scored.get("strategy_id"),
                "strategy_min_signal_score": scored.get("strategy_min_signal_score"),
                "buy_candidate": scored.get("buy_candidate"),
                "action": signal.action,
                "allow_trade": signal.allow_trade,
                "confidence": signal.confidence,
                "score": scored.get("score"),
                "classification": scored.get("classification"),
                "classification_label": scored.get("classification_label"),
                "scoring": scored.get("scoring"),
                "score_authorizes_trade": False,
                "engineering_parameters_only": True,
                "executable_buy_candidate": scored.get("executable_buy_candidate"),
                "mandatory_conditions": scored.get("mandatory_conditions"),
                "analysis_snapshot": {
                    "signal_id": (scored.get("analysis_snapshot") or {}).get("signal_id"),
                    "captured_at": (scored.get("analysis_snapshot") or {}).get("captured_at"),
                    "price": (scored.get("analysis_snapshot") or {}).get("price"),
                    "has_indicators": bool(((scored.get("analysis_snapshot") or {}).get("indicators") or {}).get("values")),
                    "has_regression": bool((scored.get("analysis_snapshot") or {}).get("regression")),
                    "has_mtf": bool((scored.get("analysis_snapshot") or {}).get("multi_timeframe")),
                },
                "reasons": list(signal.reasons),
                "confirmations": list(signal.confirmations),
                "required_confirmations": signal.required_confirmations,
                "factor_breakdown": scored.get("factor_breakdown")
                or list(getattr(signal, "factor_breakdown", ()) or ()),
                "inputs_used": scored.get("inputs_used")
                or list(getattr(signal, "inputs_used", ()) or ()),
                "buy_factor_count": scored.get("buy_factor_count"),
                "sell_factor_count": scored.get("sell_factor_count"),
                "block_factor_count": scored.get("block_factor_count"),
                "centralized": True,
                "regression_channel_signals": (analysis.regression or {}).get("channel_signals"),
                "mtf": scored.get("mtf"),
                "mtf_applied": scored.get("mtf_applied"),
                "spot_only": False,
                "never_opens_short": True,
                "note": scored.get("note"),
            },
            "risk": {
                "allow": risk.allow,
                "reason": risk.reason,
                "drawdown_pct": risk.drawdown_pct,
                "position_size_usdt": risk.position_size_usdt,
                "stop_loss_pct": risk.stop_loss_pct,
                "take_profit_pct": risk.take_profit_pct,
            },
            "fees": fee_preview,
            "strategy_decision": {
                "execute": strategy_decision.get("execute"),
                "reason": strategy_decision.get("reason"),
                "emits": strategy_decision.get("emits"),
            },
            "order_intent": result.get("intent"),
            "risk_approval": result.get("approval"),
            "execution": exec_result,
            "trade_monitor": trade_mon,
            "analytics": {
                **(pnl.get("pnl") or {}),
                # Keep analytics cards aligned with Binance-real Performance in live.
                "realized_net_profit_usdt": performance.get("total_realized_net_pnl_usdt"),
                "unrealized_pnl_usdt": performance.get("unrealized_pnl_usdt"),
                "daily_pnl_usdt": performance.get("daily_pnl_usdt"),
                "weekly_pnl_usdt": performance.get("weekly_pnl_usdt"),
                "monthly_pnl_usdt": performance.get("monthly_pnl_usdt"),
                "fees_usdt": performance.get("total_trading_fees_usdt"),
                "win_rate": performance.get("win_rate"),
                "profit_factor": performance.get("profit_factor"),
                "profit_factor_display": performance.get("profit_factor_display"),
                "maximum_drawdown_pct": performance.get("maximum_drawdown_pct"),
                "equity_usdt": performance.get("equity_usdt")
                or overview.get("current_simulated_equity_usdt"),
                "balance_source": performance.get("balance_source") or overview.get("balance_source"),
            },
            "portfolio_pnl": pnl,
            "backtest": self.last_backtest,
            "api_monitor": self.backend.market_data.monitor.as_dict(),
            "websocket": self.backend.websocket.status(),
            "backend_engines": self.backend.engine_status_block(),
            "backend_engine_catalog": list(BACKEND_ENGINES),
            "market_structure_engine": structure_raw,
            "workflow": list(WORKFLOW_STAGES),
            "workflow_stages": {
                name: {
                    "status": (result["stages"].get(name) or {}).get("status"),
                    **{
                        k: v
                        for k, v in (result["stages"].get(name) or {}).items()
                        if k not in ("status", "values", "config", "result", "sr")
                    },
                }
                for name in WORKFLOW_STAGES
            },
            "order_path": "strategy_intent → risk_approval → order_management",
            "invariant": result.get("invariant"),
            "security": {
                "live_orders_allowed": (live_execution_authorized()[0]),
                "reason": (live_execution_authorized()[1]),
                "spot_live_orders_allowed": sec.live_orders_allowed,
                "spot_reason": sec.reason,
                "legal_requirements_verified": sec.legal_requirements_verified,
                "live_trading_enabled_flag": sec.live_trading_enabled_flag,
                "api_key_present": sec.api_key_present,
                "withdraw_permission_forbidden": sec.withdraw_permission_forbidden,
                "security_is_mandatory": True,
                "never_auto_enable_live_after_restart": True,
            },
            "security_failure": result.get("security_failure"),
            "failure_gates": result.get("failure_gates"),
            "startup_reconcile": self.startup_reconcile,
            "strategy_controls": ctrl.as_dict(),
            "spot_only": False,
            "simulation_capital_usdt": self.cfg.starting_capital_usdt,
            "database": self.db.health(),
            "error": None,
        }
        status["system_status"] = system_status_from_runtime(
            api_monitor=status["api_monitor"],
            websocket=status["websocket"],
            workflow_stages=status["workflow_stages"],
            analysis=status["analysis"],
            strategy_decision=status["strategy_decision"],
            strategy_controls=status["strategy_controls"],
            risk=status["risk"],
            trading_mode=status["trading_mode"],
            effective_execution_mode=status["effective_execution_mode"],
            live_orders_allowed=live_execution_authorized()[0],
            security_reason=live_execution_authorized()[1],
        )
        status["_candles_for_db"] = candles
        db_write = self.db.persist_cycle(status)
        status.pop("_candles_for_db", None)
        status["database_writes"] = db_write
        status["database"] = self.db.health()
        write_status(self.cfg.status_path, status)
        return status

    def run_forever(self) -> None:
        self.running = True
        self.db_startup = self.db.startup()
        self.ensure_security_startup()
        logger.info(
            "starting %s mode=%s workflow_stages=%d backend_engines=%d db_pg=%s db_redis=%s live_allowed=%s",
            self.cfg.project_name,
            self._requested_mode,
            len(WORKFLOW_STAGES),
            len(BACKEND_ENGINES),
            (self.db_startup.get("postgres") or {}).get("ok"),
            (self.db_startup.get("redis") or {}).get("ok"),
            live_execution_authorized()[0],
        )
        try:
            while self.running:
                try:
                    status = self.tick()
                    logger.info(
                        "cycle=%s symbol=%s px=%s equity=%.2f signal=%s score=%s route=%s stages_ok=%s api_ok=%s",
                        status.get("cycle"),
                        status.get("symbol"),
                        status.get("price"),
                        (status.get("capital") or {}).get("equity_usdt") or 0,
                        (status.get("signal") or {}).get("action"),
                        (status.get("signal") or {}).get("score"),
                        (status.get("multi_pair") or {}).get("reason"),
                        sum(
                            1
                            for s in (status.get("workflow_stages") or {}).values()
                            if (s or {}).get("status") == "ok"
                        ),
                        (status.get("api_monitor") or {}).get("ok"),
                    )
                except Exception as exc:  # noqa: BLE001
                    # Never let one cycle crash kill live hunting / open books.
                    self.last_error = str(exc)[:400]
                    logger.exception("cycle failed (continuing): %s", exc)
                time.sleep(max(0.5, float(self.cfg.poll_interval_sec)))
        finally:
            self.running = False
            self.backend.websocket.stop()
            try:
                write_status(self.cfg.status_path, {**self.tick(), "running": False})
            except Exception:  # noqa: BLE001
                pass
