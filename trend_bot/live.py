"""Live Binance USDT-M execution. Real orders only when keys are saved."""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from trend_bot.binance import REST

FEE_RATE = 0.0004
HOT_SL_USD = 0.05
HOT_TP_USD = 0.12


def _dec(value: float | str) -> Decimal:
    return Decimal(str(value))


def _round_tick(value: float, tick: str) -> str:
    tick_d = _dec(tick)
    if tick_d <= 0:
        return str(value)
    quant = (_dec(value) / tick_d).to_integral_value(rounding=ROUND_HALF_UP) * tick_d
    text = format(quant, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def dollar_exits(entry: float, qty: float, side: str, sl_usd: float = HOT_SL_USD, tp_usd: float = HOT_TP_USD) -> tuple[float, float]:
    if entry <= 0 or qty <= 0:
        raise RuntimeError("entry and qty are required for fixed exits")
    sl_dist = sl_usd / qty
    tp_dist = tp_usd / qty
    if side == "LONG":
        return entry - sl_dist, entry + tp_dist
    return entry + sl_dist, entry - tp_dist


def _floor_step(value: float, step: str) -> str:
    step_d = _dec(step)
    if step_d <= 0:
        return str(value)
    quant = (_dec(value) / step_d).to_integral_value(rounding=ROUND_DOWN) * step_d
    text = format(quant, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


class BinanceSigned:
    def __init__(self, api_key: str, api_secret: str, timeout: float = 12.0) -> None:
        self.api_key = api_key
        self.api_secret = api_secret
        self._client = httpx.Client(timeout=timeout, headers={"User-Agent": "trend-bot/1.0"})
        self._filters: dict[str, dict] = {}

    def close(self) -> None:
        self._client.close()

    def _sign(self, params: dict) -> dict:
        payload = dict(params)
        payload["timestamp"] = int(time.time() * 1000)
        payload["recvWindow"] = 5000
        query = urlencode(payload, doseq=True)
        payload["signature"] = hmac.new(
            self.api_secret.encode(), query.encode(), hashlib.sha256
        ).hexdigest()
        return payload

    def _request(self, method: str, path: str, params: dict | None = None) -> Any:
        signed = self._sign(params or {})
        headers = {"X-MBX-APIKEY": self.api_key}
        url = REST + path
        if method == "GET":
            r = self._client.get(url, params=signed, headers=headers)
        elif method == "DELETE":
            r = self._client.delete(url, params=signed, headers=headers)
        else:
            r = self._client.post(url, params=signed, headers=headers)
        if r.status_code >= 400:
            try:
                detail = r.json()
            except Exception:
                detail = {"msg": r.text}
            raise RuntimeError(detail.get("msg") or str(detail))
        return r.json()

    def account(self) -> dict:
        return self._request("GET", "/fapi/v2/account")

    def positions(self) -> list[dict]:
        rows = self._request("GET", "/fapi/v2/positionRisk")
        out = []
        for row in rows:
            amt = float(row.get("positionAmt") or 0)
            if abs(amt) < 1e-12:
                continue
            out.append(row)
        return out

    def set_leverage(self, symbol: str, leverage: int) -> None:
        self._request("POST", "/fapi/v1/leverage", {"symbol": symbol, "leverage": int(leverage)})

    def set_isolated(self, symbol: str) -> None:
        try:
            self._request("POST", "/fapi/v1/marginType", {"symbol": symbol, "marginType": "ISOLATED"})
        except RuntimeError as exc:
            if "No need to change" not in str(exc) and "margin type" not in str(exc).lower():
                raise

    def filters(self, symbol: str) -> dict:
        if symbol in self._filters:
            return self._filters[symbol]
        info = httpx.get(REST + "/fapi/v1/exchangeInfo", timeout=12).json()
        for row in info.get("symbols") or []:
            item = {"step": "0.001", "tick": "0.01", "min_qty": 0.0, "min_notional": 5.0}
            for f in row.get("filters") or []:
                if f.get("filterType") == "LOT_SIZE":
                    item["step"] = f.get("stepSize") or item["step"]
                    item["min_qty"] = float(f.get("minQty") or 0)
                elif f.get("filterType") == "PRICE_FILTER":
                    item["tick"] = f.get("tickSize") or item["tick"]
                elif f.get("filterType") in {"MIN_NOTIONAL", "NOTIONAL"}:
                    item["min_notional"] = float(f.get("notional") or f.get("minNotional") or 5)
            self._filters[str(row.get("symbol"))] = item
        return self._filters.get(symbol) or {"step": "0.001", "tick": "0.01", "min_qty": 0.0, "min_notional": 5.0}

    def market_order(self, symbol: str, side: str, quantity: str, reduce_only: bool = False) -> dict:
        params = {
            "symbol": symbol,
            "side": side,
            "type": "MARKET",
            "quantity": quantity,
        }
        if reduce_only:
            params["reduceOnly"] = "true"
        return self._request("POST", "/fapi/v1/order", params)

    def close_protect(self, symbol: str, side: str, stop: str, kind: str) -> dict:
        # Binance USD-M conditional SL/TP now live on the Algo Order API.
        return self._request(
            "POST",
            "/fapi/v1/algoOrder",
            {
                "algoType": "CONDITIONAL",
                "symbol": symbol,
                "side": side,
                "type": kind,
                "triggerPrice": stop,
                "closePosition": "true",
                "workingType": "MARK_PRICE",
            },
        )

    def cancel_all(self, symbol: str) -> None:
        try:
            self._request("DELETE", "/fapi/v1/allOpenOrders", {"symbol": symbol})
        except RuntimeError:
            pass
        try:
            self._request("DELETE", "/fapi/v1/algoOpenOrders", {"symbol": symbol})
        except RuntimeError:
            pass

    def dual_side(self) -> bool:
        data = self._request("GET", "/fapi/v1/positionSide/dual")
        return bool(data.get("dualSidePosition"))


class LiveBook:
    def __init__(
        self,
        path: Path,
        risk_pct: float = 0.5,
        leverage: float = 10.0,
        margin_usdt: float = 3.0,
        max_open: int = 5,
    ) -> None:
        self.path = path
        self.risk_pct = risk_pct
        self.leverage = leverage
        self.margin_usdt = margin_usdt
        self.max_open = max_open
        self.lock = threading.Lock()
        self.client: BinanceSigned | None = None
        self.last_error = ""
        self.wallet = 0.0
        self.available = 0.0
        self.state = {"open": [], "closed": [], "day_start_equity": 0.0, "day_key": time.strftime("%Y-%m-%d")}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                self.state.update(json.loads(self.path.read_text(encoding="utf-8")))
            except Exception:
                pass

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def connect(self, api_key: str, api_secret: str) -> dict:
        probe = BinanceSigned(api_key, api_secret)
        try:
            acct = probe.account()
            if probe.dual_side():
                raise RuntimeError("Hedge mode is on. Switch Binance Futures to One-way mode.")
        except Exception:
            probe.close()
            raise
        if self.client:
            self.client.close()
        self.client = probe
        self.wallet = float(acct.get("totalWalletBalance") or 0)
        self.available = float(acct.get("availableBalance") or 0)
        self.last_error = ""
        return {"ok": True, "wallet": self.wallet, "available": self.available}

    def disconnect(self) -> None:
        if self.client:
            self.client.close()
        self.client = None

    def ready(self) -> bool:
        return self.client is not None

    def _roll_day(self, equity: float) -> None:
        key = time.strftime("%Y-%m-%d")
        if self.state.get("day_key") != key:
            self.state["day_key"] = key
            self.state["day_start_equity"] = equity

    def sync(self) -> None:
        if not self.client:
            return
        acct = self.client.account()
        self.wallet = float(acct.get("totalWalletBalance") or 0)
        self.available = float(acct.get("availableBalance") or 0)
        live_rows = {str(r.get("symbol")): r for r in self.client.positions()}
        with self.lock:
            self._roll_day(self.wallet)
            still = []
            for pos in self.state["open"]:
                row = live_rows.get(pos["symbol"])
                if not row:
                    px = float(pos.get("mark") or pos["entry"])
                    still_closed = self._close_locked(pos, px, "EXCHANGE")
                    self.state["closed"].append(still_closed)
                    continue
                amt = float(row.get("positionAmt") or 0)
                pos["mark"] = float(row.get("markPrice") or pos["entry"])
                pos["qty"] = abs(amt)
                pos["unrealized"] = float(row.get("unRealizedProfit") or 0)
                still.append(pos)
            self.state["open"] = still
            self.state["closed"] = self.state["closed"][-400:]
            self.save()

    def open_trade(self, signal: dict, max_open: int | None = None, daily_loss_pct: float = 2.0) -> dict | None:
        max_open = self.max_open if max_open is None else max_open
        if not self.client:
            self.last_error = "Add Binance API key and secret first"
            return None
        self.sync()
        with self.lock:
            if any(p["symbol"] == signal["symbol"] for p in self.state["open"]):
                return None
            if len(self.state["open"]) >= max_open:
                return None
            start = float(self.state.get("day_start_equity") or self.wallet or 0)
            if start > 0 and (start - self.wallet) / start * 100 >= daily_loss_pct:
                self.last_error = "Daily loss limit reached"
                return None
        symbol = signal["symbol"]
        side = signal["side"]
        entry = float(signal["entry"])
        stop = float(signal["stop"])
        take = float(signal["take"])
        hot = signal.get("bucket") == "HOT"
        sl_dist = abs(entry - stop)
        if entry <= 0 or self.wallet <= 0:
            return None
        if not hot and (sl_dist <= 0 or take <= 0):
            return None
        if self.available < self.margin_usdt:
            self.last_error = "Available balance below $3 margin"
            return None
        notional = self.margin_usdt * self.leverage
        qty = notional / entry
        filters = self.client.filters(symbol)
        qty_s = _floor_step(qty, filters["step"])
        if float(qty_s) < float(filters["min_qty"]):
            qty_s = _floor_step(float(filters["min_qty"]), filters["step"])
        if float(qty_s) * entry < float(filters["min_notional"]):
            need = float(filters["min_notional"]) / entry
            qty_s = _floor_step(need + float(filters["step"]), filters["step"])
        # Keep the ticket near $3 margin. Skip coins whose Binance minimum is larger.
        if float(qty_s) * entry > notional * 1.35:
            self.last_error = f"{symbol}: Binance minimum size is above $3 x {int(self.leverage)}"
            return None
        if hot:
            stop, take = dollar_exits(entry, float(qty_s), side)
        risk_usdt = HOT_SL_USD if hot else abs(entry - stop) * float(qty_s)
        stop_s = _round_tick(stop, filters["tick"]) if hot else _floor_step(stop, filters["tick"])
        take_s = _round_tick(take, filters["tick"]) if hot else _floor_step(take, filters["tick"])
        order_side = "BUY" if side == "LONG" else "SELL"
        close_side = "SELL" if side == "LONG" else "BUY"
        try:
            self.client.set_isolated(symbol)
            self.client.set_leverage(symbol, int(self.leverage))
            filled = self.client.market_order(symbol, order_side, qty_s)
            fill_px = float(filled.get("avgPrice") or 0) or entry
            if hot:
                stop, take = dollar_exits(fill_px, float(qty_s), side)
                stop_s = _round_tick(stop, filters["tick"])
                take_s = _round_tick(take, filters["tick"])
            try:
                self.client.close_protect(symbol, close_side, stop_s, "STOP_MARKET")
                self.client.close_protect(symbol, close_side, take_s, "TAKE_PROFIT_MARKET")
            except Exception as exc:
                self.client.market_order(symbol, close_side, qty_s, reduce_only=True)
                self.last_error = f"{symbol}: protective order failed, position closed ({exc})"
                return None
        except Exception as exc:
            self.last_error = f"{symbol}: {exc}"
            return None
        pos = {
            "id": f"{symbol}-{int(time.time())}",
            "symbol": symbol,
            "side": side,
            "entry": fill_px,
            "stop": float(stop_s),
            "take": float(take_s),
            "qty": float(qty_s),
            "margin": self.margin_usdt,
            "leverage": self.leverage,
            "risk_usdt": risk_usdt,
            "rr": float(signal.get("rr") or 2),
            "opened_at": int(time.time()),
            "mark": fill_px,
            "reason": signal.get("reason") or "",
            "live": True,
            "bucket": signal.get("bucket") or "",
            "exit_mode": "HOT_FIXED" if hot else "STRATEGY",
        }
        with self.lock:
            self.state["open"].append(pos)
            self.save()
        return pos

    def apply_hot_exits(self, symbols: set[str]) -> None:
        if not self.client:
            return
        with self.lock:
            opens = [dict(p) for p in self.state["open"]]
        for pos in opens:
            if pos.get("exit_mode") == "HOT_FIXED":
                continue
            if pos["symbol"] not in symbols and pos.get("bucket") != "HOT":
                continue
            try:
                self._replace_hot_exits(pos)
            except Exception as exc:
                self.last_error = f"{pos['symbol']}: hot SL/TP update failed ({exc})"

    def _replace_hot_exits(self, pos: dict) -> None:
        symbol = pos["symbol"]
        side = pos["side"]
        filters = self.client.filters(symbol)
        stop, take = dollar_exits(float(pos["entry"]), float(pos["qty"]), side)
        stop_s = _round_tick(stop, filters["tick"])
        take_s = _round_tick(take, filters["tick"])
        close_side = "SELL" if side == "LONG" else "BUY"
        mark = float(pos.get("mark") or pos["entry"])
        if side == "LONG" and (mark <= float(stop_s) or mark >= float(take_s)):
            return
        if side == "SHORT" and (mark >= float(stop_s) or mark <= float(take_s)):
            return
        self.client.cancel_all(symbol)
        try:
            self.client.close_protect(symbol, close_side, stop_s, "STOP_MARKET")
            self.client.close_protect(symbol, close_side, take_s, "TAKE_PROFIT_MARKET")
        except Exception:
            old_stop = _floor_step(float(pos["stop"]), filters["tick"])
            old_take = _floor_step(float(pos["take"]), filters["tick"])
            self.client.close_protect(symbol, close_side, old_stop, "STOP_MARKET")
            self.client.close_protect(symbol, close_side, old_take, "TAKE_PROFIT_MARKET")
            raise
        with self.lock:
            for row in self.state["open"]:
                if row["symbol"] == symbol:
                    row["stop"] = float(stop_s)
                    row["take"] = float(take_s)
                    row["risk_usdt"] = HOT_SL_USD
                    row["rr"] = round(HOT_TP_USD / HOT_SL_USD, 2)
                    row["exit_mode"] = "HOT_FIXED"
                    row["bucket"] = "HOT"
            self.save()

    def close_symbol(self, symbol: str, why: str = "MANUAL") -> dict | None:
        if not self.client:
            return None
        self.sync()
        with self.lock:
            pos = next((p for p in self.state["open"] if p["symbol"] == symbol), None)
        if not pos:
            # still flatten any exchange leftover
            rows = [r for r in self.client.positions() if r.get("symbol") == symbol]
            if not rows:
                return None
            amt = abs(float(rows[0].get("positionAmt") or 0))
            side = "SELL" if float(rows[0].get("positionAmt") or 0) > 0 else "BUY"
            filters = self.client.filters(symbol)
            self.client.cancel_all(symbol)
            self.client.market_order(symbol, side, _floor_step(amt, filters["step"]), reduce_only=True)
            return {"symbol": symbol, "why": why}
        filters = self.client.filters(symbol)
        close_side = "SELL" if pos["side"] == "LONG" else "BUY"
        self.client.cancel_all(symbol)
        self.client.market_order(symbol, close_side, _floor_step(float(pos["qty"]), filters["step"]), reduce_only=True)
        px = float(pos.get("mark") or pos["entry"])
        with self.lock:
            rec = self._close_locked(pos, px, why)
            self.state["open"] = [p for p in self.state["open"] if p["symbol"] != symbol]
            self.state["closed"].append(rec)
            self.save()
        return rec

    def _close_locked(self, pos: dict, px: float, why: str) -> dict:
        qty = float(pos["qty"])
        entry = float(pos["entry"])
        gross = (px - entry) * qty if pos["side"] == "LONG" else (entry - px) * qty
        pnl = gross - (qty * px * FEE_RATE) - (qty * entry * FEE_RATE)
        risk = float(pos.get("risk_usdt") or 0) or 1.0
        return {
            **pos,
            "exit": px,
            "closed_at": int(time.time()),
            "why": why,
            "pnl": round(pnl, 4),
            "r_multiple": round(pnl / risk, 3),
        }

    def stats(self) -> dict:
        closed = list(self.state.get("closed") or [])
        wins = [t for t in closed if float(t.get("pnl") or 0) > 0]
        losses = [t for t in closed if float(t.get("pnl") or 0) <= 0]
        gp = sum(float(t["pnl"]) for t in wins)
        gl = abs(sum(float(t["pnl"]) for t in losses))
        pf = (gp / gl) if gl > 0 else (gp if gp > 0 else 0)
        wr = (len(wins) / len(closed) * 100) if closed else 0
        avg_r = (sum(float(t.get("r_multiple") or 0) for t in closed) / len(closed)) if closed else 0
        return {
            "trades": len(closed),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(wr, 1),
            "profit_factor": round(pf, 2),
            "avg_r": round(avg_r, 2),
            "realized": round(sum(float(t.get("pnl") or 0) for t in closed), 4),
        }

    def snapshot(self) -> dict:
        unreal = 0.0
        with self.lock:
            opens = list(self.state["open"])
            closed = list(self.state["closed"][-50:])
        for pos in opens:
            unreal += float(pos.get("unrealized") or 0)
        equity = self.wallet if self.client else 0.0
        return {
            "cash": round(self.available, 4),
            "equity": round(equity, 4),
            "unrealized": round(unreal, 4),
            "used_margin": round(max(equity - self.available, 0), 4),
            "open": opens,
            "closed": closed,
            "stats": self.stats(),
            "risk_pct": self.risk_pct,
            "leverage": self.leverage,
            "margin_usdt": self.margin_usdt,
            "max_open": self.max_open,
            "rr_target": 2.0,
        }
