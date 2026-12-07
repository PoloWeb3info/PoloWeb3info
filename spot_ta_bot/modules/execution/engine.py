"""Paper/sim spot execution + SL/TP; live Binance Spot when legally unlocked (PRD §2 #8 #9 #11 #15)."""

from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass, field
from typing import Any

from spot_ta_bot.modules.risk.engine import RiskDecision
from spot_ta_bot.modules.signals.engine import TradeSignal
from spot_ta_bot.security import security_state


@dataclass
class OpenPosition:
    symbol: str
    qty: float
    entry_px: float
    stop_px: float
    take_px: float
    opened_at: float
    size_usdt: float
    protection_meta: dict = field(default_factory=dict)


@dataclass
class PendingOrder:
    order_id: str
    symbol: str
    side: str  # buy | sell
    order_type: str  # limit | market | entry
    qty: float
    price: float | None
    status: str = "open"  # open | canceled | filled
    created_at: float = 0.0
    meta: dict = field(default_factory=dict)


@dataclass
class Portfolio:
    quote_usdt: float
    base_qty: float = 0.0
    starting_capital_usdt: float = 100.0
    fills: list[dict] = field(default_factory=list)
    realized_pnl_usdt: float = 0.0
    fees_usdt: float = 0.0
    # Multi-position book: normalized symbol → OpenPosition (up to MAX_SIMULTANEOUS_POSITIONS).
    positions: dict[str, OpenPosition] = field(default_factory=dict)
    mark_prices: dict[str, float] = field(default_factory=dict)
    mark_px: float = 0.0
    pending_orders: list[PendingOrder] = field(default_factory=list)
    _context_symbol: str | None = None

    @staticmethod
    def _key(symbol: str | None) -> str:
        return str(symbol or "").replace("/", "").replace("-", "").replace(" ", "").upper()

    def position_for(self, symbol: str | None) -> OpenPosition | None:
        if not symbol:
            return None
        return self.positions.get(self._key(symbol))

    def open_symbols(self) -> list[str]:
        return [p.symbol for p in self.positions.values()]

    def open_position_count(self) -> int:
        return len(self.positions)

    @property
    def position(self) -> OpenPosition | None:
        """Compat: active-cycle position, else sole open position."""
        if self._context_symbol:
            pos = self.positions.get(self._key(self._context_symbol))
            if pos is not None:
                return pos
        if len(self.positions) == 1:
            return next(iter(self.positions.values()))
        return None

    @position.setter
    def position(self, pos: OpenPosition | None) -> None:
        if pos is None:
            key = self._key(self._context_symbol) if self._context_symbol else ""
            if key and key in self.positions:
                self.positions.pop(key, None)
            elif len(self.positions) == 1:
                self.positions.clear()
            self.base_qty = float(self.position.qty) if self.position else 0.0
            return
        key = self._key(pos.symbol)
        self.positions[key] = pos
        self._context_symbol = pos.symbol
        self.base_qty = float(pos.qty)

    @property
    def equity_usdt(self) -> float:
        pos_val = 0.0
        for key, pos in self.positions.items():
            px = float(self.mark_prices.get(key) or 0.0)
            entry = float(pos.entry_px or 0.0)
            # Ignore cross-pair contaminated marks (e.g. ETH stamped on JUP).
            if entry > 0 and px > 0 and (px > entry * 5.0 or px < entry * 0.2):
                px = entry
            if px <= 0 and self._key(self._context_symbol) == key:
                cand = float(self.mark_px or 0.0)
                if entry <= 0 or not (cand > entry * 5.0 or cand < entry * 0.2):
                    px = cand
            if px <= 0:
                px = entry
            pos_val += float(pos.qty) * px
        if not self.positions and self.base_qty and self.mark_px > 0:
            pos_val = self.base_qty * self.mark_px
        return float(self.quote_usdt + pos_val)


class ExecutionEngine:
    name = "execution"
    FEE_RATE = 0.001  # 0.1% sim fee each side

    def __init__(self, *, starting_capital_usdt: float, trading_mode: str) -> None:
        if trading_mode not in {"simulation", "paper", "live", "backtest"}:
            raise ValueError("trading_mode invalid")
        # normalize paper -> simulation ledger
        self.trading_mode = "simulation" if trading_mode == "paper" else trading_mode
        self.portfolio = Portfolio(
            quote_usdt=float(starting_capital_usdt),
            starting_capital_usdt=float(starting_capital_usdt),
        )
        self._live_client = None
        self._symbol_filters: dict[str, dict[str, float]] = {}
        self.max_positions = max(1, int(os.getenv("MAX_SIMULTANEOUS_POSITIONS") or 6))

    def _fee(self, notional: float) -> float:
        return abs(notional) * self.FEE_RATE

    def _live_enabled(self) -> bool:
        return self.trading_mode == "live" and bool(security_state().live_orders_allowed)

    def _can_open_symbol(self, symbol: str) -> bool:
        if self.portfolio.position_for(symbol) is not None:
            return False
        return self.portfolio.open_position_count() < int(self.max_positions)

    def _api(self) -> Any:
        if self._live_client is None:
            from spot_ta_bot.modules.api_integration.client import SpotApiClient

            self._live_client = SpotApiClient()
        return self._live_client

    @staticmethod
    def _binance_symbol(symbol: str) -> str:
        return str(symbol or "").replace("/", "").replace("-", "").replace(" ", "").upper()

    def _max_live_size(self, requested: float) -> float:
        # VBR Top 100 path prefers $100/trade; fall back to LIVE_MAX_POSITION_USDT then 100.
        cap = float(os.getenv("VBR_MAX_POSITION_USDT") or os.getenv("LIVE_MAX_POSITION_USDT") or 100.0)
        return max(0.0, min(float(requested), cap))

    def _filters_for(self, symbol: str) -> dict[str, float]:
        key = self._binance_symbol(symbol)
        if key in self._symbol_filters:
            return self._symbol_filters[key]
        step = 1e-6
        tick = 1e-6
        min_qty = 0.0
        min_notional = 5.0
        try:
            info = self._api().exchange_information(symbols=[key], force=True)
            rows = info.get("symbols") if isinstance(info, dict) else None
            row = None
            if isinstance(rows, dict):
                row = rows.get(key)
            elif isinstance(rows, list):
                for r in rows:
                    if str((r or {}).get("symbol") or "").upper() == key:
                        row = r
                        break
            filters = (row or {}).get("filters") if isinstance(row, dict) else None
            # Normalized shape from BinancePublicClient.fetch_exchange_info
            if isinstance(filters, dict) and "step_size" in filters:
                step = float(filters.get("step_size") or step) or step
                tick = float(filters.get("tick_size") or tick) or tick
                min_qty = float(filters.get("min_qty") or min_qty)
                min_notional = float(filters.get("min_notional") or min_notional) or min_notional
            elif isinstance(filters, list):
                for f in filters:
                    fid = str(f.get("filterType") or "")
                    if fid == "LOT_SIZE":
                        step = float(f.get("stepSize") or step)
                        min_qty = float(f.get("minQty") or min_qty)
                    elif fid == "PRICE_FILTER":
                        tick = float(f.get("tickSize") or tick)
                    elif fid in {"NOTIONAL", "MIN_NOTIONAL"}:
                        min_notional = float(f.get("minNotional") or f.get("notional") or min_notional)
        except Exception:  # noqa: BLE001
            pass
        out = {"step": step, "tick": tick, "min_qty": min_qty, "min_notional": min_notional}
        self._symbol_filters[key] = out
        return out

    @staticmethod
    def _floor_to_step(value: float, step: float) -> float:
        if step <= 0:
            return float(value)
        precision = max(0, int(round(-math.log10(step)))) if step < 1 else 0
        floored = math.floor(float(value) / step + 1e-12) * step
        return float(f"{floored:.{precision}f}")

    def _round_order(self, *, symbol: str, qty: float, price: float) -> tuple[float, float]:
        f = self._filters_for(symbol)
        px = self._floor_to_step(price, f["tick"])
        q = self._floor_to_step(qty, f["step"])
        if q < f["min_qty"]:
            q = 0.0
        if px * q < f["min_notional"]:
            q = 0.0
        return q, px

    @staticmethod
    def _norm_sym(symbol: str | None) -> str:
        return str(symbol or "").replace("/", "").replace("-", "").replace(" ", "").upper()

    def mark(self, price: float, *, symbol: str | None = None) -> None:
        """Update mark price for the given symbol (multi-position book).

        Hard rule: never stamp a cycle price onto a *different* pair.
        Without symbol: only the sole open position may inherit mark_px (sim/compat).
        """
        px = float(price)
        self.portfolio.mark_px = px
        if symbol:
            key = self._norm_sym(symbol)
            self.portfolio.mark_prices[key] = px
            self.portfolio._context_symbol = symbol
            return
        # Multi-pair live: refuse ambiguous mark updates.
        if len(self.portfolio.positions) == 1:
            only_key = next(iter(self.portfolio.positions))
            self.portfolio.mark_prices[only_key] = px

    def manage_exits(self, price: float, *, symbol: str | None = None) -> dict[str, Any] | None:
        """Automatic SL/TP management (PRD §2 #9).

        Multi-pair hard rule: never evaluate exits with another symbol's price.
        Live mode: exchange OCO owns exits — do not sim-close from local mark.
        """
        if price <= 0:
            return None
        pos = self.portfolio.position_for(symbol) if symbol else self.portfolio.position
        if not pos:
            return None
        if symbol is not None and self._norm_sym(symbol) != self._norm_sym(pos.symbol):
            return None
        if self._live_enabled():
            return None
        # Extra sanity: ignore absurd marks far beyond configured stop/take band.
        if pos.entry_px > 0:
            move_pct = abs(price / pos.entry_px - 1.0) * 100.0
            band = max(abs(pos.entry_px - pos.stop_px), abs(pos.take_px - pos.entry_px)) / pos.entry_px * 100.0
            if move_pct > max(25.0, band * 5.0):
                return None
        hit_sl = price <= pos.stop_px
        hit_tp = price >= pos.take_px
        if not (hit_sl or hit_tp):
            return None
        fill_px = float(pos.stop_px if hit_sl else pos.take_px) or float(price)
        return self._close(fill_px, reason="stop_loss" if hit_sl else "take_profit", symbol=pos.symbol)

    def _close(self, price: float, reason: str, *, symbol: str | None = None) -> dict[str, Any]:
        pos = self.portfolio.position_for(symbol) if symbol else self.portfolio.position
        if not pos:
            return {"executed": False, "reason": "no_position"}
        self.portfolio._context_symbol = pos.symbol
        notional = pos.qty * price
        fee = self._fee(notional)
        entry_fee_alloc = self._fee(pos.size_usdt)
        pnl = (price - pos.entry_px) * pos.qty - fee - entry_fee_alloc
        self.portfolio.quote_usdt += notional - fee
        self.portfolio.realized_pnl_usdt += pnl
        self.portfolio.fees_usdt += fee
        fill = {
            "side": "sell",
            "symbol": pos.symbol,
            "qty": pos.qty,
            "price": price,
            "fee": fee,
            "commission": fee,
            "commission_asset": "USDT",
            "pnl": pnl,
            "reason": reason,
            "ts": time.time(),
            "mode": self.trading_mode,
            "order_status": "FILLED",
        }
        self.portfolio.fills.append(fill)
        # OCO: cancel sibling protective exits for this symbol only
        self.cancel_pending_orders(kinds=("stop_loss", "take_profit"), symbol=pos.symbol)
        self.portfolio.position = None
        return {"executed": True, "fill": fill, "oco_canceled_siblings": True}

    def partial_close(self, *, qty: float, price: float, reason: str = "partial_take_profit") -> dict[str, Any]:
        """Sell part of long inventory (spot only — never opens a short)."""
        pos = self.portfolio.position
        if not pos:
            return {"executed": False, "reason": "no_position"}
        sell_qty = min(float(qty), float(pos.qty))
        if sell_qty <= 0:
            return {"executed": False, "reason": "invalid_qty"}
        if sell_qty >= float(pos.qty) - 1e-12:
            return self._close(price, reason=reason)

        notional = sell_qty * price
        fee = self._fee(notional)
        entry_fee_alloc = self._fee(pos.size_usdt) * (sell_qty / pos.qty)
        pnl = (price - pos.entry_px) * sell_qty - fee - entry_fee_alloc
        self.portfolio.quote_usdt += notional - fee
        self.portfolio.realized_pnl_usdt += pnl
        self.portfolio.fees_usdt += fee
        fill = {
            "side": "sell",
            "symbol": pos.symbol,
            "qty": sell_qty,
            "price": price,
            "fee": fee,
            "commission": fee,
            "commission_asset": "USDT",
            "pnl": pnl,
            "reason": reason,
            "ts": time.time(),
            "mode": self.trading_mode,
            "partial": True,
            "order_status": "FILLED",
        }
        self.portfolio.fills.append(fill)
        remain = pos.qty - sell_qty
        remain_frac = remain / pos.qty if pos.qty else 0.0
        pos.qty = remain
        pos.size_usdt = pos.size_usdt * remain_frac
        self.portfolio.base_qty = remain
        return {"executed": True, "fill": fill, "remaining_qty": remain, "spot_only": True}

    def execute(self, signal: TradeSignal, risk: RiskDecision, *, price: float) -> dict[str, Any]:
        self.mark(price, symbol=getattr(signal, "symbol", None))
        exit_fill = self.manage_exits(price, symbol=getattr(signal, "symbol", None))
        if exit_fill:
            return exit_fill

        # Live path — PRD §2 #15 hard gate
        sec = security_state()
        if self.trading_mode == "live":
            if not sec.live_orders_allowed:
                return {
                    "executed": False,
                    "mode": "live",
                    "reason": f"live_blocked:{sec.reason}",
                    "security": sec.reason,
                    "action": signal.action,
                }

        if not risk.allow:
            return {
                "executed": False,
                "mode": self.trading_mode,
                "reason": risk.reason,
                "action": signal.action,
            }

        if signal.action == "buy" and self._can_open_symbol(signal.symbol) and price > 0:
            # Live buys must hit Binance via submit_pending_entry — never invent a local fill.
            if self.trading_mode == "live" or self._live_enabled():
                return {
                    "executed": False,
                    "mode": "live",
                    "reason": "live_buy_requires_exchange_pending_entry",
                    "action": signal.action,
                    "hint": "use_submit_pending_entry_marketable_or_limit",
                }
            size = min(risk.position_size_usdt, self.portfolio.quote_usdt)
            if size < 5:
                return {"executed": False, "mode": self.trading_mode, "reason": "insufficient_quote"}
            fee = self._fee(size)
            qty = (size - fee) / price
            self.portfolio.quote_usdt -= size
            stop = price * (1 - risk.stop_loss_pct / 100.0)
            take = price * (1 + risk.take_profit_pct / 100.0)
            self.portfolio._context_symbol = signal.symbol
            self.portfolio.position = OpenPosition(
                symbol=signal.symbol,
                qty=qty,
                entry_px=price,
                stop_px=stop,
                take_px=take,
                opened_at=time.time(),
                size_usdt=size,
            )
            self.portfolio.fees_usdt += fee
            fill = {
                "side": "buy",
                "symbol": signal.symbol,
                "qty": qty,
                "price": price,
                "fee": fee,
                "commission": fee,
                "commission_asset": "USDT",
                "pnl": 0.0,
                "reason": "signal_buy",
                "ts": time.time(),
                "mode": self.trading_mode,
                "order_status": "FILLED",
                "stop_px": stop,
                "take_px": take,
            }
            self.portfolio.fills.append(fill)
            return {"executed": True, "fill": fill}

        if signal.action == "sell" and self.portfolio.position_for(signal.symbol) is not None:
            return self._close(price, reason="signal_sell", symbol=signal.symbol)

        return {
            "executed": False,
            "mode": self.trading_mode,
            "reason": "no_actionable_fill",
            "action": signal.action,
        }

    def submit_pending_entry(
        self,
        *,
        symbol: str,
        qty: float,
        limit_price: float,
        style: str = "limit",
        post_only: bool = False,
        entry_timeout_sec: float = 60.0,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Park a limit/post-only entry — does not chase; fill only if price trades to limit.

        Live mode: POST signed LIMIT BUY to Binance Spot (gated by security_state).
        When MARKET_TYPE=futures, spot live entries are hard-blocked — use futures engine.
        """
        try:
            from spot_ta_bot.modules.futures.config import market_type_is_futures

            if market_type_is_futures() and self._live_enabled():
                return {
                    "ok": False,
                    "executed": False,
                    "reason": "spot_live_disabled_futures_mode",
                    "market_type": "futures",
                    "hint": "Use futures USDT-M engine for live entries",
                }
        except Exception:  # noqa: BLE001
            pass
        if qty <= 0 or limit_price <= 0:
            return {"ok": False, "executed": False, "reason": "invalid_pending_entry"}
        if not self._can_open_symbol(symbol):
            return {
                "ok": False,
                "executed": False,
                "reason": "max_positions_or_symbol_open",
                "open_positions": self.portfolio.open_position_count(),
                "max_positions": self.max_positions,
            }
        # Cap live notional for safety
        if self._live_enabled():
            notional = float(qty) * float(limit_price)
            capped = self._max_live_size(notional)
            if capped < 5:
                return {"ok": False, "executed": False, "reason": "live_size_below_min", "mode": "live"}
            qty = capped / float(limit_price)
            qty, limit_price = self._round_order(symbol=symbol, qty=qty, price=float(limit_price))
            if qty <= 0 or limit_price <= 0:
                return {"ok": False, "executed": False, "reason": "live_qty_round_failed", "mode": "live"}

        order_id = f"entry_{int(time.time() * 1000)}_{len(self.portfolio.pending_orders)}"
        exchange_order_id: int | None = None
        client_order_id = order_id[:32]
        live_submit: dict[str, Any] | None = None

        if self._live_enabled():
            params: dict[str, Any] = {
                "symbol": self._binance_symbol(symbol),
                "side": "BUY",
                "type": "LIMIT",
                "timeInForce": "GTC",
                "quantity": f"{qty:.8f}".rstrip("0").rstrip(".") if qty >= 1 else f"{qty:.8f}",
                "price": f"{limit_price:.8f}".rstrip("0").rstrip("."),
                "newClientOrderId": client_order_id,
            }
            if post_only:
                # Binance Spot LIMIT_MAKER = post-only
                params["type"] = "LIMIT_MAKER"
                params.pop("timeInForce", None)
            live_submit = self._api().new_order(params, force=True)
            if not live_submit.get("ok"):
                return {
                    "ok": False,
                    "executed": False,
                    "pending": False,
                    "reason": "live_new_order_rejected",
                    "mode": "live",
                    "exchange": live_submit,
                }
            raw = live_submit.get("order") or {}
            try:
                exchange_order_id = int(raw.get("orderId"))
            except (TypeError, ValueError):
                exchange_order_id = None
            order_id = str(exchange_order_id or order_id)

        order = PendingOrder(
            order_id=str(order_id),
            symbol=symbol,
            side="buy",
            order_type="entry",
            qty=float(qty),
            price=float(limit_price),
            status="open",
            created_at=time.time(),
            meta={
                "style": style,
                "post_only": bool(post_only),
                "entry_timeout_sec": float(entry_timeout_sec),
                "chase_price": False,
                "filled_qty": 0.0,
                "live": self._live_enabled(),
                "exchange_order_id": exchange_order_id,
                "client_order_id": client_order_id,
                "exchange_submit": {
                    "ok": bool((live_submit or {}).get("ok")),
                    "status": (live_submit or {}).get("order", {}).get("status") if live_submit else None,
                }
                if live_submit
                else None,
                **(meta or {}),
            },
        )
        self.portfolio.pending_orders.append(order)

        # Marketable / non-post-only live entries should fill immediately — poll once (no recurse).
        immediate_fill: dict[str, Any] | None = None
        if self._live_enabled() and not post_only and exchange_order_id is not None:
            try:
                time.sleep(0.15)
                q = self._api().query_order(
                    self._binance_symbol(symbol),
                    order_id=int(exchange_order_id),
                    orig_client_order_id=client_order_id,
                    force=True,
                )
                raw_q = (q.get("order") if isinstance(q, dict) else None) or {}
                st = str(raw_q.get("status") or "").upper()
                exec_qty = float(raw_q.get("executedQty") or 0.0)
                if st in {"FILLED", "PARTIALLY_FILLED"} and exec_qty > 0:
                    avg_px = float(raw_q.get("price") or limit_price or 0)
                    try:
                        cumm = float(raw_q.get("cummulativeQuoteQty") or 0)
                        if cumm > 0 and exec_qty > 0:
                            avg_px = cumm / exec_qty
                    except (TypeError, ValueError):
                        pass
                    immediate_fill = self._apply_entry_fill(
                        order=order,
                        qty=exec_qty,
                        fill_px=float(avg_px or limit_price or 0),
                        fee=self._fee(exec_qty * float(avg_px or limit_price or 0)),
                        now=time.time(),
                        reason=f"live_immediate_entry_fill:{style}:{st.lower()}",
                        order_status=st,
                        cumulative_filled_qty=exec_qty,
                    )
                    if immediate_fill.get("order_status") == "REJECTED":
                        immediate_fill = None
                    elif st == "FILLED":
                        order.status = "filled"
            except Exception:  # noqa: BLE001
                immediate_fill = None

        out = {
            "ok": True,
            "executed": bool(immediate_fill),
            "pending": immediate_fill is None and order.status in {"open", "partial"},
            "order_id": order.order_id,
            "style": style,
            "post_only": bool(post_only),
            "limit_price": float(limit_price),
            "qty": float(qty),
            "mode": self.trading_mode,
            "chase_price": False,
            "live": self._live_enabled(),
            "exchange_order_id": exchange_order_id,
        }
        if immediate_fill is not None:
            out["fill"] = immediate_fill
            out["gate"] = "pending_entry_fill"
        return out

    def _apply_entry_fill(
        self,
        *,
        order: PendingOrder,
        qty: float,
        fill_px: float,
        fee: float,
        now: float,
        reason: str,
        order_status: str = "FILLED",
        cumulative_filled_qty: float | None = None,
    ) -> dict[str, Any]:
        """Apply a (possibly incremental) entry fill. Supports live PARTIALLY_FILLED deltas."""
        qty = float(qty)
        fill_px = float(fill_px)
        if qty <= 0 or fill_px <= 0:
            return {"side": "buy", "symbol": order.symbol, "reason": "invalid_fill_qty", "order_status": "REJECTED"}
        size = qty * fill_px
        stop = fill_px * 0.99
        take = fill_px * 1.015
        if self.trading_mode != "live":
            self.portfolio.quote_usdt = max(0.0, self.portfolio.quote_usdt - size - fee)
        existing = self.portfolio.position_for(order.symbol)
        if existing is None and not self._can_open_symbol(order.symbol):
            return {"side": "buy", "symbol": order.symbol, "reason": "max_positions_reached", "order_status": "REJECTED"}
        self.portfolio._context_symbol = order.symbol
        if existing is not None:
            # Average into the open book for incremental / partial fills.
            new_qty = float(existing.qty) + qty
            if new_qty <= 0:
                return {"side": "buy", "symbol": order.symbol, "reason": "invalid_aggregate_qty", "order_status": "REJECTED"}
            avg_px = ((float(existing.entry_px) * float(existing.qty)) + (fill_px * qty)) / new_qty
            existing.qty = new_qty
            existing.entry_px = avg_px
            existing.size_usdt = float(existing.size_usdt or 0.0) + size
            existing.stop_px = avg_px * 0.99
            existing.take_px = avg_px * 1.015
            stop = float(existing.stop_px)
            take = float(existing.take_px)
            self.portfolio.position = existing
        else:
            self.portfolio.position = OpenPosition(
                symbol=order.symbol,
                qty=qty,
                entry_px=fill_px,
                stop_px=stop,
                take_px=take,
                opened_at=now,
                size_usdt=size,
            )
        self.portfolio.fees_usdt += fee
        filled_cum = float(
            cumulative_filled_qty
            if cumulative_filled_qty is not None
            else (float(order.meta.get("filled_qty") or 0.0) + qty)
        )
        order.meta["filled_qty"] = filled_cum
        status_u = str(order_status or "FILLED").upper()
        order.status = "filled" if status_u == "FILLED" else "partial"
        fill = {
            "side": "buy",
            "symbol": order.symbol,
            "qty": qty,
            "price": fill_px,
            "fee": fee,
            "commission": fee,
            "commission_asset": "USDT",
            "pnl": 0.0,
            "reason": reason,
            "ts": now,
            "mode": self.trading_mode,
            "order_id": order.order_id,
            "order_status": status_u,
            "stop_px": stop,
            "take_px": take,
            "partial": status_u == "PARTIALLY_FILLED",
            "filled_qty_cumulative": filled_cum,
        }
        self.portfolio.fills.append(fill)
        # Protective exits are placed by §11 Step 7 (avoid double OCO → kill-switch).
        return fill

    def process_pending_entries(self, price: float, *, now: float | None = None) -> dict[str, Any]:
        """Fill resting entries if price reaches limit; timeout → cancel/verify/reconcile (no resubmit).

        Live mode polls Binance order status instead of simulating a fill from mark price.
        """
        from spot_ta_bot.modules.trade_placement.order_placement import handle_unfilled_timeout

        now = float(now if now is not None else time.time())
        # Do not call mark(price) here — cycle price belongs to the active symbol only.
        filled: list[dict[str, Any]] = []
        timeouts: list[dict[str, Any]] = []
        still: list[PendingOrder] = []

        for order in self.portfolio.pending_orders:
            if order.order_type != "entry" or order.status not in {"open", "partial"}:
                still.append(order)
                continue

            timeout_sec = float((order.meta or {}).get("entry_timeout_sec") or 60.0)
            age = now - float(order.created_at or 0)
            limit_px = float(order.price or 0)
            live_order = bool((order.meta or {}).get("live")) and self._live_enabled()

            if live_order:
                # Always poll exchange for live entries (even after a partial opened a position).
                ex_id = (order.meta or {}).get("exchange_order_id")
                q = self._api().query_order(
                    self._binance_symbol(order.symbol),
                    order_id=int(ex_id) if ex_id else None,
                    orig_client_order_id=str((order.meta or {}).get("client_order_id") or "") or None,
                    force=True,
                )
                raw = (q.get("order") if isinstance(q, dict) else None) or {}
                status = str(raw.get("status") or "").upper()
                order.meta["exchange_status"] = status
                already = float(order.meta.get("filled_qty") or 0.0)
                exec_qty = float(raw.get("executedQty") or 0.0)
                avg_px = float(raw.get("price") or limit_px or 0)
                try:
                    cumm = float(raw.get("cummulativeQuoteQty") or 0)
                    if cumm > 0 and exec_qty > 0:
                        avg_px = cumm / exec_qty
                except (TypeError, ValueError):
                    pass

                if status in {"FILLED", "PARTIALLY_FILLED"} and exec_qty > already + 1e-12:
                    delta = exec_qty - already
                    # Fee on the incremental notional only.
                    fee = self._fee(delta * (avg_px or limit_px or 0))
                    fill = self._apply_entry_fill(
                        order=order,
                        qty=delta,
                        fill_px=float(avg_px or limit_px or 0),
                        fee=fee,
                        now=now,
                        reason=f"live_pending_entry_fill:{order.meta.get('style') or 'limit'}:{status.lower()}",
                        order_status=status,
                        cumulative_filled_qty=exec_qty,
                    )
                    if fill.get("order_status") != "REJECTED":
                        filled.append(fill)

                if status == "FILLED":
                    order.status = "filled"
                    still.append(order)
                    continue
                if status in {"CANCELED", "REJECTED", "EXPIRED"}:
                    # Keep any already-applied partial inventory; just close the resting order.
                    order.status = "canceled" if already <= 1e-12 else "partial_canceled"
                    still.append(order)
                    continue

                # Stale post-only maker: price left the bid — upgrade once to marketable at ask.
                post_only = bool((order.meta or {}).get("post_only"))
                already_upgraded = bool((order.meta or {}).get("upgraded_to_marketable"))
                try:
                    stale_maker_sec = float(os.getenv("ENTRY_STALE_MAKER_SEC") or 60.0)
                except ValueError:
                    stale_maker_sec = 60.0
                prefer_mkt = (os.getenv("LIVE_PREFER_MARKETABLE") or "1").strip().lower() in {
                    "1",
                    "true",
                    "yes",
                    "on",
                }
                if (
                    prefer_mkt
                    and post_only
                    and not already_upgraded
                    and status == "NEW"
                    and age >= stale_maker_sec
                    and already <= 1e-12
                    and self._can_open_symbol(order.symbol)
                ):
                    ask_px = 0.0
                    try:
                        tick = self._api().best_bid_ask(self._binance_symbol(order.symbol), force=True)
                        bt = tick.get("book_ticker") if isinstance(tick, dict) and isinstance(tick.get("book_ticker"), dict) else tick
                        ask_px = float(
                            (bt or {}).get("askPrice")
                            or (bt or {}).get("best_ask")
                            or (bt or {}).get("ask")
                            or 0
                        )
                    except Exception:  # noqa: BLE001
                        ask_px = 0.0
                    if ask_px <= 0 and price > 0:
                        ask_px = float(price)
                    # Only upgrade when maker cannot fill (ask has left the resting bid/limit).
                    if ask_px > 0 and ask_px > float(limit_px) * 1.0005:
                        self._api().cancel_order(
                            self._binance_symbol(order.symbol),
                            order_id=int(ex_id) if ex_id else None,
                            orig_client_order_id=str((order.meta or {}).get("client_order_id") or "") or None,
                            force=True,
                        )
                        order.status = "canceled"
                        order.meta["upgraded_to_marketable"] = True
                        still.append(order)
                        remain_qty = max(0.0, float(order.qty) - already)
                        if remain_qty > 0:
                            upgraded = self.submit_pending_entry(
                                symbol=order.symbol,
                                qty=remain_qty,
                                limit_price=float(ask_px),
                                style="marketable_limit",
                                post_only=False,
                                entry_timeout_sec=min(timeout_sec, 60.0),
                                meta={
                                    "upgraded_from_order_id": order.order_id,
                                    "upgraded_from_maker": True,
                                    "intent_id": (order.meta or {}).get("intent_id"),
                                    "approval_id": (order.meta or {}).get("approval_id"),
                                },
                            )
                            if upgraded.get("fill"):
                                filled.append(upgraded["fill"])
                        continue

                if age >= timeout_sec:
                    self._api().cancel_order(
                        self._binance_symbol(order.symbol),
                        order_id=int(ex_id) if ex_id else None,
                        orig_client_order_id=str((order.meta or {}).get("client_order_id") or "") or None,
                        force=True,
                    )
                    # After cancel, harvest any residual fill that landed.
                    q2 = self._api().query_order(
                        self._binance_symbol(order.symbol),
                        order_id=int(ex_id) if ex_id else None,
                        orig_client_order_id=str((order.meta or {}).get("client_order_id") or "") or None,
                        force=True,
                    )
                    raw2 = (q2.get("order") if isinstance(q2, dict) else None) or {}
                    exec2 = float(raw2.get("executedQty") or exec_qty or 0.0)
                    already2 = float(order.meta.get("filled_qty") or already)
                    if exec2 > already2 + 1e-12:
                        avg2 = float(raw2.get("price") or avg_px or limit_px or 0)
                        try:
                            cum2 = float(raw2.get("cummulativeQuoteQty") or 0)
                            if cum2 > 0 and exec2 > 0:
                                avg2 = cum2 / exec2
                        except (TypeError, ValueError):
                            pass
                        delta2 = exec2 - already2
                        fill2 = self._apply_entry_fill(
                            order=order,
                            qty=delta2,
                            fill_px=float(avg2 or limit_px or 0),
                            fee=self._fee(delta2 * float(avg2 or limit_px or 0)),
                            now=now,
                            reason=f"live_pending_entry_fill_on_timeout:{order.meta.get('style') or 'limit'}",
                            order_status=str(raw2.get("status") or "CANCELED").upper(),
                            cumulative_filled_qty=exec2,
                        )
                        if fill2.get("order_status") != "REJECTED":
                            filled.append(fill2)
                    to = handle_unfilled_timeout(order=order, now=now, timeout_sec=timeout_sec, re_evaluate=True)
                    timeouts.append(to.as_dict())
                    # Reconcile already done here — do not leave §20 timeout latch stuck forever.
                    try:
                        from spot_ta_bot.modules.security_failure.failure import clear_order_timeout

                        clear_order_timeout(str(order.order_id))
                    except Exception:  # noqa: BLE001
                        pass
                    still.append(order)
                    continue
                # Still working (NEW / PARTIALLY_FILLED).
                if status == "PARTIALLY_FILLED":
                    order.status = "partial"
                still.append(order)
                continue

            # Resting buy fills when market trades down to/through limit (never chase up)
            if (
                not live_order
                and limit_px > 0
                and price > 0
                and price <= limit_px
                and self._can_open_symbol(order.symbol)
            ):
                size = min(order.qty * limit_px, self.portfolio.quote_usdt)
                if size >= 5:
                    fee = self._fee(size)
                    qty = (size - fee) / limit_px
                    fill = self._apply_entry_fill(
                        order=order,
                        qty=qty,
                        fill_px=limit_px,
                        fee=fee,
                        now=now,
                        reason=f"pending_entry_fill:{order.meta.get('style') or 'limit'}",
                    )
                    filled.append(fill)
                    still.append(order)
                    continue

            if age >= timeout_sec:
                to = handle_unfilled_timeout(order=order, now=now, timeout_sec=timeout_sec, re_evaluate=True)
                timeouts.append(to.as_dict())
                still.append(order)
                continue

            still.append(order)

        # Preserve orders appended mid-loop (e.g. stale-maker → marketable upgrade).
        seen_ids = {o.order_id for o in still}
        for po in list(self.portfolio.pending_orders):
            if po.order_id not in seen_ids:
                still.append(po)
                seen_ids.add(po.order_id)
        self.portfolio.pending_orders = still
        return {
            "ok": True,
            "filled": filled,
            "timeouts": timeouts,
            "open_entries": sum(
                1 for o in still if o.order_type == "entry" and o.status in {"open", "partial"}
            ),
            "blindly_resubmitted": False,
            "mode": self.trading_mode,
        }

    def cancel_pending_orders(
        self,
        *,
        kinds: tuple[str, ...] | None = None,
        symbol: str | None = None,
    ) -> dict[str, Any]:
        """Cancel open pending orders. kinds filters by order_type (e.g. entry)."""
        canceled: list[str] = []
        remaining: list[PendingOrder] = []
        want = self._norm_sym(symbol) if symbol else ""
        for order in self.portfolio.pending_orders:
            if order.status != "open":
                remaining.append(order)
                continue
            if kinds is not None and order.order_type not in kinds:
                remaining.append(order)
                continue
            if want and self._norm_sym(order.symbol) != want:
                remaining.append(order)
                continue
            if bool((order.meta or {}).get("live")) and self._live_enabled():
                ex_id = (order.meta or {}).get("exchange_order_id")
                try:
                    self._api().cancel_order(
                        self._binance_symbol(order.symbol),
                        order_id=int(ex_id) if ex_id else None,
                        orig_client_order_id=str((order.meta or {}).get("client_order_id") or "") or None,
                        force=True,
                    )
                except Exception:  # noqa: BLE001
                    pass
            order.status = "canceled"
            canceled.append(order.order_id)
            remaining.append(order)
        self.portfolio.pending_orders = remaining
        return {
            "ok": True,
            "canceled_count": len(canceled),
            "canceled_ids": canceled,
            "open_remaining": sum(1 for o in remaining if o.status == "open"),
            "mode": self.trading_mode,
        }

    def close_simulated_position(self, *, price: float | None = None, reason: str = "admin_close") -> dict[str, Any]:
        """Close open position only in simulation/paper/backtest modes."""
        if self.trading_mode == "live":
            return {
                "ok": False,
                "executed": False,
                "reason": "live_close_requires_explicit_live_path",
                "mode": self.trading_mode,
            }
        if self.portfolio.position is None:
            return {"ok": True, "executed": False, "reason": "no_open_position", "mode": self.trading_mode}
        px = float(price or self.portfolio.mark_px or self.portfolio.position.entry_px)
        result = self._close(px, reason=reason)
        return {"ok": True, "mode": self.trading_mode, **result}

    def ensure_stop_protection(self) -> dict[str, Any]:
        """Position-safety: ensure open position has a stop (no forced liquidation)."""
        pos = self.portfolio.position
        if not pos:
            return {"ok": True, "adjusted": False, "reason": "no_open_position"}
        if pos.stop_px and pos.stop_px > 0:
            return {"ok": True, "adjusted": False, "stop_px": pos.stop_px, "reason": "stop_already_set"}
        # default 1% protective stop below entry if missing
        pos.stop_px = pos.entry_px * 0.99
        return {"ok": True, "adjusted": True, "stop_px": pos.stop_px, "reason": "protective_stop_applied"}

    def place_protective_exits(
        self,
        *,
        stop_px: float,
        take_px: float,
        qty: float,
        symbol: str,
        oco: bool = True,
    ) -> dict[str, Any]:
        """Place protective stop + take-profit (OCO). Live posts to Binance Spot."""
        pos = self.portfolio.position_for(symbol) or self.portfolio.position
        if pos is None:
            return {"ok": False, "reason": "no_open_position", "orders": []}
        if stop_px <= 0 or take_px <= 0 or stop_px >= pos.entry_px or take_px <= pos.entry_px:
            return {"ok": False, "reason": "invalid_protective_levels", "orders": []}
        if qty <= 0:
            return {"ok": False, "reason": "invalid_qty", "orders": []}

        # Live: never place a stop that is already through the market (instant exit).
        if self._live_enabled():
            try:
                tick = self._api().best_bid_ask(self._binance_symbol(symbol), force=True)
                bt = tick.get("book_ticker") if isinstance(tick, dict) and isinstance(tick.get("book_ticker"), dict) else tick
                bid = float((bt or {}).get("bidPrice") or (bt or {}).get("best_bid") or (bt or {}).get("bid") or 0)
                ask = float((bt or {}).get("askPrice") or (bt or {}).get("best_ask") or (bt or {}).get("ask") or 0)
            except Exception:  # noqa: BLE001
                bid, ask = 0.0, 0.0
            entry = float(pos.entry_px or 0.0)
            # Keep stop under both entry and current bid with a small buffer.
            if bid > 0:
                max_stop = min(entry * 0.99, bid * 0.992) if entry > 0 else bid * 0.992
                if stop_px >= max_stop:
                    stop_px = max_stop
            if ask > 0 and take_px <= ask:
                take_px = max(take_px, ask * 1.005, entry * 1.015 if entry > 0 else ask * 1.005)
            if stop_px <= 0 or take_px <= stop_px or (entry > 0 and stop_px >= entry):
                return {"ok": False, "reason": "protective_levels_unsafe_vs_market", "orders": [], "bid": bid, "ask": ask}
            # Persist repaired levels on the position.
            pos.stop_px = float(stop_px)
            pos.take_px = float(take_px)

        # Idempotent: already have protective legs for this symbol.
        existing = [
            o
            for o in self.portfolio.pending_orders
            if o.status == "open"
            and self._norm_sym(o.symbol) == self._norm_sym(symbol)
            and o.order_type in {"stop_loss", "take_profit"}
        ]
        if existing:
            return {
                "ok": True,
                "reason": "protective_already_open",
                "orders": [
                    {
                        "order_id": o.order_id,
                        "order_type": o.order_type,
                        "side": o.side,
                        "qty": o.qty,
                        "price": o.price,
                        "status": o.status,
                    }
                    for o in existing
                ],
                "mode": self.trading_mode,
                "live": self._live_enabled(),
            }

        qty_r, stop_r = self._round_order(symbol=symbol, qty=qty, price=stop_px)
        _, take_r = self._round_order(symbol=symbol, qty=qty, price=take_px)
        if qty_r <= 0:
            qty_r = float(qty)
            stop_r = float(stop_px)
            take_r = float(take_px)

        now = time.time()
        oco_id = f"oco_{int(now * 1000)}" if oco else None
        stop_id = f"sl_{int(now * 1000)}"
        take_id = f"tp_{int(now * 1000)}"
        exchange_oco: dict[str, Any] | None = None

        if self._live_enabled() and oco:
            # Binance OCO: above = take-profit LIMIT, below = stop-loss LIMIT
            qty_s = f"{qty_r:.8f}".rstrip("0").rstrip(".")
            params = {
                "symbol": self._binance_symbol(symbol),
                "side": "SELL",
                "quantity": qty_s,
                "price": f"{take_r:.8f}".rstrip("0").rstrip("."),
                "stopPrice": f"{stop_r:.8f}".rstrip("0").rstrip("."),
                "stopLimitPrice": f"{stop_r:.8f}".rstrip("0").rstrip("."),
                "stopLimitTimeInForce": "GTC",
            }
            exchange_oco = self._api().place_protective_oco(params, force=True)
            if not exchange_oco.get("ok"):
                # Fallback: stop-loss limit only (still protects capital).
                stop_only = self._api().new_order(
                    {
                        "symbol": self._binance_symbol(symbol),
                        "side": "SELL",
                        "type": "STOP_LOSS_LIMIT",
                        "timeInForce": "GTC",
                        "quantity": qty_s,
                        "price": f"{stop_r:.8f}".rstrip("0").rstrip("."),
                        "stopPrice": f"{stop_r:.8f}".rstrip("0").rstrip("."),
                    },
                    force=True,
                )
                if not stop_only.get("ok"):
                    # If exchange already has a sell stop (from prior attempt), accept.
                    oo = self._api().open_orders(self._binance_symbol(symbol), force=True)
                    legs = oo.get("orders") or oo.get("open_orders") or []
                    has_stop = any(
                        str(x.get("side") or "").upper() == "SELL"
                        and str(x.get("type") or "").upper() in {"STOP_LOSS_LIMIT", "STOP_LOSS", "TAKE_PROFIT_LIMIT", "LIMIT_MAKER", "LIMIT"}
                        for x in legs
                    )
                    if has_stop:
                        exchange_oco = {"ok": True, "order": {"note": "exchange_protective_present"}, "reused": True}
                    else:
                        return {
                            "ok": False,
                            "reason": "live_oco_rejected",
                            "exchange": {"oco": exchange_oco, "stop_only": stop_only},
                            "mode": "live",
                            "orders": [],
                        }
                else:
                    exchange_oco = {"ok": True, "order": stop_only.get("order"), "fallback": "stop_loss_limit"}
                    oco = False
            raw = (exchange_oco or {}).get("order") or {}
            oco_id = str(raw.get("orderListId") or oco_id)

        stop_ord = PendingOrder(
            order_id=stop_id,
            symbol=symbol,
            side="sell",
            order_type="stop_loss",
            qty=float(qty_r),
            price=float(stop_r),
            status="open",
            created_at=now,
            meta={
                "protective": True,
                "trigger": "stop_loss",
                "oco": bool(oco),
                "oco_group_id": oco_id,
                "spot_only": True,
                "never_short": True,
                "live": self._live_enabled(),
            },
        )
        take_ord = PendingOrder(
            order_id=take_id,
            symbol=symbol,
            side="sell",
            order_type="take_profit",
            qty=float(qty_r),
            price=float(take_r),
            status="open",
            created_at=now,
            meta={
                "protective": True,
                "trigger": "take_profit",
                "oco": bool(oco),
                "oco_group_id": oco_id,
                "spot_only": True,
                "never_short": True,
                "live": self._live_enabled(),
            },
        )
        self.portfolio.pending_orders.extend([stop_ord, take_ord])
        pos.stop_px = float(stop_r)
        pos.take_px = float(take_r)
        return {
            "ok": True,
            "oco": bool(oco),
            "oco_group_id": oco_id,
            "orders": [
                {
                    "order_id": stop_id,
                    "order_type": "stop_loss",
                    "side": "sell",
                    "qty": float(qty_r),
                    "price": float(stop_r),
                    "status": "open",
                    "oco_group_id": oco_id,
                },
                {
                    "order_id": take_id,
                    "order_type": "take_profit",
                    "side": "sell",
                    "qty": float(qty_r),
                    "price": float(take_r),
                    "status": "open",
                    "oco_group_id": oco_id,
                },
            ],
            "mode": self.trading_mode,
            "spot_only": True,
            "never_open_short": True,
            "live": self._live_enabled(),
            "exchange": exchange_oco,
        }

    def verify_protection_active(self) -> dict[str, Any]:
        """Verify open position has SL/TP levels and resting protective exit orders."""
        pos = self.portfolio.position
        if pos is None:
            return {"ok": True, "active": False, "reason": "no_open_position"}
        levels_ok = bool(pos.stop_px > 0 and pos.take_px > 0 and pos.stop_px < pos.entry_px < pos.take_px)
        open_prot = [
            o
            for o in self.portfolio.pending_orders
            if o.status == "open"
            and o.order_type in {"stop_loss", "take_profit"}
            and self._norm_sym(o.symbol) == self._norm_sym(pos.symbol)
        ]
        has_sl = any(o.order_type == "stop_loss" for o in open_prot)
        has_tp = any(o.order_type == "take_profit" for o in open_prot)
        # Live soft verify: levels alone count when exchange already holds protective sells.
        if levels_ok and self._live_enabled() and (not has_sl or not has_tp):
            try:
                oo = self._api().open_orders(self._binance_symbol(pos.symbol), force=True)
                legs = oo.get("orders") or []
                has_ex = any(
                    str(x.get("side") or "").upper() == "SELL"
                    and str(x.get("type") or "").upper()
                    in {"STOP_LOSS_LIMIT", "STOP_LOSS", "TAKE_PROFIT_LIMIT", "LIMIT_MAKER", "LIMIT"}
                    for x in legs
                )
                if has_ex:
                    return {
                        "ok": True,
                        "active": True,
                        "levels_ok": levels_ok,
                        "has_stop_loss_order": has_sl or has_ex,
                        "has_take_profit_order": has_tp or has_ex,
                        "protective_order_count": len(open_prot),
                        "reason": "exchange_protective_present",
                        "mode": self.trading_mode,
                    }
            except Exception:  # noqa: BLE001
                pass
        active = levels_ok and has_sl and has_tp
        return {
            "ok": True,
            "active": active,
            "levels_ok": levels_ok,
            "stop_px": pos.stop_px,
            "take_px": pos.take_px,
            "protective_open": len(open_prot),
            "has_stop_order": has_sl,
            "has_take_order": has_tp,
            "reason": "protection_active" if active else "protection_incomplete",
            "mode": self.trading_mode,
        }
