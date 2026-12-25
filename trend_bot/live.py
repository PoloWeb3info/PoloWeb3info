"""Live Binance USDT-M execution. Real orders only when keys are saved."""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from decimal import Decimal, ROUND_DOWN
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from trend_bot.binance import REST
from trend_bot.strategy import fill_still_open, levels_from_fill, price_in_zone

FEE_RATE = 0.0004
MIN_TRADE_QUOTE_VOLUME = 20_000_000


def _dec(value: float | str) -> Decimal:
    return Decimal(str(value))


def _ceil_step(value: float, step: str) -> str:
    floored = _floor_step(value, step)
    if _dec(floored) >= _dec(value):
        return floored
    return _floor_step(float(_dec(floored) + _dec(step)), step)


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

    def limit_ioc(self, symbol: str, side: str, quantity: str, price: str) -> dict:
        return self._request(
            "POST",
            "/fapi/v1/order",
            {
                "symbol": symbol,
                "side": side,
                "type": "LIMIT",
                "timeInForce": "IOC",
                "quantity": quantity,
                "price": price,
            },
        )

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
        max_open: int = 8,
    ) -> None:
        self.path = path
        self.risk_pct = risk_pct
        self.leverage = leverage
        self.margin_usdt = margin_usdt
        self.max_open = max_open
        self.lock = threading.Lock()
        self.client: BinanceSigned | None = None
        self.entry_guard = None
        self.last_error = ""
        self.wallet = 0.0
        self.available = 0.0
        self.state = {"open": [], "closed": [], "reentry_block": {}, "signal_seen": {}, "pending_setups": {}, "day_start_equity": 0.0, "day_key": time.strftime("%Y-%m-%d")}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                self.state.update(json.loads(self.path.read_text(encoding="utf-8")))
            except Exception:
                pass
        # A rule change must record the current board once before any new order.
        if self.state.get("signal_rule") != "chart_structure":
            self.state["signal_seen_ready"] = False
            self.state["signal_rule"] = "chart_structure"
        self.state.setdefault("pending_setups", {})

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
                    self._block_reentry(pos, "EXCHANGE")
                    continue
                amt = float(row.get("positionAmt") or 0)
                exchange_entry = float(row.get("entryPrice") or 0)
                if exchange_entry > 0:
                    pos["entry"] = exchange_entry
                pos["mark"] = float(row.get("markPrice") or pos["entry"])
                pos["qty"] = abs(amt)
                pos["unrealized"] = float(row.get("unRealizedProfit") or 0)
                lev = float(row.get("leverage") or pos.get("leverage") or self.leverage or 10)
                pos["leverage"] = lev
                notional = abs(float(row.get("notional") or 0))
                if notional <= 0 and pos["mark"]:
                    notional = abs(amt) * float(pos["mark"])
                pos["margin"] = (notional / lev) if lev else float(pos.get("margin") or self.margin_usdt)
                still.append(pos)
            self.state["open"] = still
            self.state["closed"] = self.state["closed"][-400:]
            self.save()

    def sync_marks(self) -> bool:
        """Refresh mark price and unrealized PnL. False means a full sync should close or adopt positions."""
        if not self.client:
            return True
        live_rows = {str(r.get("symbol")): r for r in self.client.positions()}
        with self.lock:
            opened = self.state["open"]
            if len(live_rows) != len(opened):
                return False
            for pos in opened:
                row = live_rows.get(pos["symbol"])
                if not row:
                    return False
                exchange_entry = float(row.get("entryPrice") or 0)
                if exchange_entry > 0:
                    pos["entry"] = exchange_entry
                pos["mark"] = float(row.get("markPrice") or pos.get("mark") or pos["entry"])
                pos["qty"] = abs(float(row.get("positionAmt") or 0))
                pos["unrealized"] = float(row.get("unRealizedProfit") or 0)
        return True

    def pending_setups(self) -> dict:
        with self.lock:
            return dict(self.state.get("pending_setups") or {})

    def save_setup(self, setup: dict) -> bool:
        symbol = str(setup.get("symbol") or "")
        if not symbol:
            return False
        with self.lock:
            pending = self.state.setdefault("pending_setups", {})
            if symbol in pending:
                return False
            if any(p.get("symbol") == symbol for p in self.state.get("open") or []):
                return False
            pending[symbol] = dict(setup)
            self.save()
            return True

    def drop_setup(self, symbol: str, why: str = "") -> None:
        with self.lock:
            pending = self.state.setdefault("pending_setups", {})
            if symbol in pending:
                pending.pop(symbol, None)
                self.save()
        if why:
            self.last_error = f"{symbol}: pending setup cancelled, {why}"

    def _close_zone_fill(self, symbol: str, close_side: str, qty_s: str, why: str) -> bool:
        try:
            self.client.market_order(symbol, close_side, qty_s, reduce_only=True)
        except Exception as exc:
            self.last_error = f"{symbol}: {why} and close failed ({exc})"
            return False
        self.last_error = f"{symbol}: {why}, position closed"
        return True

    def open_trade(self, signal: dict, max_open: int | None = None, daily_loss_pct: float = 2.0, replace: bool = False) -> dict | None:
        max_open = self.max_open if max_open is None else max_open
        if not self.client:
            self.last_error = "Add Binance API key and secret first"
            return None
        self.sync()
        with self.lock:
            if any(p["symbol"] == signal["symbol"] for p in self.state["open"]):
                return None
            if not replace and len(self.state["open"]) >= max_open:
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
        sl_dist = abs(entry - stop)
        if sl_dist <= 0 or entry <= 0 or take <= 0 or self.wallet <= 0:
            return None
        scale = float(signal.get("size_scale") or 1)
        if side != "LONG" or scale <= 0 or scale > 1:
            scale = 1.0
        margin_needed = self.margin_usdt * scale
        if self.available < margin_needed:
            self.last_error = f"Available balance below ${margin_needed:.2f} margin"
            return None
        quote_volume = float(signal.get("quote_volume") or 0)
        if quote_volume < MIN_TRADE_QUOTE_VOLUME:
            self.last_error = f"{symbol}: 24h volume below 20M, trade skipped"
            return None
        if self.blocked_same_side(symbol, side):
            self.last_error = f"{symbol}: waiting for a fresh signal after the last close"
            return None
        if self.client:
            leftover = [r for r in self.client.positions() if r.get("symbol") == symbol]
            if leftover:
                self.last_error = f"{symbol}: exchange already has this position"
                return None
        notional = self.margin_usdt * self.leverage * scale
        qty = notional / entry
        filters = self.client.filters(symbol)
        qty_s = _floor_step(qty, filters["step"])
        reduced_long = side == "LONG" and scale < 1
        if float(qty_s) < float(filters["min_qty"]):
            qty_s = _floor_step(float(filters["min_qty"]), filters["step"])
        if float(qty_s) * entry < float(filters["min_notional"]):
            need = float(filters["min_notional"]) / entry
            qty_s = _floor_step(need + float(filters["step"]), filters["step"])
        actual_notional = float(qty_s) * entry
        # A reduced long must stay inside the risk-capped size. Do not bump it
        # up to Binance minimum if that would put more dollars at the wide stop.
        if reduced_long and actual_notional > notional * 1.02:
            self.last_error = f"{symbol}: reduced long size is below Binance minimum"
            return None
        # Keep the ticket near $3 margin. Skip coins whose Binance minimum is larger.
        if actual_notional > notional * 1.35:
            self.last_error = f"{symbol}: Binance minimum size is above $3 x {int(self.leverage)}"
            return None
        if reduced_long and actual_notional > 0:
            margin_needed = actual_notional / self.leverage
        risk_usdt = abs(entry - stop) * float(qty_s)
        stop_s = _floor_step(stop, filters["tick"])
        take_s = _floor_step(take, filters["tick"])
        order_side = "BUY" if side == "LONG" else "SELL"
        close_side = "SELL" if side == "LONG" else "BUY"
        try:
            self.client.set_isolated(symbol)
            self.client.set_leverage(symbol, int(self.leverage))
            # Recheck the chart plan on the executable price immediately before the order.
            if self.entry_guard:
                try:
                    checked = self.entry_guard(signal)
                except Exception as exc:
                    self.last_error = f"{symbol}: entry recheck failed ({exc})"
                    return None
                if not checked or str(checked.get("side") or "") != side or not checked.get("entry_ok", True):
                    self.last_error = f"{symbol}: chart plan failed at the current price, entry aborted"
                    return None
                signal = checked
                entry = float(signal.get("entry") or 0)
                stop = float(signal.get("stop") or 0)
                take = float(signal.get("take") or 0)
                if entry <= 0 or stop <= 0 or take <= 0 or abs(entry - stop) <= 0:
                    self.last_error = f"{symbol}: chart plan failed at the current price, entry aborted"
                    return None
                qty = notional / entry
                qty_s = _floor_step(qty, filters["step"])
                if float(qty_s) < float(filters["min_qty"]):
                    qty_s = _floor_step(float(filters["min_qty"]), filters["step"])
                if float(qty_s) * entry < float(filters["min_notional"]):
                    need = float(filters["min_notional"]) / entry
                    qty_s = _floor_step(need + float(filters["step"]), filters["step"])
                actual_notional = float(qty_s) * entry
                if reduced_long and actual_notional > notional * 1.02:
                    self.last_error = f"{symbol}: reduced long size is below Binance minimum"
                    return None
                if actual_notional > notional * 1.35:
                    self.last_error = f"{symbol}: Binance minimum size is above $3 x {int(self.leverage)}"
                    return None
                risk_usdt = abs(entry - stop) * float(qty_s)
                stop_s = _floor_step(stop, filters["tick"])
                take_s = _floor_step(take, filters["tick"])
            zone_low = float(signal.get("zone_low") or 0)
            zone_high = float(signal.get("zone_high") or 0)
            if zone_low > 0 and zone_high >= zone_low:
                if not price_in_zone(entry, zone_low, zone_high):
                    self.last_error = f"{symbol}: price left the entry zone, order not sent"
                    return None
                limit_px = _floor_step(zone_high, filters["tick"]) if side == "LONG" else _ceil_step(zone_low, filters["tick"])
                if not price_in_zone(float(limit_px), zone_low, zone_high):
                    self.last_error = f"{symbol}: zone limit price is outside the entry zone, order not sent"
                    return None
                filled = self.client.limit_ioc(symbol, order_side, qty_s, limit_px)
                filled_qty = float(filled.get("executedQty") or 0)
                if filled_qty <= 0:
                    self.last_error = f"{symbol}: zone limit order did not fill"
                    return None
                qty_s = _floor_step(filled_qty, filters["step"])
                if float(qty_s) <= 0:
                    self._close_zone_fill(symbol, close_side, format(filled_qty, "f"), "zone fill was below the quantity step")
                    return None
            else:
                filled = self.client.market_order(symbol, order_side, qty_s)
            fill_px = float(filled.get("avgPrice") or 0)
            if fill_px <= 0:
                executed = float(filled.get("executedQty") or 0)
                quote = float(filled.get("cumQuote") or 0)
                if executed > 0 and quote > 0:
                    fill_px = quote / executed
            if fill_px <= 0:
                if zone_low > 0 and zone_high >= zone_low:
                    self._close_zone_fill(symbol, close_side, qty_s, "zone fill price missing")
                    return None
                fill_px = entry
            if zone_low > 0 and zone_high >= zone_low and not price_in_zone(fill_px, zone_low, zone_high):
                self._close_zone_fill(symbol, close_side, qty_s, "fill left the entry zone")
                return None
            planned_pct = abs(entry - stop) / entry
            # Keep the planned stop distance, but measure it from the real fill.
            # A fill already through the old stop or target is closed at once.
            if not fill_still_open(side, fill_px, stop, take):
                self.client.market_order(symbol, close_side, qty_s, reduce_only=True)
                self.last_error = f"{symbol}: fill already through the planned stop or target, position closed"
                return None
            stop, take = levels_from_fill(side, fill_px, planned_pct, float(signal.get("rr") or 1.0))
            stop_s = _floor_step(stop, filters["tick"])
            take_s = _floor_step(take, filters["tick"])
            risk_usdt = abs(fill_px - float(stop_s)) * float(qty_s)
            try:
                self.client.close_protect(symbol, close_side, stop_s, "STOP_MARKET")
                self.client.close_protect(symbol, close_side, take_s, "TAKE_PROFIT_MARKET")
            except Exception as exc:
                self.client.cancel_all(symbol)
                try:
                    self.client.market_order(symbol, close_side, qty_s, reduce_only=True)
                except Exception as close_exc:
                    self.last_error = f"{symbol}: protective order failed and close failed ({exc}; {close_exc})"
                    return None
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
            "margin": round(margin_needed, 4),
            "leverage": self.leverage,
            "risk_usdt": risk_usdt,
            "rr": float(signal.get("rr") or 2),
            "opened_at": int(time.time()),
            "mark": fill_px,
            "reason": signal.get("reason") or "",
            "pattern": signal.get("pattern") or "",
            "pattern_time": int(signal.get("pattern_time") or 0),
            "pattern_tf": signal.get("pattern_tf") or "15m",
            "support": float(signal.get("support") or 0),
            "resistance": float(signal.get("resistance") or 0),
            "live": True,
        }
        with self.lock:
            self.state["open"].append(pos)
            self.save()
        return pos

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
        leftover = [r for r in self.client.positions() if r.get("symbol") == symbol and abs(float(r.get("positionAmt") or 0)) > 0]
        if leftover:
            time.sleep(0.4)
            leftover = [r for r in self.client.positions() if r.get("symbol") == symbol and abs(float(r.get("positionAmt") or 0)) > 0]
        if leftover:
            self.last_error = f"{symbol}: close did not flatten the position"
            return None
        px = float(pos.get("mark") or pos["entry"])
        with self.lock:
            rec = self._close_locked(pos, px, why)
            self.state["open"] = [p for p in self.state["open"] if p["symbol"] != symbol]
            self.state["closed"].append(rec)
            self._block_reentry(pos, why)
            self.save()
        return rec

    def adopt_missing(self, signals: list[dict]) -> None:
        """Take back an exchange position that filled but never reached the book."""
        if not self.client:
            return
        by_symbol = {str(s.get("symbol") or ""): s for s in signals}
        live_rows = {str(r.get("symbol")): r for r in self.client.positions()}
        with self.lock:
            known = {p["symbol"] for p in self.state["open"]}
        for symbol, row in live_rows.items():
            if symbol in known:
                continue
            amt = float(row.get("positionAmt") or 0)
            if abs(amt) < 1e-12:
                continue
            side = "LONG" if amt > 0 else "SHORT"
            entry = float(row.get("entryPrice") or 0)
            signal = by_symbol.get(symbol) or {}
            stop = float(signal.get("stop") or 0)
            take = float(signal.get("take") or 0)
            if signal.get("side") != side or stop <= 0 or take <= 0:
                stop = entry * (0.99 if side == "LONG" else 1.01)
                take = entry * (1.01 if side == "LONG" else 0.99)
            filters = self.client.filters(symbol)
            stop_s = _floor_step(stop, filters["tick"])
            take_s = _floor_step(take, filters["tick"])
            close_side = "SELL" if side == "LONG" else "BUY"
            try:
                self.client.cancel_all(symbol)
                self.client.close_protect(symbol, close_side, stop_s, "STOP_MARKET")
                self.client.close_protect(symbol, close_side, take_s, "TAKE_PROFIT_MARKET")
            except Exception as exc:
                self.last_error = f"{symbol}: could not protect adopted position ({exc})"
                continue
            pos = {
                "id": f"{symbol}-adopt-{int(time.time())}",
                "symbol": symbol,
                "side": side,
                "entry": entry,
                "stop": float(stop_s),
                "take": float(take_s),
                "qty": abs(amt),
                "margin": self.margin_usdt,
                "leverage": self.leverage,
                "risk_usdt": abs(entry - float(stop_s)) * abs(amt),
                "rr": float(signal.get("rr") or 1),
                "opened_at": int(time.time()),
                "mark": float(row.get("markPrice") or entry),
                "reason": signal.get("reason") or "Adopted exchange position",
                "live": True,
            }
            with self.lock:
                if any(p["symbol"] == symbol for p in self.state["open"]):
                    continue
                self.state["open"].append(pos)
                self.save()

    def mark_opposite(self, symbol: str, now: float) -> float:
        """Remember when the chart signal first turned against this open trade."""
        with self.lock:
            pos = next((p for p in self.state["open"] if p.get("symbol") == symbol), None)
            if not pos:
                return now
            started = float(pos.get("opposite_since") or 0)
            if started > 0:
                return started
            pos["opposite_since"] = now
            self.save()
            return now

    def clear_opposite(self, symbol: str) -> None:
        """WAIT or the same side is not a signal change, so any opposite mark is cleared."""
        with self.lock:
            pos = next((p for p in self.state["open"] if p.get("symbol") == symbol), None)
            if not pos or not pos.get("opposite_since"):
                return
            pos.pop("opposite_since", None)
            self.save()

    def reverse_trade(self, signal: dict) -> dict | None:
        symbol = str(signal.get("symbol") or "")
        side = str(signal.get("side") or "")
        if side not in {"LONG", "SHORT"}:
            return None
        if float(signal.get("stop") or 0) <= 0 or float(signal.get("take") or 0) <= 0:
            self.last_error = f"{symbol}: reverse skipped, signal has no stop or target"
            return None
        if float(signal.get("quote_volume") or 0) < MIN_TRADE_QUOTE_VOLUME:
            self.last_error = f"{symbol}: reverse skipped, 24h volume below 20M"
            return None
        with self.lock:
            pos = next((p for p in self.state["open"] if p["symbol"] == symbol), None)
        if not pos or pos.get("side") == side:
            return None
        closed = self.close_symbol(symbol, "REVERSE")
        if not closed:
            self.last_error = f"{symbol}: reverse stopped because the open trade did not close"
            return None
        opened = self.open_trade(signal, replace=True)
        if not opened:
            self.last_error = f"{symbol}: closed the old trade, but the reverse entry failed ({self.last_error})"
        return opened

    def seed_reentry_blocks(self) -> None:
        """After a restart, keep the last closed side blocked until a fresh signal appears."""
        with self.lock:
            if self.state.get("reentry_seeded"):
                return
            blocks = dict(self.state.get("reentry_block") or {})
            open_syms = {p.get("symbol") for p in self.state.get("open") or []}
            latest = {}
            for trade in self.state.get("closed") or []:
                symbol = trade.get("symbol")
                if symbol:
                    latest[symbol] = trade
            for symbol, trade in latest.items():
                if symbol in open_syms or symbol in blocks:
                    continue
                side = trade.get("side")
                if side in {"LONG", "SHORT"} and trade.get("why") != "SIGNAL":
                    blocks[symbol] = {
                        "side": side,
                        "closed_at": trade.get("closed_at"),
                        "why": trade.get("why") or "",
                    }
            self.state["reentry_block"] = blocks
            self.state["reentry_seeded"] = True
            self.save()

    def blocked_same_side(self, symbol: str, side: str) -> bool:
        block = (self.state.get("reentry_block") or {}).get(symbol) or {}
        return block.get("side") == side and side in {"LONG", "SHORT"}

    def note_signal(self, symbol: str, side: str) -> None:
        """Clear the block once the old setup ends or the opposite signal appears."""
        with self.lock:
            blocks = self.state.setdefault("reentry_block", {})
            block = blocks.get(symbol)
            if not block:
                return
            if side == "WAIT" or (side in {"LONG", "SHORT"} and side != block.get("side")):
                blocks.pop(symbol, None)
                self.save()

    def signals_seeded(self) -> bool:
        return bool(self.state.get("signal_seen_ready"))

    def is_new_signal(self, symbol: str, side: str) -> bool:
        """True while this side is still inside the 15 minutes after it first appeared."""
        if side not in {"LONG", "SHORT"}:
            return False
        if not self.state.get("signal_seen_ready"):
            return False
        window = (self.state.get("signal_new") or {}).get(symbol) or {}
        if window.get("side") == side and time.time() < float(window.get("until") or 0):
            return True
        previous = (self.state.get("signal_seen") or {}).get(symbol)
        return previous != side

    def remember_signals(self, rows: list[dict]) -> None:
        """Store the latest side. The first scan after deploy only records, it does not chase old signals."""
        with self.lock:
            seeding = not self.state.get("signal_seen_ready")
            seen = dict(self.state.get("signal_seen") or {})
            windows = dict(self.state.get("signal_new") or {})
            until = int(time.time()) + 900
            for row in rows:
                if row.get("stale"):
                    continue
                symbol = str(row.get("symbol") or "")
                side = str(row.get("side") or "WAIT")
                if not symbol:
                    continue
                previous = seen.get(symbol)
                if not seeding and side in {"LONG", "SHORT"} and previous != side:
                    windows[symbol] = {"side": side, "until": until}
                elif side not in {"LONG", "SHORT"}:
                    windows.pop(symbol, None)
                seen[symbol] = side
            self.state["signal_seen"] = seen
            self.state["signal_new"] = windows
            self.state["signal_seen_ready"] = True
            self.save()

    def drop_signal_blocks(self) -> None:
        """A SIGNAL close means the setup ended. The next LONG or SHORT may open again."""
        with self.lock:
            blocks = self.state.setdefault("reentry_block", {})
            kept = {symbol: block for symbol, block in blocks.items() if block.get("why") != "SIGNAL"}
            if kept != blocks:
                self.state["reentry_block"] = kept
                self.save()

    def _block_reentry(self, pos: dict, why: str) -> None:
        if why == "SIGNAL":
            return
        blocks = self.state.setdefault("reentry_block", {})
        blocks[pos["symbol"]] = {
            "side": pos.get("side"),
            "closed_at": int(time.time()),
            "why": why,
        }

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
            "rr_target": 1.0,
        }
