"""Binance USDT-M signed REST — account / listenKey / orders (live)."""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any
from urllib.parse import urlencode

import httpx


class BinancePrivateClient:
    """HMAC-signed Futures API. Never logs secrets."""

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        *,
        base_url: str = "https://fapi.binance.com",
        timeout: float = 20.0,
    ):
        self.api_key = (api_key or "").strip()
        self.api_secret = (api_secret or "").strip()
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            headers={"X-MBX-APIKEY": self.api_key} if self.api_key else {},
        )

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.api_secret)

    def close(self) -> None:
        self._client.close()

    def _sign(self, params: dict[str, Any]) -> str:
        query = urlencode(params, doseq=True)
        return hmac.new(
            self.api_secret.encode("utf-8"),
            query.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def _request(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        signed: bool = True,
    ) -> Any:
        if not self.configured:
            raise RuntimeError("binance_api_keys_missing")
        p = dict(params or {})
        if signed:
            p["timestamp"] = int(time.time() * 1000)
            p["recvWindow"] = int(p.get("recvWindow") or 5000)
            p["signature"] = self._sign(p)
        last_exc: Exception | None = None
        for attempt in range(3):
            r = self._client.request(method.upper(), path, params=p)
            try:
                data = r.json()
            except Exception:  # noqa: BLE001
                data = {"raw": r.text}
            if r.status_code in {418, 429}:
                time.sleep(0.7 * (attempt + 1))
                last_exc = RuntimeError(
                    f"binance_http_{r.status_code}:{(data.get('msg') if isinstance(data, dict) else r.text)}"
                )
                # re-sign with fresh timestamp on retry
                if signed:
                    p["timestamp"] = int(time.time() * 1000)
                    p["signature"] = self._sign(p)
                continue
            if r.status_code >= 400:
                msg = data.get("msg") if isinstance(data, dict) else r.text
                raise RuntimeError(f"binance_http_{r.status_code}:{msg}")
            return data
        if last_exc:
            raise last_exc
        return None

    def ping(self) -> dict[str, Any]:
        for attempt in range(3):
            r = self._client.get("/fapi/v1/ping")
            if r.status_code in {418, 429}:
                time.sleep(0.7 * (attempt + 1))
                continue
            r.raise_for_status()
            return {"ok": True}
        r.raise_for_status()
        return {"ok": False}

    def account(self) -> dict[str, Any]:
        data = self._request("GET", "/fapi/v2/account")
        return data if isinstance(data, dict) else {}

    def balance(self) -> list[dict[str, Any]]:
        data = self._request("GET", "/fapi/v2/balance")
        return data if isinstance(data, list) else []

    def position_risk(self) -> list[dict[str, Any]]:
        data = self._request("GET", "/fapi/v2/positionRisk")
        return data if isinstance(data, list) else []

    def open_orders(self, symbol: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if symbol:
            params["symbol"] = symbol.upper()
        data = self._request("GET", "/fapi/v1/openOrders", params)
        return data if isinstance(data, list) else []

    def create_listen_key(self) -> str:
        # listenKey endpoint uses API key header; body unsigned per Binance futures docs
        r = self._client.post("/fapi/v1/listenKey")
        data = r.json() if r.content else {}
        if r.status_code >= 400:
            raise RuntimeError(f"listenKey_failed:{data}")
        key = str((data or {}).get("listenKey") or "")
        if not key:
            raise RuntimeError("listenKey_empty")
        return key

    def keepalive_listen_key(self) -> dict[str, Any]:
        r = self._client.put("/fapi/v1/listenKey")
        if r.status_code >= 400:
            raise RuntimeError(f"listenKey_keepalive_failed:{r.text}")
        return {"ok": True}

    def place_order(self, **params: Any) -> dict[str, Any]:
        data = self._request("POST", "/fapi/v1/order", params)
        return data if isinstance(data, dict) else {"raw": data}

    def place_algo_order(self, **params: Any) -> dict[str, Any]:
        """Conditional TP/SL via POST /fapi/v1/algoOrder (Binance Futures migration)."""
        body = dict(params)
        body.setdefault("algoType", "CONDITIONAL")
        data = self._request("POST", "/fapi/v1/algoOrder", body)
        return data if isinstance(data, dict) else {"raw": data}

    def open_algo_orders(self, symbol: str | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {}
        if symbol:
            params["symbol"] = symbol.upper()
        data = self._request("GET", "/fapi/v1/openAlgoOrders", params)
        return data if isinstance(data, list) else []

    def cancel_algo_order(
        self,
        *,
        symbol: str,
        algo_id: int | str | None = None,
        client_algo_id: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"symbol": symbol.upper()}
        if algo_id is not None:
            params["algoId"] = int(algo_id)
        if client_algo_id:
            params["clientAlgoId"] = client_algo_id
        data = self._request("DELETE", "/fapi/v1/algoOrder", params)
        return data if isinstance(data, dict) else {"raw": data}

    def cancel_all_algo_orders(self, symbol: str) -> dict[str, Any]:
        """Best-effort cancel of every open conditional order on the symbol."""
        cancelled: list[Any] = []
        errors: list[str] = []
        for row in self.open_algo_orders(symbol):
            algo_id = row.get("algoId")
            try:
                cancelled.append(
                    self.cancel_algo_order(symbol=symbol, algo_id=algo_id)
                )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{algo_id}:{exc}")
        return {
            "ok": not errors,
            "cancelled_n": len(cancelled),
            "errors": errors,
            "cancelled": cancelled[:20],
        }

    def connectivity_test(self) -> dict[str, Any]:
        """Signed smoke test — no orders placed."""
        out: dict[str, Any] = {
            "ok": False,
            "configured": self.configured,
            "steps": {},
            "assumed_success": False,
            "orders_placed": False,
        }
        if not self.configured:
            out["error"] = "binance_api_keys_missing"
            return out
        try:
            self.ping()
            out["steps"]["ping"] = True
            acct = self.account()
            out["steps"]["account"] = True
            out["can_trade"] = bool(acct.get("canTrade", True))
            assets = []
            for a in acct.get("assets") or []:
                wb = float(a.get("walletBalance") or 0)
                if wb != 0:
                    assets.append(
                        {
                            "asset": a.get("asset"),
                            "walletBalance": wb,
                            "availableBalance": float(a.get("availableBalance") or 0),
                        }
                    )
            out["balances_nonzero"] = assets[:12]
            out["total_wallet_balance"] = float(acct.get("totalWalletBalance") or 0)
            out["available_balance"] = float(acct.get("availableBalance") or 0)
            positions = [
                p
                for p in self.position_risk()
                if abs(float(p.get("positionAmt") or 0)) > 0
            ]
            out["steps"]["positions"] = True
            out["open_positions_n"] = len(positions)
            out["open_positions"] = [
                {
                    "symbol": p.get("symbol"),
                    "positionAmt": p.get("positionAmt"),
                    "entryPrice": p.get("entryPrice"),
                    "unRealizedProfit": p.get("unRealizedProfit"),
                    "leverage": p.get("leverage"),
                }
                for p in positions[:20]
            ]
            listen = self.create_listen_key()
            out["steps"]["listenKey"] = True
            out["listen_key_prefix"] = listen[:8] + "…"
            self.keepalive_listen_key()
            out["steps"]["listenKey_keepalive"] = True
            out["ok"] = True
        except Exception as exc:  # noqa: BLE001
            out["error"] = str(exc)
            out["ok"] = False
        return out
