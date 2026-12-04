"""Spot grid bot orchestration loop."""

from __future__ import annotations

import logging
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
from .risk import RiskManager
from .status import write_status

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

    def _make_exchange(self) -> Exchange:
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
        bal = self.exchange.fetch_balance()
        return bal["quote"] + bal["base"] * price

    def bootstrap(self) -> None:
        price = self.exchange.fetch_ticker_price(self.config.symbol)
        equity = self.equity_usdt(price)
        self.risk.bootstrap_equity(equity)

        open_orders = self.exchange.fetch_open_orders(self.config.symbol)
        if open_orders:
            logger.info("found %d existing open orders; leaving them", len(open_orders))
            return

        specs = initial_orders(price, self.levels, self.config.grid.order_size)
        logger.info(
            "bootstrapping %d grid orders around mid=%.2f", len(specs), price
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
            self.exchange.create_limit_order(
                self.config.symbol,
                spec["side"],
                spec["amount"],
                spec["price"],
                level_index=spec["level_index"],
            )
            bal = self.exchange.fetch_balance()

    def _handle_fill(self, order: Order) -> None:
        self._fills += 1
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
        open_orders = self.exchange.fetch_open_orders(self.config.symbol)
        payload: dict[str, Any] = {
            "mode": "paper" if self.config.paper else "live",
            "symbol": self.config.symbol,
            "running": self._running,
            "price": price,
            "cycle": self._cycle,
            "fills": self._fills,
            "base": bal["base"],
            "quote": bal["quote"],
            "equity_usdt": bal["quote"] + bal["base"] * price,
            "open_orders": len(open_orders),
            "grid_levels": len(self.levels),
            "lower": self.config.grid.lower_price,
            "upper": self.config.grid.upper_price,
            "order_size": self.config.grid.order_size,
            "risk_halted": self.risk.state.halted,
            "halt_reason": self.risk.state.halt_reason,
            "realized_pnl_usdt": self.risk.state.realized_pnl_usdt,
            "kill_switch": self.config.risk.kill_switch,
        }
        if extra:
            payload.update(extra)
        write_status(self.config.status_path, payload)

    def run_once(self) -> None:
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

        logger.info(
            "starting grid bot symbol=%s paper=%s levels=%d range=[%.2f, %.2f]",
            self.config.symbol,
            self.config.paper,
            self.config.grid.levels,
            self.config.grid.lower_price,
            self.config.grid.upper_price,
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
