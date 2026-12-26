"""Signed Binance USDT-M Futures REST client (trade + read; no withdraw)."""

from __future__ import annotations

import os
from typing import Any, Callable

from futures_ai_bot.market_data.binance_futures_public import (
    DEFAULT_FAPI_BASE,
    normalize_fapi_symbol,
)
from futures_ai_bot.market_data.http import build_url
from futures_ai_bot.market_data.signed_http import default_signed_call, now_ms, sign_query

# Injected transport: (method, path, params) -> JSON payload
Transport = Callable[[str, str, dict[str, Any]], Any]


class BinanceFuturesSignedClient:
    """HMAC-signed fapi client. Secrets only from env / constructor — never logged."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        api_secret: str | None = None,
        base_url: str = DEFAULT_FAPI_BASE,
        recv_window: int = 5000,
        transport: Transport | None = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.getenv("BINANCE_API_KEY") or "").strip()
        self.api_secret = (
            api_secret if api_secret is not None else os.getenv("BINANCE_API_SECRET") or ""
        ).strip()
        self.base_url = base_url.rstrip("/")
        self.recv_window = int(recv_window)
        self._transport = transport

    def credentials_present(self) -> bool:
        return bool(self.api_key and self.api_secret)

    def can_send(self) -> bool:
        """True when a transport is injected (tests) or real API credentials exist."""
        return self._transport is not None or self.credentials_present()

    def _call(self, method: str, path: str, params: dict[str, Any] | None = None) -> Any:
        payload = dict(params or {})
        payload.setdefault("timestamp", now_ms())
        payload.setdefault("recvWindow", self.recv_window)
        if self._transport is not None:
            return self._transport(method.upper(), path, payload)

        if not self.credentials_present():
            raise PermissionError("missing_binance_api_credentials")

        signed = sign_query(self.api_secret, payload)
        if method.upper() == "GET":
            url = build_url(self.base_url, path) + "?" + signed
            return default_signed_call("GET", url, api_key=self.api_key, body=None)
        url = build_url(self.base_url, path)
        return default_signed_call(
            method.upper(),
            url,
            api_key=self.api_key,
            body=signed.encode("utf-8"),
        )

    def set_leverage(self, symbol: str, leverage: int) -> Any:
        return self._call(
            "POST",
            "/fapi/v1/leverage",
            {"symbol": normalize_fapi_symbol(symbol), "leverage": int(leverage)},
        )

    def set_margin_type(self, symbol: str, margin_type: str = "CROSSED") -> Any:
        return self._call(
            "POST",
            "/fapi/v1/marginType",
            {"symbol": normalize_fapi_symbol(symbol), "marginType": margin_type.upper()},
        )

    @staticmethod
    def _num_str(value: float | int | str) -> str:
        """Format decimals without scientific notation (Binance rejects bad precision)."""
        if isinstance(value, str):
            return value
        text = f"{float(value):.10f}".rstrip("0").rstrip(".")
        return text or "0"

    def place_market_order(
        self,
        *,
        symbol: str,
        side: str,
        quantity: float,
        client_order_id: str | None = None,
        reduce_only: bool = False,
    ) -> Any:
        params: dict[str, Any] = {
            "symbol": normalize_fapi_symbol(symbol),
            "side": side.upper(),
            "type": "MARKET",
            "quantity": self._num_str(quantity),
        }
        if client_order_id:
            params["newClientOrderId"] = client_order_id
        if reduce_only:
            params["reduceOnly"] = "true"
        return self._call("POST", "/fapi/v1/order", params)

    def place_algo_conditional(
        self,
        *,
        symbol: str,
        side: str,
        order_type: str,
        trigger_price: float,
        quantity: float | None = None,
        client_algo_id: str | None = None,
        reduce_only: bool = True,
        close_position: bool = False,
    ) -> Any:
        """POST /fapi/v1/algoOrder with algoType=CONDITIONAL (triggerPrice)."""
        params: dict[str, Any] = {
            "algoType": "CONDITIONAL",
            "symbol": normalize_fapi_symbol(symbol),
            "side": side.upper(),
            "type": order_type.upper(),
            "triggerPrice": self._num_str(trigger_price),
        }
        if close_position:
            params["closePosition"] = "true"
        else:
            if quantity is None:
                raise ValueError("quantity_required_unless_close_position")
            params["quantity"] = self._num_str(quantity)
            params["reduceOnly"] = "true" if reduce_only else "false"
        if client_algo_id:
            params["clientAlgoId"] = client_algo_id
        return self._call("POST", "/fapi/v1/algoOrder", params)

    def open_algo_orders(self, symbol: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if symbol:
            params["symbol"] = normalize_fapi_symbol(symbol)
        data = self._call("GET", "/fapi/v1/openAlgoOrders", params)
        if isinstance(data, list):
            return [row for row in data if isinstance(row, dict)]
        if isinstance(data, dict) and isinstance(data.get("orders"), list):
            return [row for row in data["orders"] if isinstance(row, dict)]
        return []

    def cancel_algo_order(self, *, symbol: str, algo_id: int | str) -> Any:
        return self._call(
            "DELETE",
            "/fapi/v1/algoOrder",
            {"symbol": normalize_fapi_symbol(symbol), "algoId": int(algo_id)},
        )

    def position_risk(self, symbol: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if symbol:
            params["symbol"] = normalize_fapi_symbol(symbol)
        data = self._call("GET", "/fapi/v2/positionRisk", params)
        if not isinstance(data, list):
            raise RuntimeError("positionRisk_invalid_payload")
        return [row for row in data if isinstance(row, dict)]

    def account(self) -> dict[str, Any]:
        data = self._call("GET", "/fapi/v2/account", {})
        if not isinstance(data, dict):
            raise RuntimeError("account_invalid_payload")
        return data

    def open_orders(self, symbol: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if symbol:
            params["symbol"] = normalize_fapi_symbol(symbol)
        data = self._call("GET", "/fapi/v1/openOrders", params)
        if not isinstance(data, list):
            raise RuntimeError("openOrders_invalid_payload")
        return [row for row in data if isinstance(row, dict)]

    def ping_signed(self) -> dict[str, Any]:
        """Read-only credential check (account snapshot, no orders)."""
        acct = self.account()
        return {
            "ok": True,
            "can_trade": bool(acct.get("canTrade")),
            "can_deposit": bool(acct.get("canDeposit")),
            "can_withdraw": bool(acct.get("canWithdraw")),
            "total_wallet_balance": acct.get("totalWalletBalance"),
            "available_balance": acct.get("availableBalance"),
        }
