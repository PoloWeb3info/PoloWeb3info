"""Exchange adapters: paper simulator and Binance spot via CCXT."""

from __future__ import annotations

import itertools
import logging
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class Order:
    id: str
    symbol: str
    side: str  # buy | sell
    price: float
    amount: float
    status: str = "open"  # open | closed | canceled
    filled: float = 0.0
    level_index: int | None = None
    created_at: float = field(default_factory=time.time)


class Exchange(ABC):
    @abstractmethod
    def fetch_ticker_price(self, symbol: str) -> float: ...

    @abstractmethod
    def fetch_balance(self) -> dict[str, float]: ...

    @abstractmethod
    def create_limit_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        price: float,
        level_index: int | None = None,
    ) -> Order: ...

    def create_taker_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        price: float,
    ) -> Order:
        """Immediate/marketable fill helper. Default: limit then force-match in paper."""
        return self.create_limit_order(symbol, side, amount, price)

    @abstractmethod
    def cancel_order(self, order_id: str, symbol: str) -> None: ...

    @abstractmethod
    def fetch_open_orders(self, symbol: str) -> list[Order]: ...

    @abstractmethod
    def poll_fills(self, symbol: str) -> list[Order]:
        """Return newly filled orders since last poll."""
        ...


class PaperExchange(Exchange):
    """In-memory spot simulator. No API keys required."""

    def __init__(
        self,
        start_price: float = 100_000.0,
        base_balance: float = 0.0,
        quote_balance: float = 1_000.0,
        fee_rate: float = 0.001,
        volatility: float = 0.0005,
    ) -> None:
        self.price = start_price
        self.base = base_balance
        self.quote = quote_balance
        self.fee_rate = fee_rate
        self.volatility = volatility
        self._orders: dict[str, Order] = {}
        self._fill_queue: list[Order] = []
        self._id_seq = itertools.count(1)
        self._tick = 0

    def _next_id(self) -> str:
        return f"paper-{next(self._id_seq)}-{uuid.uuid4().hex[:6]}"

    def advance_price(self, steps: int = 1) -> float:
        """Simple random-walk for paper mode price discovery."""
        import random

        for _ in range(steps):
            shock = random.uniform(-self.volatility, self.volatility)
            # Floor must allow sub-$1 alts (e.g. ALPHA ~0.01), not clamp to 1.0
            self.price = max(1e-12, self.price * (1.0 + shock))
            self._tick += 1
            self._match_orders()
        return self.price

    def set_price(self, price: float) -> None:
        self.price = max(1e-12, price)
        self._match_orders()

    def _match_orders(self) -> None:
        for order in list(self._orders.values()):
            if order.status != "open":
                continue
            filled = False
            if order.side == "buy" and self.price <= order.price:
                cost = order.amount * order.price
                fee = cost * self.fee_rate
                if self.quote >= cost + fee:
                    self.quote -= cost + fee
                    self.base += order.amount
                    filled = True
                else:
                    logger.warning("paper buy skipped: insufficient quote")
                    continue
            elif order.side == "sell" and self.price >= order.price:
                if self.base >= order.amount:
                    proceeds = order.amount * order.price
                    fee = proceeds * self.fee_rate
                    self.base -= order.amount
                    self.quote += proceeds - fee
                    filled = True
                else:
                    logger.warning("paper sell skipped: insufficient base")
                    continue
            if filled:
                order.status = "closed"
                order.filled = order.amount
                self._fill_queue.append(order)
                logger.info(
                    "paper fill %s %s @ %s x %s",
                    order.side,
                    order.symbol,
                    order.price,
                    order.amount,
                )

    def fetch_ticker_price(self, symbol: str) -> float:
        self.advance_price(1)
        return self.price

    def fetch_balance(self) -> dict[str, float]:
        return {"base": self.base, "quote": self.quote}

    def create_limit_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        price: float,
        level_index: int | None = None,
        *,
        post_only: bool = False,
    ) -> Order:
        del post_only  # paper always rests; ignore post-only flag
        order = Order(
            id=self._next_id(),
            symbol=symbol,
            side=side,
            price=price,
            amount=amount,
            level_index=level_index,
        )
        self._orders[order.id] = order
        self._match_orders()
        return order

    def create_taker_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        price: float,
    ) -> Order:
        """Paper: fill immediately at given price (simulates taking top of book)."""
        px = max(1e-12, float(price))
        fee = amount * px * self.fee_rate
        if side == "buy":
            cost = amount * px + fee
            if self.quote < cost:
                raise RuntimeError("paper taker buy: insufficient quote")
            self.quote -= cost
            self.base += amount
        elif side == "sell":
            if self.base < amount:
                raise RuntimeError("paper taker sell: insufficient base")
            self.base -= amount
            self.quote += amount * px - fee
        else:
            raise ValueError(f"invalid side: {side}")
        self.price = px
        order = Order(
            id=self._next_id(),
            symbol=symbol,
            side=side,
            price=px,
            amount=amount,
            status="closed",
            filled=amount,
        )
        self._fill_queue.append(order)
        logger.info("paper taker %s %s @ %s x %s", side, symbol, px, amount)
        return order

    def cancel_order(self, order_id: str, symbol: str) -> None:
        order = self._orders.get(order_id)
        if order and order.status == "open":
            order.status = "canceled"

    def fetch_open_orders(self, symbol: str) -> list[Order]:
        return [
            o
            for o in self._orders.values()
            if o.symbol == symbol and o.status == "open"
        ]

    def poll_fills(self, symbol: str) -> list[Order]:
        filled = [o for o in self._fill_queue if o.symbol == symbol]
        self._fill_queue = [o for o in self._fill_queue if o.symbol != symbol]
        return filled

    def cancel_all(self, symbol: str) -> int:
        count = 0
        for order in self.fetch_open_orders(symbol):
            self.cancel_order(order.id, symbol)
            count += 1
        return count


class BinanceExchange(Exchange):
    """Live Binance spot via CCXT. Withdrawals are never called."""

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        base_asset: str = "BTC",
        quote_asset: str = "USDT",
    ) -> None:
        import ccxt

        self.base_asset = base_asset
        self.quote_asset = quote_asset
        self._exchange = ccxt.binance(
            {
                "apiKey": api_key,
                "secret": api_secret,
                "enableRateLimit": True,
                "options": {"defaultType": "spot"},
            }
        )
        self._seen_fills: set[str] = set()
        self._level_map: dict[str, int | None] = {}

    @classmethod
    def from_symbol(cls, api_key: str, api_secret: str, symbol: str) -> BinanceExchange:
        base, quote = symbol.split("/")
        return cls(api_key, api_secret, base_asset=base, quote_asset=quote)

    def fetch_ticker_price(self, symbol: str) -> float:
        ticker = self._exchange.fetch_ticker(symbol)
        return float(ticker["last"])

    def fetch_tick_size(self, symbol: str) -> float:
        """PRICE_FILTER tickSize (0.0 if unknown)."""
        try:
            self._exchange.load_markets(False)
            market = self._exchange.market(symbol)
            for f in (market.get("info") or {}).get("filters") or []:
                if f.get("filterType") == "PRICE_FILTER":
                    return float(f.get("tickSize") or 0.0)
        except Exception:
            logger.debug("tick size lookup failed", exc_info=True)
        return 0.0

    def is_market_trading(self, symbol: str) -> bool:
        """True only when Binance spot status is TRADING (not BREAK)."""
        try:
            self._exchange.load_markets(False)
            market = self._exchange.market(symbol)
            if market.get("active") is False:
                return False
            status = str((market.get("info") or {}).get("status") or "").upper()
            return status in {"", "TRADING"} and bool(market.get("spot", True))
        except Exception:
            logger.debug("market status lookup failed", exc_info=True)
            return False

    def fetch_min_notional(self, symbol: str) -> float:
        """MIN_NOTIONAL / NOTIONAL filter floor (USDT), default 5."""
        try:
            self._exchange.load_markets(False)
            market = self._exchange.market(symbol)
            limits = (market.get("limits") or {}).get("cost") or {}
            mn = float(limits.get("min") or 0.0)
            if mn > 0:
                return mn
            for f in (market.get("info") or {}).get("filters") or []:
                if f.get("filterType") in {"NOTIONAL", "MIN_NOTIONAL"}:
                    return float(f.get("minNotional") or f.get("notional") or 5.0)
        except Exception:
            logger.debug("min notional lookup failed", exc_info=True)
        return 5.0

    def fetch_balance(self) -> dict[str, float]:
        bal = self._exchange.fetch_balance()
        free = bal.get("free") or {}
        total = bal.get("total") or {}
        # Inventory uses total (free+locked); free kept for spending checks
        return {
            "base": float(total.get(self.base_asset, free.get(self.base_asset, 0.0)) or 0.0),
            "quote": float(total.get(self.quote_asset, free.get(self.quote_asset, 0.0)) or 0.0),
            "base_free": float(free.get(self.base_asset, 0.0) or 0.0),
            "quote_free": float(free.get(self.quote_asset, 0.0) or 0.0),
        }

    def fetch_balance_for_symbol(self, symbol: str) -> dict[str, float]:
        """Balance for an arbitrary BASE/QUOTE spot symbol (multi-pair grids)."""
        base, quote = symbol.split("/")
        bal = self._exchange.fetch_balance()
        free = bal.get("free") or {}
        total = bal.get("total") or {}
        return {
            "base": float(total.get(base, free.get(base, 0.0)) or 0.0),
            "quote": float(total.get(quote, free.get(quote, 0.0)) or 0.0),
            "base_free": float(free.get(base, 0.0) or 0.0),
            "quote_free": float(free.get(quote, 0.0) or 0.0),
        }

    def list_spot_base_holdings(
        self, *, quote: str = "USDT", min_notional: float = 5.0
    ) -> list[tuple[str, float, float]]:
        """Return [(BASE/QUOTE, base_qty, mid)] for non-dust spot bags."""
        bal = self._exchange.fetch_balance()
        total = bal.get("total") or {}
        out: list[tuple[str, float, float]] = []
        skip = {
            quote.upper(),
            "BNB",
            "USD",
            "EUR",
            "BFUSD",
            "FDUSD",
            "USDC",
            "TUSD",
            "DAI",
        }
        for asset, qty in total.items():
            try:
                q = float(qty or 0)
            except (TypeError, ValueError):
                continue
            a = str(asset).upper()
            if q <= 0 or a in skip or a.startswith("LD"):  # earn/flexible
                continue
            sym = f"{a}/{quote.upper()}"
            try:
                if not self.is_market_trading(sym):
                    continue
                mid = float(self.fetch_ticker_price(sym))
            except Exception:
                continue
            if mid * q >= min_notional:
                out.append((sym, q, mid))
        out.sort(key=lambda x: x[1] * x[2], reverse=True)
        return out

    def create_limit_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        price: float,
        level_index: int | None = None,
        *,
        post_only: bool = False,
    ) -> Order:
        # Respect LOT_SIZE / PRICE_FILTER (truncate; never round up into insufficient bal)
        try:
            amount = float(self._exchange.amount_to_precision(symbol, amount))
            price = float(self._exchange.price_to_precision(symbol, price))
        except Exception as exc:
            raise RuntimeError(f"precision reject {symbol} amount={amount}: {exc}") from exc
        if amount <= 0:
            raise RuntimeError(f"amount rounds to zero for {symbol}")
        params: dict[str, Any] = {}
        if post_only:
            # CCXT maps postOnly → Binance spot LIMIT_MAKER (reject if would take)
            params["postOnly"] = True
        raw: dict[str, Any] = self._exchange.create_order(
            symbol, "limit", side, amount, price, params
        )
        order = Order(
            id=str(raw["id"]),
            symbol=symbol,
            side=side,
            price=float(raw.get("price") or price),
            amount=float(raw.get("amount") or amount),
            status=str(raw.get("status") or "open"),
            filled=float(raw.get("filled") or 0.0),
            level_index=level_index,
        )
        self._level_map[order.id] = level_index
        return order

    def create_taker_order(
        self,
        symbol: str,
        side: str,
        amount: float,
        price: float,
    ) -> Order:
        """Live: IOC limit at top-of-book (single side — never paired self-trade)."""
        raw: dict[str, Any] = self._exchange.create_order(
            symbol,
            "limit",
            side,
            amount,
            price,
            {"timeInForce": "IOC"},
        )
        order = Order(
            id=str(raw["id"]),
            symbol=symbol,
            side=side,
            price=float(raw.get("average") or raw.get("price") or price),
            amount=float(raw.get("filled") or raw.get("amount") or amount),
            status=str(raw.get("status") or "closed"),
            filled=float(raw.get("filled") or 0.0),
        )
        self._level_map[order.id] = None
        if order.filled > 0:
            self._seen_fills.add(order.id)
        return order

    def cancel_order(self, order_id: str, symbol: str) -> None:
        self._exchange.cancel_order(order_id, symbol)

    def fetch_open_orders(self, symbol: str) -> list[Order]:
        raw_orders = self._exchange.fetch_open_orders(symbol)
        result: list[Order] = []
        for raw in raw_orders:
            oid = str(raw["id"])
            result.append(
                Order(
                    id=oid,
                    symbol=symbol,
                    side=str(raw["side"]),
                    price=float(raw.get("price") or 0.0),
                    amount=float(raw.get("amount") or 0.0),
                    status=str(raw.get("status") or "open"),
                    filled=float(raw.get("filled") or 0.0),
                    level_index=self._level_map.get(oid),
                )
            )
        return result

    def poll_fills(self, symbol: str) -> list[Order]:
        # Only report fills for orders this process placed (_level_map).
        # Otherwise every restart re-imports historical closed orders as "new" fills.
        closed = self._exchange.fetch_closed_orders(symbol, limit=50)
        newly: list[Order] = []
        for raw in closed:
            oid = str(raw["id"])
            if oid in self._seen_fills:
                continue
            if oid not in self._level_map:
                self._seen_fills.add(oid)
                continue
            if str(raw.get("status")) not in {"closed", "filled"}:
                continue
            if float(raw.get("filled") or 0.0) <= 0:
                continue
            self._seen_fills.add(oid)
            newly.append(
                Order(
                    id=oid,
                    symbol=symbol,
                    side=str(raw["side"]),
                    price=float(raw.get("average") or raw.get("price") or 0.0),
                    amount=float(raw.get("filled") or raw.get("amount") or 0.0),
                    status="closed",
                    filled=float(raw.get("filled") or 0.0),
                    level_index=self._level_map.get(oid),
                )
            )
        return newly

    def cancel_all(self, symbol: str) -> int:
        orders = self.fetch_open_orders(symbol)
        for order in orders:
            self.cancel_order(order.id, symbol)
        return len(orders)
