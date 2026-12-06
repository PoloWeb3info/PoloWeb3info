"""Unified Binance Spot REST client (PRD §17).

Market data: public REST via BinancePublicClient.
Account: signed REST when credentials present (read/reconcile).
Execution: live-gated — never places real orders unless legal unlock allows.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from spot_ta_bot.market_data.binance_public import BinancePublicClient
from spot_ta_bot.modules.api_integration.catalog import (
    ACCOUNT_REST,
    EXECUTION_REST,
    MARKET_DATA_REST,
    OFFICIAL_DOCS,
    TRANSPORT_POLICY,
)
from spot_ta_bot.modules.api_integration.rate_limit import RateLimiter
from spot_ta_bot.security import security_state

SIGNED_BASE = "https://api.binance.com"


def _endpoint_meta(endpoint_id: str) -> dict[str, Any] | None:
    for group in (MARKET_DATA_REST, ACCOUNT_REST, EXECUTION_REST):
        for row in group:
            if row["id"] == endpoint_id:
                return dict(row)
    return None


class SpotApiClient:
    """Official Binance Spot REST only — rate-limit aware, live-gated execution."""

    def __init__(
        self,
        public: BinancePublicClient | None = None,
        limiter: RateLimiter | None = None,
    ) -> None:
        self.public = public or BinancePublicClient()
        self.limiter = limiter or RateLimiter()
        self.last_error: str = ""
        self._call_log: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ helpers
    def _gate(self, endpoint_id: str, *, force: bool = False) -> dict[str, Any]:
        meta = _endpoint_meta(endpoint_id)
        if not meta:
            return {"ok": False, "allowed": False, "reason": "unknown_endpoint", "endpoint_id": endpoint_id}
        return self.limiter.allow(
            endpoint_id=endpoint_id,
            usage=str(meta.get("usage") or "initialization_and_reconciliation"),
            weight=int(meta.get("weight") or 1),
            force=force,
        )

    def _note_public_weight(self, catalog_weight: int) -> None:
        header = getattr(self.public, "last_used_weight_1m", None)
        self.limiter.note_weight(catalog_weight, from_header=header)

    def _log(self, endpoint_id: str, result: dict[str, Any]) -> None:
        self._call_log.append(
            {
                "ts": time.time(),
                "endpoint_id": endpoint_id,
                "ok": bool(result.get("ok")),
                "reason": result.get("reason") or result.get("error"),
            }
        )
        self._call_log = self._call_log[-40:]

    def _credentials(self) -> tuple[str, str] | None:
        from spot_ta_bot.modules.exchange_credentials import _get_plain_credentials

        return _get_plain_credentials()

    def _signed_request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        api_key_only: bool = False,
    ) -> dict[str, Any]:
        creds = self._credentials()
        if not creds:
            raise RuntimeError("credentials_missing")
        api_key, api_secret = creds
        q = dict(params or {})
        q.setdefault("recvWindow", 5000)
        q["timestamp"] = int(time.time() * 1000)
        query = urllib.parse.urlencode(q)
        headers = {"X-MBX-APIKEY": api_key, "User-Agent": "spot-ta-bot/api-integration"}
        if api_key_only:
            url = f"{SIGNED_BASE}{path}" + (f"?{query}" if query else "")
            data: bytes | None = None
            if method.upper() in {"POST", "PUT", "DELETE"} and query:
                # listenKey create uses API-key header; body/query per docs
                url = f"{SIGNED_BASE}{path}"
                data = query.encode("utf-8")
                headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            sig = hmac.new(api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
            signed = f"{query}&signature={sig}"
            if method.upper() == "GET":
                url = f"{SIGNED_BASE}{path}?{signed}"
                data = None
            else:
                url = f"{SIGNED_BASE}{path}"
                data = signed.encode("utf-8")
                headers["Content-Type"] = "application/x-www-form-urlencoded"
        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                used = resp.headers.get("X-MBX-USED-WEIGHT-1M") or resp.headers.get("x-mbx-used-weight-1m")
                if used is not None:
                    try:
                        self.limiter.note_weight(0, from_header=int(used))
                    except ValueError:
                        pass
                body = resp.read().decode("utf-8")
                if not body:
                    return {}
                parsed = json.loads(body)
                return parsed if isinstance(parsed, dict) else {"data": parsed}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"http_{exc.code}:{err_body[:300]}") from exc

    def _live_gate_execution(self, endpoint_id: str) -> dict[str, Any] | None:
        meta = _endpoint_meta(endpoint_id) or {}
        if not meta.get("live_gated"):
            return None
        sec = security_state()
        if not sec.live_orders_allowed:
            return {
                "ok": False,
                "allowed": False,
                "executed": False,
                "endpoint_id": endpoint_id,
                "reason": "live_execution_blocked",
                "live_block_reason": sec.reason,
                "note": "Sim/paper only until legal unlock; spot REST execution stays gated",
            }
        return None

    # ----------------------------------------------------------- market (public)
    def exchange_information(self, symbols: list[str] | None = None, *, force: bool = False) -> dict[str, Any]:
        gate = self._gate("exchange_information", force=force)
        if not gate.get("allowed"):
            self._log("exchange_information", gate)
            return gate
        try:
            data = self.public.fetch_exchange_info(symbols)
            self._note_public_weight(20)
            out = {"ok": True, "endpoint_id": "exchange_information", "symbols": data, "count": len(data)}
            self._log("exchange_information", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "exchange_information", "error": self.last_error}
            self._log("exchange_information", out)
            return out

    def historical_klines(
        self, symbol: str, interval: str = "5m", limit: int = 200, *, force: bool = False
    ) -> dict[str, Any]:
        gate = self._gate("historical_klines", force=force)
        if not gate.get("allowed"):
            self._log("historical_klines", gate)
            return gate
        try:
            rows = self.public.fetch_klines(symbol, interval=interval, limit=limit)
            self._note_public_weight(2)
            out = {
                "ok": True,
                "endpoint_id": "historical_klines",
                "symbol": symbol,
                "interval": interval,
                "candles": rows,
                "count": len(rows),
            }
            self._log("historical_klines", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "historical_klines", "error": self.last_error}
            self._log("historical_klines", out)
            return out

    def ticker_24h(self, symbol: str, *, force: bool = False) -> dict[str, Any]:
        gate = self._gate("ticker_24h", force=force)
        if not gate.get("allowed"):
            self._log("ticker_24h", gate)
            return gate
        try:
            data = self.public.fetch_ticker(symbol)
            self._note_public_weight(2)
            out = {"ok": True, "endpoint_id": "ticker_24h", "symbol": symbol, "ticker": data}
            self._log("ticker_24h", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "ticker_24h", "error": self.last_error}
            self._log("ticker_24h", out)
            return out

    def order_book(self, symbol: str, limit: int = 20, *, force: bool = False) -> dict[str, Any]:
        gate = self._gate("order_book", force=force)
        if not gate.get("allowed"):
            self._log("order_book", gate)
            return gate
        try:
            data = self.public.fetch_order_book(symbol, limit=limit)
            self._note_public_weight(5)
            out = {"ok": True, "endpoint_id": "order_book", "symbol": symbol, "order_book": data}
            self._log("order_book", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "order_book", "error": self.last_error}
            self._log("order_book", out)
            return out

    def recent_trades(self, symbol: str, limit: int = 50, *, force: bool = False) -> dict[str, Any]:
        gate = self._gate("recent_trades", force=force)
        if not gate.get("allowed"):
            self._log("recent_trades", gate)
            return gate
        try:
            rows = self.public.fetch_recent_trades(symbol, limit=limit)
            self._note_public_weight(25)
            out = {
                "ok": True,
                "endpoint_id": "recent_trades",
                "symbol": symbol,
                "trades": rows,
                "count": len(rows),
            }
            self._log("recent_trades", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "recent_trades", "error": self.last_error}
            self._log("recent_trades", out)
            return out

    def best_bid_ask(self, symbol: str, *, force: bool = False) -> dict[str, Any]:
        gate = self._gate("best_bid_ask", force=force)
        if not gate.get("allowed"):
            self._log("best_bid_ask", gate)
            return gate
        try:
            data = self.public.fetch_book_ticker(symbol)
            self._note_public_weight(2)
            out = {"ok": True, "endpoint_id": "best_bid_ask", "symbol": symbol, "book_ticker": data}
            self._log("best_bid_ask", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "best_bid_ask", "error": self.last_error}
            self._log("best_bid_ask", out)
            return out

    def market_init_snapshot(self, symbol: str, *, interval: str = "5m", force: bool = False) -> dict[str, Any]:
        """REST init pack — not for continuous polling."""
        return {
            "ok": True,
            "usage": "initialization_and_reconciliation",
            "transport": "rest",
            "symbol": symbol,
            "exchange_information": self.exchange_information([symbol], force=force),
            "historical_klines": self.historical_klines(symbol, interval=interval, force=force),
            "ticker_24h": self.ticker_24h(symbol, force=force),
            "order_book": self.order_book(symbol, force=force),
            "recent_trades": self.recent_trades(symbol, limit=20, force=force),
            "best_bid_ask": self.best_bid_ask(symbol, force=force),
            "rate_limit": self.limiter.as_dict(),
            "note": "Use WebSocket for realtime after this init snapshot",
        }

    # --------------------------------------------------------------- account
    def account_information(self, *, force: bool = False) -> dict[str, Any]:
        gate = self._gate("account_information", force=force)
        if not gate.get("allowed"):
            self._log("account_information", gate)
            return gate
        try:
            raw = self._signed_request("GET", "/api/v3/account")
            self.limiter.note_weight(20)
            balances = raw.get("balances") if isinstance(raw, dict) else []
            non_zero = 0
            if isinstance(balances, list):
                for b in balances:
                    try:
                        if float(b.get("free") or 0) + float(b.get("locked") or 0) > 0:
                            non_zero += 1
                    except (TypeError, ValueError):
                        continue
            out = {
                "ok": True,
                "endpoint_id": "account_information",
                "can_trade": bool(raw.get("canTrade")) if isinstance(raw, dict) else None,
                "account_type": raw.get("accountType") if isinstance(raw, dict) else None,
                "non_zero_asset_count": non_zero,
                "maker_commission": raw.get("makerCommission") if isinstance(raw, dict) else None,
                "taker_commission": raw.get("takerCommission") if isinstance(raw, dict) else None,
                "note": "Balance amounts omitted from default admin view",
            }
            self._log("account_information", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "account_information", "error": self.last_error}
            self._log("account_information", out)
            return out

    def balances(self, *, force: bool = False, include_amounts: bool = False) -> dict[str, Any]:
        gate = self._gate("balances", force=force)
        if not gate.get("allowed"):
            self._log("balances", gate)
            return gate
        try:
            raw = self._signed_request("GET", "/api/v3/account")
            self.limiter.note_weight(20)
            rows = []
            for b in raw.get("balances") or []:
                try:
                    free = float(b.get("free") or 0)
                    locked = float(b.get("locked") or 0)
                except (TypeError, ValueError):
                    continue
                if free + locked <= 0:
                    continue
                item: dict[str, Any] = {"asset": b.get("asset")}
                if include_amounts:
                    item["free"] = free
                    item["locked"] = locked
                else:
                    item["has_balance"] = True
                rows.append(item)
            out = {
                "ok": True,
                "endpoint_id": "balances",
                "non_zero_asset_count": len(rows),
                "balances": rows if include_amounts else [{"asset": r["asset"], "has_balance": True} for r in rows],
                "amounts_included": include_amounts,
            }
            self._log("balances", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "balances", "error": self.last_error}
            self._log("balances", out)
            return out

    def commission_information(self, symbol: str, *, force: bool = False) -> dict[str, Any]:
        gate = self._gate("commission_information", force=force)
        if not gate.get("allowed"):
            self._log("commission_information", gate)
            return gate
        try:
            sym = BinancePublicClient.to_binance_symbol(symbol)
            raw = self._signed_request("GET", "/api/v3/account/commission", {"symbol": sym})
            self.limiter.note_weight(20)
            out = {
                "ok": True,
                "endpoint_id": "commission_information",
                "symbol": symbol,
                "commission": raw,
            }
            self._log("commission_information", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "commission_information", "error": self.last_error}
            self._log("commission_information", out)
            return out

    def open_orders(self, symbol: str | None = None, *, force: bool = False) -> dict[str, Any]:
        gate = self._gate("open_orders", force=force)
        if not gate.get("allowed"):
            self._log("open_orders", gate)
            return gate
        try:
            params: dict[str, Any] = {}
            if symbol:
                params["symbol"] = BinancePublicClient.to_binance_symbol(symbol)
            raw = self._signed_request("GET", "/api/v3/openOrders", params)
            self.limiter.note_weight(6 if symbol else 40)
            orders = raw.get("data") if isinstance(raw, dict) and "data" in raw else raw
            if not isinstance(orders, list):
                orders = []
            out = {
                "ok": True,
                "endpoint_id": "open_orders",
                "symbol": symbol,
                "count": len(orders),
                "orders": [
                    {
                        "symbol": o.get("symbol"),
                        "orderId": o.get("orderId"),
                        "status": o.get("status"),
                        "side": o.get("side"),
                        "type": o.get("type"),
                        "price": o.get("price"),
                        "stopPrice": o.get("stopPrice"),
                        "origQty": o.get("origQty"),
                        "executedQty": o.get("executedQty"),
                    }
                    for o in orders
                    if isinstance(o, dict)
                ],
            }
            self._log("open_orders", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "open_orders", "error": self.last_error}
            self._log("open_orders", out)
            return out

    def order_status(
        self,
        symbol: str,
        *,
        order_id: int | None = None,
        orig_client_order_id: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        return self.query_order(
            symbol,
            order_id=order_id,
            orig_client_order_id=orig_client_order_id,
            force=force,
            endpoint_id="order_status",
        )

    # ------------------------------------------------------------- execution
    def new_order(self, params: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
        blocked = self._live_gate_execution("new_order")
        if blocked:
            self._log("new_order", blocked)
            return blocked
        gate = self._gate("new_order", force=force)
        if not gate.get("allowed"):
            self._log("new_order", gate)
            return gate
        try:
            raw = self._signed_request("POST", "/api/v3/order", params)
            self.limiter.note_weight(1)
            out = {"ok": True, "endpoint_id": "new_order", "order": raw, "executed": True}
            self._log("new_order", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "new_order", "error": self.last_error}
            self._log("new_order", out)
            return out

    def cancel_order(
        self,
        symbol: str,
        *,
        order_id: int | None = None,
        orig_client_order_id: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        blocked = self._live_gate_execution("cancel_order")
        if blocked:
            self._log("cancel_order", blocked)
            return blocked
        gate = self._gate("cancel_order", force=force)
        if not gate.get("allowed"):
            self._log("cancel_order", gate)
            return gate
        params: dict[str, Any] = {"symbol": BinancePublicClient.to_binance_symbol(symbol)}
        if order_id is not None:
            params["orderId"] = int(order_id)
        if orig_client_order_id:
            params["origClientOrderId"] = orig_client_order_id
        try:
            raw = self._signed_request("DELETE", "/api/v3/order", params)
            self.limiter.note_weight(1)
            out = {"ok": True, "endpoint_id": "cancel_order", "order": raw, "executed": True}
            self._log("cancel_order", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "cancel_order", "error": self.last_error}
            self._log("cancel_order", out)
            return out

    def query_order(
        self,
        symbol: str,
        *,
        order_id: int | None = None,
        orig_client_order_id: str | None = None,
        force: bool = False,
        endpoint_id: str = "query_order",
    ) -> dict[str, Any]:
        gate = self._gate(endpoint_id if endpoint_id in {"query_order", "order_status"} else "query_order", force=force)
        if not gate.get("allowed"):
            self._log(endpoint_id, gate)
            return gate
        params: dict[str, Any] = {"symbol": BinancePublicClient.to_binance_symbol(symbol)}
        if order_id is not None:
            params["orderId"] = int(order_id)
        if orig_client_order_id:
            params["origClientOrderId"] = orig_client_order_id
        if "orderId" not in params and "origClientOrderId" not in params:
            out = {
                "ok": False,
                "endpoint_id": endpoint_id,
                "error": "orderId_or_origClientOrderId_required",
            }
            self._log(endpoint_id, out)
            return out
        try:
            raw = self._signed_request("GET", "/api/v3/order", params)
            self.limiter.note_weight(4)
            out = {"ok": True, "endpoint_id": endpoint_id, "order": raw}
            self._log(endpoint_id, out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": endpoint_id, "error": self.last_error}
            self._log(endpoint_id, out)
            return out

    def query_trades(self, symbol: str, *, limit: int = 50, force: bool = False) -> dict[str, Any]:
        gate = self._gate("query_trades", force=force)
        if not gate.get("allowed"):
            self._log("query_trades", gate)
            return gate
        try:
            raw = self._signed_request(
                "GET",
                "/api/v3/myTrades",
                {"symbol": BinancePublicClient.to_binance_symbol(symbol), "limit": int(limit)},
            )
            self.limiter.note_weight(20)
            trades = raw.get("data") if isinstance(raw, dict) and "data" in raw else raw
            if not isinstance(trades, list):
                trades = []
            out = {
                "ok": True,
                "endpoint_id": "query_trades",
                "symbol": symbol,
                "count": len(trades),
                "trades": trades[:limit],
            }
            self._log("query_trades", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "query_trades", "error": self.last_error}
            self._log("query_trades", out)
            return out

    def supported_protective_orders(self) -> dict[str, Any]:
        """Catalog of protective order types — placement still live-gated."""
        meta = _endpoint_meta("supported_protective_orders") or {}
        blocked = self._live_gate_execution("supported_protective_orders")
        return {
            "ok": True,
            "endpoint_id": "supported_protective_orders",
            "order_types": list(meta.get("order_types") or ()),
            "path": meta.get("path"),
            "placement_allowed": blocked is None,
            "placement_gate": blocked,
            "note": meta.get("note"),
            "official_docs": OFFICIAL_DOCS,
        }

    def place_protective_oco(self, params: dict[str, Any], *, force: bool = False) -> dict[str, Any]:
        blocked = self._live_gate_execution("supported_protective_orders")
        if blocked:
            self._log("supported_protective_orders", blocked)
            return blocked
        gate = self._gate("supported_protective_orders", force=force)
        if not gate.get("allowed"):
            self._log("supported_protective_orders", gate)
            return gate
        try:
            raw = self._signed_request("POST", "/api/v3/order/oco", params)
            self.limiter.note_weight(1)
            out = {
                "ok": True,
                "endpoint_id": "supported_protective_orders",
                "order": raw,
                "executed": True,
            }
            self._log("supported_protective_orders", out)
            return out
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)[:400]
            out = {"ok": False, "endpoint_id": "supported_protective_orders", "error": self.last_error}
            self._log("supported_protective_orders", out)
            return out

    # --------------------------------------------------------------- status
    def coverage(self) -> dict[str, Any]:
        implemented = {
            "exchange_information": True,
            "historical_klines": True,
            "ticker_24h": True,
            "order_book": True,
            "recent_trades": True,
            "best_bid_ask": True,
            "account_information": True,
            "balances": True,
            "commission_information": True,
            "open_orders": True,
            "order_status": True,
            "new_order": True,
            "cancel_order": True,
            "query_order": True,
            "query_trades": True,
            "supported_protective_orders": True,
        }
        market_ids = [r["id"] for r in MARKET_DATA_REST]
        account_ids = [r["id"] for r in ACCOUNT_REST]
        exec_ids = [r["id"] for r in EXECUTION_REST]
        return {
            "ok": True,
            "market_data": {i: implemented.get(i, False) for i in market_ids},
            "account": {i: implemented.get(i, False) for i in account_ids},
            "execution": {i: implemented.get(i, False) for i in exec_ids},
            "all_required_covered": all(implemented.get(i, False) for i in market_ids + account_ids + exec_ids),
            "transport_policy": TRANSPORT_POLICY,
            "official_docs": OFFICIAL_DOCS,
        }

    def as_dict(self) -> dict[str, Any]:
        sec = security_state()
        return {
            "ok": True,
            "section": "17_api_integration",
            "spot_only": True,
            "official_docs": OFFICIAL_DOCS,
            "coverage": self.coverage(),
            "rate_limit": self.limiter.as_dict(),
            "live_orders_allowed": sec.live_orders_allowed,
            "live_block_reason": sec.reason,
            "public_monitor": self.public.monitor.as_dict(),
            "recent_calls": list(self._call_log[-10:]),
            "last_error": self.last_error or None,
        }
