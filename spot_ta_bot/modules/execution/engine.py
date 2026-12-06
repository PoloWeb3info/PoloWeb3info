"""Paper/sim spot execution + SL/TP; live hard-disabled (PRD §2 #8 #9 #11 #15)."""

from __future__ import annotations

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
    position: OpenPosition | None = None
    mark_px: float = 0.0
    pending_orders: list[PendingOrder] = field(default_factory=list)

    @property
    def equity_usdt(self) -> float:
        pos_val = 0.0
        if self.position and self.mark_px > 0:
            pos_val = self.position.qty * self.mark_px
        elif self.base_qty and self.mark_px > 0:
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

    def _fee(self, notional: float) -> float:
        return abs(notional) * self.FEE_RATE

    @staticmethod
    def _norm_sym(symbol: str | None) -> str:
        return str(symbol or "").replace("/", "").replace("-", "").replace(" ", "").upper()

    def mark(self, price: float, *, symbol: str | None = None) -> None:
        """Update mark price only when it belongs to the open position's symbol (multi-pair safe)."""
        pos = self.portfolio.position
        if pos is not None and symbol is not None:
            if self._norm_sym(symbol) != self._norm_sym(pos.symbol):
                return
        self.portfolio.mark_px = float(price)

    def manage_exits(self, price: float, *, symbol: str | None = None) -> dict[str, Any] | None:
        """Automatic SL/TP management (PRD §2 #9).

        Multi-pair hard rule: never evaluate exits with another symbol's price.
        That previously false-triggered stops (e.g. RAY SL hit by a ~$0.09 alt print).
        """
        pos = self.portfolio.position
        if not pos or price <= 0:
            return None
        if symbol is not None and self._norm_sym(symbol) != self._norm_sym(pos.symbol):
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
        # Fill at the stop/take level, not a crossed garbage print from another book.
        fill_px = float(pos.stop_px if hit_sl else pos.take_px) or float(price)
        return self._close(fill_px, reason="stop_loss" if hit_sl else "take_profit")

    def _close(self, price: float, reason: str) -> dict[str, Any]:
        pos = self.portfolio.position
        if not pos:
            return {"executed": False, "reason": "no_position"}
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
        # OCO: cancel sibling protective exits when one leg fills
        self.cancel_pending_orders(kinds=("stop_loss", "take_profit"))
        self.portfolio.position = None
        self.portfolio.base_qty = 0.0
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

        if signal.action == "buy" and self.portfolio.position is None and price > 0:
            size = min(risk.position_size_usdt, self.portfolio.quote_usdt)
            if size < 5:
                return {"executed": False, "mode": self.trading_mode, "reason": "insufficient_quote"}
            fee = self._fee(size)
            qty = (size - fee) / price
            self.portfolio.quote_usdt -= size
            stop = price * (1 - risk.stop_loss_pct / 100.0)
            take = price * (1 + risk.take_profit_pct / 100.0)
            self.portfolio.position = OpenPosition(
                symbol=signal.symbol,
                qty=qty,
                entry_px=price,
                stop_px=stop,
                take_px=take,
                opened_at=time.time(),
                size_usdt=size,
            )
            self.portfolio.base_qty = qty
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

        if signal.action == "sell" and self.portfolio.position is not None:
            return self._close(price, reason="signal_sell")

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
        """Park a limit/post-only entry — does not chase; fill only if price trades to limit."""
        if qty <= 0 or limit_price <= 0:
            return {"ok": False, "executed": False, "reason": "invalid_pending_entry"}
        order_id = f"entry_{int(time.time() * 1000)}_{len(self.portfolio.pending_orders)}"
        order = PendingOrder(
            order_id=order_id,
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
                **(meta or {}),
            },
        )
        self.portfolio.pending_orders.append(order)
        return {
            "ok": True,
            "executed": False,
            "pending": True,
            "order_id": order_id,
            "style": style,
            "post_only": bool(post_only),
            "limit_price": float(limit_price),
            "qty": float(qty),
            "mode": self.trading_mode,
            "chase_price": False,
        }

    def process_pending_entries(self, price: float, *, now: float | None = None) -> dict[str, Any]:
        """Fill resting entries if price reaches limit; timeout → cancel/verify/reconcile (no resubmit)."""
        from spot_ta_bot.modules.trade_placement.order_placement import handle_unfilled_timeout

        now = float(now if now is not None else time.time())
        self.mark(price)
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

            # Resting buy fills when market trades down to/through limit (never chase up)
            if limit_px > 0 and price > 0 and price <= limit_px and self.portfolio.position is None:
                size = min(order.qty * limit_px, self.portfolio.quote_usdt)
                if size >= 5:
                    fee = self._fee(size)
                    qty = (size - fee) / limit_px
                    self.portfolio.quote_usdt -= size
                    stop = limit_px * 0.99
                    take = limit_px * 1.015
                    self.portfolio.position = OpenPosition(
                        symbol=order.symbol,
                        qty=qty,
                        entry_px=limit_px,
                        stop_px=stop,
                        take_px=take,
                        opened_at=now,
                        size_usdt=size,
                    )
                    self.portfolio.base_qty = qty
                    self.portfolio.fees_usdt += fee
                    fill = {
                        "side": "buy",
                        "symbol": order.symbol,
                        "qty": qty,
                        "price": limit_px,
                        "fee": fee,
                        "commission": fee,
                        "commission_asset": "USDT",
                        "pnl": 0.0,
                        "reason": f"pending_entry_fill:{order.meta.get('style') or 'limit'}",
                        "ts": now,
                        "mode": self.trading_mode,
                        "order_id": order.order_id,
                        "order_status": "FILLED",
                        "stop_px": stop,
                        "take_px": take,
                    }
                    self.portfolio.fills.append(fill)
                    order.status = "filled"
                    order.meta["filled_qty"] = qty
                    filled.append(fill)
                    still.append(order)
                    continue

            if age >= timeout_sec:
                to = handle_unfilled_timeout(order=order, now=now, timeout_sec=timeout_sec, re_evaluate=True)
                timeouts.append(to.as_dict())
                still.append(order)
                continue

            still.append(order)

        self.portfolio.pending_orders = still
        return {
            "ok": True,
            "filled": filled,
            "timeouts": timeouts,
            "open_entries": sum(1 for o in still if o.order_type == "entry" and o.status == "open"),
            "blindly_resubmitted": False,
            "mode": self.trading_mode,
        }

    def cancel_pending_orders(self, *, kinds: tuple[str, ...] | None = None) -> dict[str, Any]:
        """Cancel open pending orders. kinds filters by order_type (e.g. entry)."""
        canceled: list[str] = []
        remaining: list[PendingOrder] = []
        for order in self.portfolio.pending_orders:
            if order.status != "open":
                remaining.append(order)
                continue
            if kinds is not None and order.order_type not in kinds:
                remaining.append(order)
                continue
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
        """Place sim protective stop + take-profit (OCO-linked when supported). Spot sell only."""
        pos = self.portfolio.position
        if pos is None:
            return {"ok": False, "reason": "no_open_position", "orders": []}
        if stop_px <= 0 or take_px <= 0 or stop_px >= pos.entry_px or take_px <= pos.entry_px:
            return {"ok": False, "reason": "invalid_protective_levels", "orders": []}
        if qty <= 0:
            return {"ok": False, "reason": "invalid_qty", "orders": []}

        # Cancel prior protective exits for this symbol
        kept: list[PendingOrder] = []
        for o in self.portfolio.pending_orders:
            if o.order_type in {"stop_loss", "take_profit"} and o.symbol == symbol and o.status == "open":
                o.status = "canceled"
            kept.append(o)
        self.portfolio.pending_orders = kept

        now = time.time()
        oco_id = f"oco_{int(now * 1000)}" if oco else None
        stop_id = f"sl_{int(now * 1000)}"
        take_id = f"tp_{int(now * 1000)}"
        stop_ord = PendingOrder(
            order_id=stop_id,
            symbol=symbol,
            side="sell",
            order_type="stop_loss",
            qty=float(qty),
            price=float(stop_px),
            status="open",
            created_at=now,
            meta={
                "protective": True,
                "trigger": "stop_loss",
                "oco": bool(oco),
                "oco_group_id": oco_id,
                "spot_only": True,
                "never_short": True,
            },
        )
        take_ord = PendingOrder(
            order_id=take_id,
            symbol=symbol,
            side="sell",
            order_type="take_profit",
            qty=float(qty),
            price=float(take_px),
            status="open",
            created_at=now,
            meta={
                "protective": True,
                "trigger": "take_profit",
                "oco": bool(oco),
                "oco_group_id": oco_id,
                "spot_only": True,
                "never_short": True,
            },
        )
        self.portfolio.pending_orders.extend([stop_ord, take_ord])
        pos.stop_px = float(stop_px)
        pos.take_px = float(take_px)
        return {
            "ok": True,
            "oco": bool(oco),
            "oco_group_id": oco_id,
            "orders": [
                {
                    "order_id": stop_id,
                    "order_type": "stop_loss",
                    "side": "sell",
                    "qty": float(qty),
                    "price": float(stop_px),
                    "status": "open",
                    "oco_group_id": oco_id,
                },
                {
                    "order_id": take_id,
                    "order_type": "take_profit",
                    "side": "sell",
                    "qty": float(qty),
                    "price": float(take_px),
                    "status": "open",
                    "oco_group_id": oco_id,
                },
            ],
            "mode": self.trading_mode,
            "spot_only": True,
            "never_open_short": True,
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
            and o.symbol == pos.symbol
        ]
        has_sl = any(o.order_type == "stop_loss" for o in open_prot)
        has_tp = any(o.order_type == "take_profit" for o in open_prot)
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
