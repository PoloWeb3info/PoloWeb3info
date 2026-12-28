"""Live Binance USDT-M execution. Real orders only when keys are saved."""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
import uuid
from decimal import Decimal, ROUND_DOWN
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from trend_bot.ban_guard import check, note_limit, paused
from trend_bot.binance import REST
from trend_bot.orders import FILL_HARD_NOTIONAL, MIN_QUOTE, size_quantity
from trend_bot.safety import fill_still_open

FEE_RATE = 0.0004
MIN_TRADE_QUOTE_VOLUME = MIN_QUOTE


def _dec(value: float | str) -> Decimal:
    return Decimal(str(value))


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
        self._filters_at = 0.0
        self.filter_note = ""
        self._read_lock = threading.Lock()
        self._positions_cache: tuple[float, list[dict]] | None = None
        self._algo_cache: dict[str, tuple[float, list | None]] = {}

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

    def _request(self, method: str, path: str, params: dict | None = None, protect: bool = False) -> Any:
        check(protect)
        signed = self._sign(params or {})
        headers = {"X-MBX-APIKEY": self.api_key}
        url = REST + path
        if method == "GET":
            r = self._client.get(url, params=signed, headers=headers)
        elif method == "DELETE":
            r = self._client.delete(url, params=signed, headers=headers)
        else:
            r = self._client.post(url, params=signed, headers=headers)
        if r.status_code in {418, 429}:
            note_limit(r.status_code, r.headers, r.text)
        if r.status_code >= 400:
            try:
                detail = r.json()
            except Exception:
                detail = {"msg": r.text}
            raise RuntimeError(detail.get("msg") or str(detail))
        return r.json()

    def account(self) -> dict:
        return self._request("GET", "/fapi/v2/account")

    def symbol_risk(self, symbol: str) -> dict:
        """Leverage and margin type for one coin, including a flat coin."""
        rows = self._request("GET", "/fapi/v2/positionRisk", {"symbol": symbol}, protect=True)
        if isinstance(rows, list) and rows:
            return rows[0]
        if isinstance(rows, dict):
            return rows
        return {}

    def positions(self) -> list[dict]:
        now = time.time()
        lock = getattr(self, "_read_lock", None)
        if lock is not None:
            with lock:
                hit = self._positions_cache
                if hit and now - hit[0] <= 1.0:
                    return [dict(row) for row in hit[1]]
        rows = self._request("GET", "/fapi/v2/positionRisk", protect=True)
        out = []
        for row in rows:
            amt = float(row.get("positionAmt") or 0)
            if abs(amt) < 1e-12:
                continue
            out.append(row)
        # Do not reuse an empty read. A fill can arrive just after it.
        if lock is not None and out:
            with lock:
                self._positions_cache = (time.time(), out)
        return [dict(row) for row in out]

    def _forget_reads(self, symbol: str = "") -> None:
        lock = getattr(self, "_read_lock", None)
        if lock is None:
            return
        with lock:
            self._positions_cache = None
            if symbol:
                self._algo_cache.pop(symbol, None)
            else:
                self._algo_cache.clear()

    def set_leverage(self, symbol: str, leverage: int) -> dict:
        reply = self._request("POST", "/fapi/v1/leverage", {"symbol": symbol, "leverage": int(leverage)})
        return reply if isinstance(reply, dict) else {}

    def set_isolated(self, symbol: str) -> None:
        try:
            self._request("POST", "/fapi/v1/marginType", {"symbol": symbol, "marginType": "ISOLATED"})
        except RuntimeError as exc:
            if "No need to change" not in str(exc) and "margin type" not in str(exc).lower():
                raise

    def filters(self, symbol: str) -> dict:
        self.refresh_filters()
        return self._filters.get(symbol) or {"step": "0.001", "tick": "0.01", "min_qty": 0.0, "min_notional": 5.0}

    def refresh_filters(self) -> str:
        """Load exchange filters. A failed or stale read keeps the last good filters."""
        now = time.time()
        fresh = bool(self._filters) and now - float(getattr(self, "_filters_at", 0) or 0) <= 3600
        if fresh:
            self.filter_note = ""
            return "ok"
        try:
            check()
            response = httpx.get(REST + "/fapi/v1/exchangeInfo", timeout=12)
            if response.status_code in {418, 429}:
                note_limit(response.status_code, response.headers, response.text)
                raise RuntimeError(response.text)
            info = response.json()
        except Exception:
            if self._filters:
                self.filter_note = "stale"
                return "stale"
            self.filter_note = "missing"
            return "missing"
        loaded = {}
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
            loaded[str(row.get("symbol"))] = item
        if not loaded:
            if self._filters:
                self.filter_note = "stale"
                return "stale"
            self.filter_note = "missing"
            return "missing"
        self._filters = loaded
        self._filters_at = now
        self.filter_note = ""
        return "ok"

    def known_filters(self, symbol: str) -> dict | None:
        """Filters for one coin. None means there is no good read, so do not guess."""
        status = self.refresh_filters()
        row = self._filters.get(symbol)
        if row is None:
            return None
        if status == "missing":
            return None
        return row

    def market_order(self, symbol: str, side: str, quantity: str, reduce_only: bool = False, client_order_id: str | None = None) -> dict:
        params = {
            "symbol": symbol,
            "side": side,
            "type": "MARKET",
            "quantity": quantity,
        }
        if reduce_only:
            params["reduceOnly"] = "true"
        if client_order_id:
            params["newClientOrderId"] = str(client_order_id)
        # ACK returns executedQty 0. RESULT returns the market fill.
        params["newOrderRespType"] = "RESULT"
        # A read from before this order must not hide the fill, including when the reply is lost.
        self._forget_reads(symbol)
        try:
            return self._request("POST", "/fapi/v1/order", params, protect=reduce_only)
        finally:
            self._forget_reads(symbol)

    def query_order(self, symbol: str, order_id: int) -> dict:
        return self._request("GET", "/fapi/v1/order", {"symbol": symbol, "orderId": int(order_id)}, protect=True)

    def query_client_order(self, symbol: str, client_order_id: str) -> dict:
        return self._request(
            "GET",
            "/fapi/v1/order",
            {"symbol": symbol, "origClientOrderId": str(client_order_id)},
            protect=True,
        )

    def all_orders(self, symbol: str) -> list:
        rows = self._request("GET", "/fapi/v1/allOrders", {"symbol": symbol, "limit": 20}, protect=True)
        return rows if isinstance(rows, list) else []

    def close_protect(self, symbol: str, side: str, stop: str, kind: str) -> dict:
        # Binance USD-M conditional SL/TP now live on the Algo Order API.
        # TP uses the last traded price so a mark spike alone cannot close it.
        # SL stays on mark price.
        working = "CONTRACT_PRICE" if kind == "TAKE_PROFIT_MARKET" else "MARK_PRICE"
        self._forget_reads(symbol)
        placed = self._request(
            "POST",
            "/fapi/v1/algoOrder",
            {
                "algoType": "CONDITIONAL",
                "symbol": symbol,
                "side": side,
                "type": kind,
                "triggerPrice": stop,
                "closePosition": "true",
                "workingType": working,
            },
            protect=kind in {"STOP_MARKET", "TAKE_PROFIT_MARKET"},
        )
        self._forget_reads(symbol)
        return placed

    def trade_fees(self, symbol: str, start_ms: int) -> float | None:
        try:
            rows = self._request(
                "GET",
                "/fapi/v1/userTrades",
                {"symbol": symbol, "startTime": start_ms, "limit": 100},
            )
        except Exception:
            return None
        if not isinstance(rows, list):
            return None
        total = 0.0
        for row in rows:
            if str(row.get("commissionAsset") or "USDT") != "USDT":
                return None
            total += abs(float(row.get("commission") or 0))
        return total

    def algo_orders(self, symbol: str):
        """Read protective orders. None means the read failed and callers must not cancel."""
        now = time.time()
        lock = getattr(self, "_read_lock", None)
        if lock is not None:
            with lock:
                hit = self._algo_cache.get(symbol)
                if hit and now - hit[0] <= 1.0:
                    return None if hit[1] is None else [dict(row) for row in hit[1]]
        try:
            data = self._request("GET", "/fapi/v1/openAlgoOrders", {"symbol": symbol}, protect=True)
        except RuntimeError:
            return None
        rows = None
        if isinstance(data, list):
            rows = data
        elif isinstance(data, dict):
            found = data.get("orders") or data.get("data")
            rows = found if isinstance(found, list) else None
        if rows is None:
            return None
        if lock is not None:
            with lock:
                self._algo_cache[symbol] = (time.time(), rows)
        return [dict(row) for row in rows]

    def cancel_all(self, symbol: str) -> None:
        try:
            self._request("DELETE", "/fapi/v1/allOpenOrders", {"symbol": symbol}, protect=True)
        except Exception:
            pass
        try:
            self._request("DELETE", "/fapi/v1/algoOpenOrders", {"symbol": symbol}, protect=True)
        except Exception:
            pass
        self._forget_reads(symbol)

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
        self._lev_cap: dict[str, tuple[int, float]] = {}
        self.max_open = max_open
        self.daily_loss_limit = False
        self.exits_path = path.parent / "trade_exits.json"
        self.lock = threading.Lock()
        self.client: BinanceSigned | None = None
        self.order_lock = threading.Lock()
        self.shutting_down = False
        self._sending: set[str] = set()
        self.last_error = ""
        self.wallet = 0.0
        self.available = 0.0
        self.entry_trigger = 0.0
        self._pause_read_at = 0.0
        self._entry_positions: list[dict] | None = None
        self._missing_watch: dict[str, dict] = {}
        self._unsure: set[str] = set()
        self.state = {"open": [], "closed": [], "day_start_equity": 0.0, "day_key": time.strftime("%Y-%m-%d")}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                self.state.update(json.loads(self.path.read_text(encoding="utf-8")))
            except Exception:
                pass
        # Old pending setups must not fire. Open trades and closed history stay.
        if self.state.get("pending_setups"):
            self.state["pending_setups"] = {}
            self.save()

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
        self.sync()
        return acct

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
        self._recheck_pending()
        if paused():
            with self.lock:
                has_open = bool(self.state.get("open"))
                pending = bool(self.state.get("pending_entries"))
            if not has_open and not pending:
                return
            now = time.time()
            if not pending and now - self._pause_read_at < 30:
                return
            self._pause_read_at = now
            live_rows = {str(r.get("symbol")): r for r in self.client.positions()}
            if pending:
                known = {p["symbol"] for p in self.state.get("open") or []}
                unmanaged = [sym for sym in live_rows if sym not in known]
                if unmanaged:
                    self._adopt_unmanaged(live_rows, unmanaged)
            with self.lock:
                still = []
                for pos in self.state["open"]:
                    row = live_rows.get(pos["symbol"])
                    same = self._still_same_trade(pos, row) if row else True
                    if same is False:
                        continue
                    still.append(pos)
                    if not row or same is None:
                        continue
                    pos["mark"] = float(row.get("markPrice") or pos.get("mark") or pos["entry"])
                    pos["qty"] = abs(float(row.get("positionAmt") or 0))
                self.state["open"] = still
                self.save()
            self._repair_protections()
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
                    self._remember_closed(still_closed)
                    continue
                amt = float(row.get("positionAmt") or 0)
                same = self._still_same_trade(pos, row)
                if same is False:
                    self.last_error = f"{pos['symbol']}: saved trade no longer matches the exchange position, left alone"
                    continue
                if same is None:
                    self.last_error = f"{pos['symbol']}: order read failed, size change checked again on the next sync"
                    still.append(pos)
                    continue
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
                if int(lev) == 5:
                    pos["margin"] = 6.0
                elif int(lev) == 10:
                    pos["margin"] = 3.0
                else:
                    pos["margin"] = (notional / lev) if lev else float(pos.get("margin") or self.margin_usdt)
                still.append(pos)
            self.state["open"] = still
            self.state["closed"] = self.state["closed"][-400:]
            known = {p["symbol"] for p in still}
            unmanaged = [sym for sym in live_rows if sym not in known]
            self.save()
        if unmanaged:
            self._adopt_unmanaged(live_rows, unmanaged)
        self._adopt_pending_positions(live_rows)
        self._repair_protections()

    def _repair_protections(self) -> None:
        """A filled position must keep a stop. A missing target is retried, not replaced."""
        if not self.client:
            return
        reader = getattr(self.client, "algo_orders", None)
        with self.lock:
            opens = [dict(pos) for pos in self.state.get("open") or [] if pos.get("symbol") not in self._unsure]
        for pos in opens:
            symbol = str(pos.get("symbol") or "")
            close_side = "SELL" if pos.get("side") == "LONG" else "BUY"
            rows = reader(symbol) if reader else None
            if reader is None or rows is None:
                self.last_error = f"{symbol}: could not read protections, repair skipped"
                continue
            kinds = []
            for order in rows or []:
                kinds.append(str(order.get("orderType") or order.get("type") or ""))
            has_stop = any("STOP" in kind and "TAKE_PROFIT" not in kind for kind in kinds)
            has_take = any("TAKE_PROFIT" in kind for kind in kinds)
            if not has_stop:
                try:
                    self.client.close_protect(symbol, close_side, self._plain_price(symbol, pos.get("stop")), "STOP_MARKET")
                    has_stop = True
                except Exception as exc:
                    self.last_error = f"{symbol}: stop repair failed ({exc})"
                    try:
                        self.client.market_order(symbol, close_side, str(pos.get("qty")), reduce_only=True)
                    except Exception as close_exc:
                        self.last_error = f"{symbol}: stop repair failed and close failed ({exc}; {close_exc})"
                    continue
            if has_stop and not has_take:
                try:
                    take_s = self._plain_price(symbol, pos.get("take"))
                    self.client.close_protect(symbol, close_side, take_s, "TAKE_PROFIT_MARKET")
                    has_take = True
                except Exception as exc:
                    if self._target_already_passed(exc):
                        self._close_known(symbol, "TARGET")
                        continue
                    self.last_error = f"{symbol}: target retry failed, stop remains ({exc})"
            with self.lock:
                current = next((row for row in self.state.get("open") or [] if row.get("symbol") == symbol), None)
                if not current:
                    continue
                if has_stop:
                    current.pop("stop_missing", None)
                if has_take:
                    current.pop("take_missing", None)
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
                if not row or not self._still_same_trade(pos, row):
                    return False
                exchange_entry = float(row.get("entryPrice") or 0)
                if exchange_entry > 0:
                    pos["entry"] = exchange_entry
                pos["mark"] = float(row.get("markPrice") or pos.get("mark") or pos["entry"])
                pos["qty"] = abs(float(row.get("positionAmt") or 0))
                pos["unrealized"] = float(row.get("unRealizedProfit") or 0)
        return True

    def open_signal(self, coin: str, side: str, entry: float, stop: float, take: float, quote_volume: float = 0) -> dict | None:
        """Open one trade from coin, side, entry, stop, and target. The live loop does not call this."""
        if self.shutting_down:
            self.last_error = f"{coin}: shutdown, no new entry"
            return None
        if not self.order_lock.acquire(blocking=False):
            self.last_error = f"{coin}: another entry is already being sent"
            return None
        try:
            return self._open_signal(coin, side, entry, stop, take, quote_volume)
        finally:
            self._sending.discard(str(coin or "").upper())
            self.order_lock.release()

    def _clear_leverage_refusal(self, exc: Exception) -> int | None:
        """The refused leverage cap, only when Binance clearly named a leverage limit."""
        text = str(exc).lower()
        if any(word in text for word in ("timeout", "timed out", "429", "418", "rate limit", "-1003", "banned")):
            return None
        if "cannot exceed" not in text and "max leverage" not in text and "not valid" not in text and "restricted from using leverage" not in text:
            return None
        digits = ""
        for ch in text:
            if ch.isdigit():
                digits += ch
            elif digits:
                break
        return int(digits) if digits else 0

    def _choose_leverage(self, symbol: str) -> tuple[int, float] | None:
        """Try 10x. Fall back to 5x only after a clear leverage refusal. Confirm the reply."""
        remembered = self._lev_cap.get(symbol)
        if remembered and remembered[1] > time.time() and remembered[0] < 10:
            return self._confirm_leverage(symbol, remembered[0])
        try:
            self.client.set_isolated(symbol)
            reply = self.client.set_leverage(symbol, 10)
        except Exception as exc:
            cap = self._clear_leverage_refusal(exc)
            if cap is None:
                self.last_error = f"{symbol}: {exc}"
                return None
            if cap and cap < 5:
                self.last_error = f"{symbol}: max leverage {cap}x"
                return None
            self._lev_cap[symbol] = (5, time.time() + 30 * 60)
            return self._confirm_leverage(symbol, 5)
        got = int(float((reply or {}).get("leverage") or 0))
        if got and got != 10:
            self.last_error = f"{symbol}: max leverage {got}x"
            return None
        if not got:
            risk = self.client.symbol_risk(symbol) if hasattr(self.client, "symbol_risk") else {}
            got = int(float(risk.get("leverage") or 0))
        if got != 10:
            self.last_error = f"{symbol}: isolated margin and 10x were not confirmed"
            return None
        self._lev_cap.pop(symbol, None)
        return 10, 3.0

    def _confirm_leverage(self, symbol: str, leverage: int) -> tuple[int, float] | None:
        try:
            self.client.set_isolated(symbol)
            reply = self.client.set_leverage(symbol, leverage)
        except Exception as exc:
            cap = self._clear_leverage_refusal(exc)
            if cap is None:
                self.last_error = f"{symbol}: {exc}"
                return None
            shown = cap or leverage
            self.last_error = f"{symbol}: max leverage {shown}x"
            return None
        got = int(float((reply or {}).get("leverage") or 0))
        if not got:
            risk = self.client.symbol_risk(symbol) if hasattr(self.client, "symbol_risk") else {}
            got = int(float(risk.get("leverage") or 0))
        if got != leverage:
            self.last_error = f"{symbol}: max leverage {got or leverage}x"
            return None
        margin = 6.0 if leverage == 5 else 3.0
        return leverage, margin

    def _open_signal(self, coin: str, side: str, entry: float, stop: float, take: float, quote_volume: float) -> dict | None:
        symbol = str(coin or "").upper()
        side = str(side or "").upper()
        entry = float(entry or 0)
        stop = float(stop or 0)
        take = float(take or 0)
        if side not in {"LONG", "SHORT"} or not symbol:
            self.last_error = "Signal needs a coin and LONG or SHORT"
            return None
        if not self.client:
            self.last_error = "Add Binance API key and secret first"
            return None
        self.sync()
        self._entry_positions = self._read_positions()
        with self.lock:
            if any(p["symbol"] == symbol for p in self.state["open"]):
                return None
            if self._slots_used() >= self.max_open:
                self.last_error = "Max open trades reached"
                return None
            start = float(self.state.get("day_start_equity") or self.wallet or 0)
            if self.daily_loss_limit and start > 0 and (start - self.wallet) / start * 100 >= 2.0:
                self.last_error = "Daily loss limit reached"
                return None
        if entry <= 0 or self.wallet <= 0:
            self.last_error = f"{symbol}: entry is required"
            return None
        preview = self._known_filters(symbol)
        if not preview:
            self.last_error = f"{symbol}: exchange filters unavailable"
            return None
        preview_qty = size_quantity(
            entry,
            float(preview["step"]),
            float(preview["min_qty"]),
            float(preview["min_notional"]),
        )
        if preview_qty > 0:
            from trend_bot.signal_trade import dollar_exits, exit_dollars

            stop_usd, take_usd = exit_dollars(self.exits_path)
            stop_s, take_s = dollar_exits(side, entry, preview_qty, preview["tick"], stop_usd, take_usd)
            stop, take = float(stop_s), float(take_s)
        if stop <= 0 or take <= 0:
            self.last_error = f"{symbol}: entry, stop, and target are required"
            return None
        if not fill_still_open(side, entry, stop, take):
            self.last_error = f"{symbol}: entry is already through the stop or target"
            return None
        if self.available < self.margin_usdt:
            self.last_error = f"Available balance below ${self.margin_usdt:.2f} margin"
            return None
        if float(quote_volume or 0) < MIN_TRADE_QUOTE_VOLUME:
            self.last_error = f"{symbol}: 24h volume below 10M, trade skipped"
            return None
        if self._entry_positions is None:
            self.last_error = f"{symbol}: position read failed, entry cancelled"
            return None
        leftover = [r for r in self._entry_positions if r.get("symbol") == symbol]
        if leftover:
            self.last_error = f"{symbol}: exchange already has this position"
            return None
        if self._slots_used() >= self.max_open:
            self.last_error = "Max open trades reached"
            return None
        filters = self._known_filters(symbol)
        if not filters:
            self.last_error = f"{symbol}: exchange filters unavailable"
            return None
        qty = size_quantity(
            entry,
            float(filters["step"]),
            float(filters["min_qty"]),
            float(filters["min_notional"]),
        )
        if qty <= 0:
            self.last_error = f"{symbol}: size skipped, $30 cap or exchange minimum"
            return None
        qty_s = _floor_step(qty, filters["step"])
        if float(qty_s) * entry > 30:
            self.last_error = f"{symbol}: notional above $30"
            return None
        order_side = "BUY" if side == "LONG" else "SELL"
        close_side = "SELL" if side == "LONG" else "BUY"
        blocked = self._send_blocked(symbol, side)
        if blocked:
            self.last_error = blocked
            return None
        chosen = self._choose_leverage(symbol)
        if not chosen:
            return None
        trade_lev, margin_needed = chosen
        self._trade_leverage = trade_lev
        if self.available < margin_needed:
            self.last_error = f"Available balance below ${margin_needed:.2f} margin"
            return None
        try:
            risk = self.client.symbol_risk(symbol) if hasattr(self.client, "symbol_risk") else {}
            margin = str(risk.get("marginType") or "").lower()
            leverage = int(float(risk.get("leverage") or 0))
            if margin != "isolated" or leverage != int(trade_lev):
                self.last_error = f"{symbol}: isolated margin and {int(trade_lev)}x were not confirmed"
                return None
            opened_ms = int(time.time() * 1000) - 5_000
            client_id = self._new_client_id()
            self._remember_pending(symbol, client_id, side, qty_s)
            self._sending.add(symbol)
            filled = None
            send_error = None
            try:
                filled = self.client.market_order(symbol, order_side, qty_s, client_order_id=client_id)
            except Exception as exc:
                send_error = exc
            filled = self._fill_or_query(symbol, filled or {}, client_id)
            if float((filled or {}).get("executedQty") or 0) <= 0 and send_error:
                filled = self._fill_from_position(symbol) or filled
            filled_qty = float((filled or {}).get("executedQty") or 0)
            if filled_qty <= 0:
                if send_error and not self._entry_known_missing(symbol, client_id):
                    self.last_error = f"{symbol}: entry status unknown ({send_error})"
                    return None
                if self._entry_known_missing(symbol, client_id):
                    self._mark_pending_missing(symbol)
                    self.last_error = f"{symbol}: market order did not fill" + (f" ({send_error})" if send_error else "")
                    return None
                self._clear_pending(symbol)
                self.last_error = f"{symbol}: market order did not fill" + (f" ({send_error})" if send_error else "")
                return None
            qty_s = _floor_step(filled_qty, filters["step"])
            fill_px = float(filled.get("avgPrice") or 0)
            if fill_px <= 0:
                executed = float(filled.get("executedQty") or 0)
                quote = float(filled.get("cumQuote") or 0)
                if executed > 0 and quote > 0:
                    fill_px = quote / executed
            seen = self._read_positions()
            position_qty = self._position_qty_from(symbol, seen or [])
            if seen is None:
                self.last_error = f"{symbol}: position read failed after the fill"
            elif position_qty > 0:
                filled_qty = position_qty
                qty_s = _floor_step(filled_qty, filters["step"])
            if float(qty_s) <= 0 or fill_px <= 0:
                self._flatten_fill(symbol, close_side, qty_s or format(filled_qty, "f"), "fill price missing")
                return None
            from trend_bot.signal_trade import dollar_exits, exit_dollars

            stop_usd, take_usd = exit_dollars(self.exits_path)
            stop_s, take_s = dollar_exits(side, fill_px, float(qty_s), filters["tick"], stop_usd, take_usd)
            if not fill_still_open(side, fill_px, float(stop_s), float(take_s)):
                self._flatten_fill(symbol, close_side, qty_s, "fill already through the stop or target")
                return None
            if float(qty_s) * fill_px > FILL_HARD_NOTIONAL:
                self._flatten_until_done(symbol, close_side, qty_s, stop_s)
                if self._position_qty(symbol) == 0:
                    self._clear_pending(symbol)
                self.last_error = f"{symbol}: fill notional above ${FILL_HARD_NOTIONAL:.2f}"
                return None
            risk_usdt = abs(fill_px - float(stop_s)) * float(qty_s)
            take_missing = False
            try:
                self._place_stop(symbol, close_side, stop_s)
            except Exception as exc:
                try:
                    self.client.cancel_all(symbol)
                except Exception:
                    pass
                closed = self._flatten_until_done(symbol, close_side, qty_s, stop_s)
                if closed:
                    self.last_error = f"{symbol}: stop failed, position closed ({exc})"
                    self._clear_pending(symbol)
                    return None
                if self._has_stop(symbol, close_side):
                    self.last_error = f"{symbol}: stop failed, remaining position protected ({exc})"
                else:
                    pos = self._open_record(symbol, side, fill_px, stop_s, take_s, qty_s, margin_needed, risk_usdt)
                    pos["stop_missing"] = True
                    pos["client_order_id"] = client_id
                    with self.lock:
                        self.state["open"].append(pos)
                        self.save()
                    self.last_error = f"{symbol}: stop failed and close failed ({exc})"
                    return pos
            try:
                self.client.close_protect(symbol, close_side, take_s, "TAKE_PROFIT_MARKET")
            except Exception as exc:
                if self._target_already_passed(exc):
                    self._flatten_until_done(symbol, close_side, qty_s, stop_s)
                    self._clear_pending(symbol)
                    self.last_error = f"{symbol}: price already through the target, closed"
                    return None
                take_missing = True
                self.last_error = f"{symbol}: target order failed, stop remains ({exc})"
        except Exception as exc:
            self.last_error = f"{symbol}: {exc}"
            self._adopt_after_entry_error(symbol)
            return None
        pos = self._open_record(symbol, side, fill_px, stop_s, take_s, qty_s, margin_needed, risk_usdt)
        pos["client_order_id"] = client_id
        if take_missing:
            pos["take_missing"] = True
        with self.lock:
            if not any(row.get("symbol") == symbol for row in self.state["open"]):
                self.state["open"].append(pos)
            self.save()
        self._clear_pending(symbol)
        return pos

    def _fill_or_query(self, symbol: str, filled: dict, client_id: str | None = None) -> dict:
        """Read until the order is final. A partial lookup must not size the stop."""
        order_id = (filled or {}).get("orderId")
        last = filled or {}
        for _ in range(8):
            status = str(last.get("status") or "")
            qty = float(last.get("executedQty") or 0)
            price = float(last.get("avgPrice") or 0)
            if status in {"FILLED", "CANCELED", "REJECTED", "EXPIRED"} and (qty <= 0 or price > 0 or status != "FILLED"):
                if status == "FILLED" and qty > 0 and price > 0:
                    return last
                if status in {"CANCELED", "REJECTED", "EXPIRED"}:
                    return last
            if status == "FILLED" and qty > 0 and price <= 0:
                quote = float(last.get("cumQuote") or 0)
                if quote > 0:
                    last = dict(last)
                    last["avgPrice"] = str(quote / qty)
                    return last
            queried = self._query_entry(symbol, order_id, client_id)
            if isinstance(queried, dict):
                last = queried
                order_id = queried.get("orderId") or order_id
                if str(queried.get("status") or "") == "FILLED":
                    continue
                if str(queried.get("status") or "") in {"CANCELED", "REJECTED", "EXPIRED"}:
                    return queried
            else:
                break
            time.sleep(0.05)
        seen = self._read_positions()
        if seen is None:
            return filled or {}
        rows = [row for row in seen if row.get("symbol") == symbol]
        if rows:
            amt = abs(float(rows[0].get("positionAmt") or 0))
            entry = float(rows[0].get("entryPrice") or 0)
            if amt > 0 and entry > 0 and str(last.get("status") or "") in {"", "FILLED"}:
                return {"executedQty": str(amt), "avgPrice": str(entry), "orderId": order_id, "status": "FILLED"}
        return last

    def recover_unmanaged(self) -> None:
        """A restart must not leave an exchange position without a stop."""
        if not self.client:
            return
        self.sync()

    def _flatten_fill(self, symbol: str, close_side: str, qty_s: str, why: str) -> None:
        self._flatten_until_done(symbol, close_side, qty_s, "")
        self.last_error = f"{symbol}: {why}"

    def _new_client_id(self) -> str:
        return "tb" + uuid.uuid4().hex[:16]

    def _remember_pending(self, symbol: str, client_id: str, side: str, qty_s: str) -> None:
        with self.lock:
            pending = dict(self.state.get("pending_entries") or {})
            pending[symbol] = {"id": client_id, "side": side, "qty": qty_s, "at": time.time()}
            self.state["pending_entries"] = pending
            self.save()

    def _mark_pending_missing(self, symbol: str) -> None:
        with self.lock:
            pending = dict(self.state.get("pending_entries") or {})
            row = dict(pending.get(symbol) or {})
            if not row:
                return
            row["missing_at"] = time.time()
            pending[symbol] = row
            self.state["pending_entries"] = pending
            self.save()

    def _clear_pending(self, symbol: str) -> None:
        with self.lock:
            pending = dict(self.state.get("pending_entries") or {})
            if symbol in pending:
                pending.pop(symbol, None)
                self.state["pending_entries"] = pending
                self.save()

    def _entry_known_missing(self, symbol: str, client_id: str) -> bool:
        reader = getattr(self.client, "query_client_order", None)
        if not reader:
            return False
        try:
            row = reader(symbol, client_id)
        except Exception as exc:
            return "does not exist" in str(exc).lower()
        if not isinstance(row, dict):
            return False
        status = str(row.get("status") or "")
        filled = float(row.get("executedQty") or 0)
        return filled <= 0 and status in {"CANCELED", "REJECTED", "EXPIRED", ""}

    def _fill_from_position(self, symbol: str) -> dict | None:
        try:
            rows = [row for row in self.client.positions() if row.get("symbol") == symbol]
        except Exception:
            return None
        if not rows:
            return None
        amt = abs(float(rows[0].get("positionAmt") or 0))
        entry = float(rows[0].get("entryPrice") or 0)
        if amt <= 0 or entry <= 0:
            return None
        return {"executedQty": str(amt), "avgPrice": str(entry)}

    def _slots_used(self) -> int:
        book_n = len(self.state.get("open") or [])
        pending = self.state.get("pending_entries") or {}
        exchange_n = 0
        symbols = set()
        if self.client:
            try:
                rows = self._entry_positions if self._entry_positions is not None else self._read_positions()
                if rows is None:
                    return self.max_open
                for row in rows:
                    symbols.add(str(row.get("symbol") or ""))
                exchange_n = len(symbols)
            except Exception:
                return self.max_open
        extra_pending = len([symbol for symbol in pending if symbol not in symbols])
        return max(book_n, exchange_n) + extra_pending

    def _has_stop(self, symbol: str, close_side: str) -> bool:
        reader = getattr(self.client, "algo_orders", None)
        if not reader:
            return False
        try:
            rows = reader(symbol)
        except Exception:
            return False
        if rows is None:
            return False
        for order in rows or []:
            kind = str(order.get("orderType") or order.get("type") or "")
            side = str(order.get("side") or "")
            if "STOP" in kind and "TAKE_PROFIT" not in kind and (not side or side == close_side):
                return True
        return False

    def _place_stop(self, symbol: str, close_side: str, stop_s: str) -> None:
        if self._has_stop(symbol, close_side):
            return
        try:
            self.client.close_protect(symbol, close_side, stop_s, "STOP_MARKET")
        except Exception:
            if self._has_stop(symbol, close_side):
                return
            raise

    def _position_qty(self, symbol: str) -> float:
        try:
            rows = [row for row in self.client.positions() if row.get("symbol") == symbol]
        except Exception:
            return -1.0
        if not rows:
            return 0.0
        return abs(float(rows[0].get("positionAmt") or 0))

    def _flatten_until_done(self, symbol: str, close_side: str, qty_s: str, stop_s: str) -> bool:
        """Close until Binance shows no position. If a remainder stays, put the stop back."""
        for _ in range(6):
            left = self._position_qty(symbol)
            if left == 0:
                return True
            if left < 0:
                time.sleep(0.05)
                continue
            filters = self._known_filters(symbol)
            if not filters:
                self.last_error = f"{symbol}: exchange filters unavailable, close skipped"
                return False
            close_qty = _floor_step(left, filters["step"]) or qty_s
            try:
                self.client.market_order(symbol, close_side, close_qty, reduce_only=True)
            except Exception:
                pass
            left = self._position_qty(symbol)
            if left == 0:
                return True
            if left > 0 and stop_s and not self._has_stop(symbol, close_side):
                try:
                    self._place_stop(symbol, close_side, stop_s)
                except Exception:
                    pass
        return self._position_qty(symbol) == 0

    def _ours(self, symbol: str, row: dict | None = None) -> bool:
        """Adopt only when the opening order has the bot id and the side and size match."""
        pending = (self.state.get("pending_entries") or {}).get(symbol) or {}
        client_id = str(pending.get("id") or "")
        if client_id.startswith("tb") and row is not None:
            amt = float(row.get("positionAmt") or 0)
            want = "LONG" if amt > 0 else "SHORT"
            pending_side = str(pending.get("side") or want)
            pending_qty = abs(float(pending.get("qty") or 0))
            if pending_side == want and pending_qty > 0 and abs(abs(amt) - pending_qty) <= max(pending_qty * 0.02, 1e-8):
                return True
        order = None
        if client_id:
            order = self._query_entry(symbol, None, client_id)
        if not isinstance(order, dict):
            order = self._opening_order(symbol)
        if not isinstance(order, dict):
            return False
        if not str(order.get("clientOrderId") or "").startswith("tb"):
            return False
        if row is None:
            return True
        amt = float(row.get("positionAmt") or 0)
        side = "BUY" if amt > 0 else "SELL"
        if str(order.get("side") or "") != side:
            return False
        filled = abs(float(order.get("executedQty") or 0))
        qty = abs(amt)
        if filled <= 0 or qty <= 0:
            return False
        return abs(filled - qty) <= max(qty * 0.02, 1e-8)

    def _same_size(self, pos: dict, row: dict) -> bool:
        amt = float(row.get("positionAmt") or 0)
        saved = abs(float(pos.get("qty") or 0))
        side = "LONG" if amt > 0 else "SHORT"
        return pos.get("side") == side and (saved <= 0 or abs(abs(amt) - saved) <= max(saved * 0.02, 1e-8))

    def _still_same_trade(self, pos: dict, row: dict) -> bool | None:
        """The rest of a part-closed bot trade is still the same trade. A new hand trade is not.

        None means the order read failed. The trade stays saved and untouched until a read works.
        """
        same = self._match_trade(pos, row)
        if same is None:
            self._unsure.add(pos["symbol"])
            fails = getattr(self, "_unsure_count", {})
            fails[pos["symbol"]] = int(fails.get(pos["symbol"]) or 0) + 1
            self._unsure_count = fails
            if fails[pos["symbol"]] > 1:
                self.last_error = f"{pos['symbol']}: order read still failing, trade kept until a read works"
        else:
            self._unsure.discard(pos["symbol"])
            if getattr(self, "_unsure_count", None):
                self._unsure_count.pop(pos["symbol"], None)
        return same

    def _match_trade(self, pos: dict, row: dict) -> bool | None:
        if self._same_size(pos, row):
            return True
        amt = float(row.get("positionAmt") or 0)
        saved = abs(float(pos.get("qty") or 0))
        side = "LONG" if amt > 0 else "SHORT"
        if pos.get("side") != side or abs(amt) <= 0:
            return False
        if abs(amt) > saved:
            return self._ours(pos["symbol"], row)
        order = self._opening_order(pos["symbol"])
        if not isinstance(order, dict):
            return None
        if str(order.get("side") or "") != ("BUY" if amt > 0 else "SELL"):
            return False
        return str(order.get("clientOrderId") or "").startswith("tb")

    def _opening_order(self, symbol: str) -> dict | None:
        reader = getattr(self.client, "all_orders", None)
        if not reader:
            return None
        try:
            rows = reader(symbol)
        except Exception:
            return None
        opening = []
        for row in rows or []:
            if str(row.get("reduceOnly") or "").lower() == "true" or row.get("closePosition") in {True, "true", "TRUE"}:
                continue
            if float(row.get("executedQty") or 0) <= 0:
                continue
            opening.append(row)
        if not opening:
            return None
        return opening[-1]

    def _adopt_unmanaged(self, live_rows: dict, unmanaged: list[str]) -> None:
        reported = []
        for symbol in unmanaged:
            if symbol in self._sending:
                continue
            row = live_rows.get(symbol) or {}
            self._adopt_one(symbol, row, reported)
        if reported:
            self.last_error = "Hand position left alone: " + ", ".join(sorted(reported))

    def _adopt_after_entry_error(self, symbol: str) -> None:
        if not self.client:
            return
        try:
            rows = {str(row.get("symbol")): row for row in self.client.positions()}
        except Exception:
            return
        if symbol in rows and not any(pos.get("symbol") == symbol for pos in self.state.get("open") or []):
            self._adopt_one(symbol, rows[symbol], [])

    def _adopt_one(self, symbol: str, row: dict, reported: list[str]) -> None:
        amt = float(row.get("positionAmt") or 0)
        qty = abs(amt)
        entry = float(row.get("entryPrice") or 0)
        if qty <= 0 or entry <= 0:
            return
        side = "LONG" if amt > 0 else "SHORT"
        close_side = "SELL" if side == "LONG" else "BUY"
        ours = self._ours(symbol, row)
        has_stop = self._has_stop(symbol, close_side)
        if not ours:
            reported.append(symbol)
            return
        filters = None
        known = getattr(self.client, "known_filters", None)
        if known:
            filters = known(symbol)
        if not filters:
            self.last_error = f"{symbol}: exchange filters unavailable, stop not guessed"
            return
        from trend_bot.signal_trade import dollar_exits, exit_dollars

        stop_usd, take_usd = exit_dollars(self.exits_path)
        stop_s, take_s = dollar_exits(side, entry, qty, filters["tick"], stop_usd, take_usd)
        if not has_stop:
            try:
                self._place_stop(symbol, close_side, stop_s)
                has_stop = True
            except Exception as exc:
                closed = self._flatten_until_done(symbol, close_side, _floor_step(qty, filters["step"]), stop_s)
                self.last_error = f"{symbol}: unmanaged stop failed ({exc})"
                if closed or not self._has_stop(symbol, close_side):
                    return
        if has_stop and not self._has_stop(symbol, "BUY" if close_side == "SELL" else "SELL"):
            try:
                kinds = []
                reader = getattr(self.client, "algo_orders", None)
                for order in (reader(symbol) if reader else []) or []:
                    kinds.append(str(order.get("orderType") or order.get("type") or ""))
                if not any("TAKE_PROFIT" in kind for kind in kinds):
                    self.client.close_protect(symbol, close_side, take_s, "TAKE_PROFIT_MARKET")
            except Exception as exc:
                self.last_error = f"{symbol}: target missing after adopt ({exc})"
        lev = float(row.get("leverage") or self.leverage or 10)
        margin = 6.0 if int(lev) == 5 else float(self.margin_usdt)
        self._trade_leverage = lev
        pos = self._open_record(symbol, side, entry, stop_s, take_s, _floor_step(qty, filters["step"]), margin, abs(entry - float(stop_s)) * qty)
        pending = (self.state.get("pending_entries") or {}).get(symbol) or {}
        opened = self._opening_order(symbol)
        if pending.get("id"):
            pos["client_order_id"] = pending.get("id")
        elif isinstance(opened, dict) and str(opened.get("clientOrderId") or "").startswith("tb"):
            pos["client_order_id"] = opened.get("clientOrderId")
        with self.lock:
            if not any(item.get("symbol") == symbol for item in self.state["open"]):
                self.state["open"].append(pos)
            self.save()
        self._clear_pending(symbol)

    def _known_filters(self, symbol: str) -> dict | None:
        reader = getattr(self.client, "known_filters", None) if self.client else None
        if not reader:
            return None
        try:
            row = reader(symbol)
        except Exception:
            return None
        return row if isinstance(row, dict) else None

    def _read_positions(self) -> list[dict] | None:
        """None means the read failed. An empty list means Binance showed no position."""
        if not self.client:
            return None
        try:
            rows = self.client.positions()
        except Exception:
            return None
        return rows if isinstance(rows, list) else None

    def _position_qty_from(self, symbol: str, rows: list[dict]) -> float:
        for row in rows:
            if row.get("symbol") == symbol:
                return abs(float(row.get("positionAmt") or 0))
        return 0.0

    def _query_entry_known(self, symbol: str, client_id: str) -> tuple[dict | None, bool]:
        """Return (order or None, True) when Binance answered. False means the lookup failed."""
        reader = getattr(self.client, "query_client_order", None)
        if not reader:
            return None, False
        try:
            row = reader(symbol, client_id)
        except Exception as exc:
            if "does not exist" in str(exc).lower():
                return None, True
            return None, False
        return (row if isinstance(row, dict) else None), True

    def _query_entry(self, symbol: str, order_id, client_id: str | None) -> dict | None:
        if order_id and getattr(self.client, "query_order", None):
            try:
                row = self.client.query_order(symbol, int(order_id))
                if isinstance(row, dict):
                    return row
            except Exception:
                pass
        if client_id and getattr(self.client, "query_client_order", None):
            try:
                row = self.client.query_client_order(symbol, client_id)
                if isinstance(row, dict):
                    return row
            except Exception as exc:
                if "does not exist" in str(exc).lower():
                    return None
        return None

    def _send_blocked(self, symbol: str, side: str) -> str:
        """Live, side, and signal age, checked again just before the order is sent."""
        from trend_bot.signal_trade import TRADE_WINDOW_SEC, side_trade_on, trade_switch_on

        parent = self.path.parent
        switch = parent / "trade_switch.json"
        sides = parent / "trade_sides.json"
        if switch.exists() and not trade_switch_on(switch):
            return f"{symbol}: master switch off"
        if sides.exists() and not side_trade_on(sides, side):
            return f"{symbol}: {'SELL' if side == 'SHORT' else 'BUY'} trades off"
        trigger = float(self.entry_trigger or 0)
        if trigger and time.time() - trigger > TRADE_WINDOW_SEC:
            return f"{symbol}: signal missed, older than a few seconds"
        return ""

    def _watch_missing(self, symbol: str, row: dict) -> None:
        watched = dict(row or {})
        watched["until"] = time.time() + 60
        self._missing_watch[symbol] = watched

    def _recheck_pending(self) -> None:
        self._adopt_watched_fills()
        """A not-found order stays counted for about 60 seconds, then it is looked up again."""
        if not self.client:
            return
        pending = dict(self.state.get("pending_entries") or {})
        if not pending:
            return
        rows = self._read_positions()
        if rows is None:
            return
        live = {str(row.get("symbol")) for row in rows}
        now = time.time()
        for symbol, row in list(pending.items()):
            if symbol in live or symbol in self._sending:
                continue
            client_id = str((row or {}).get("id") or "")
            order, known = self._query_entry_known(symbol, client_id) if client_id else (None, False)
            if not known:
                continue
            filled = float((order or {}).get("executedQty") or 0) if isinstance(order, dict) else 0.0
            status = str((order or {}).get("status") or "") if isinstance(order, dict) else ""
            if filled > 0 and symbol not in live:
                # The fill happened and the position is already gone. The slot is free.
                self._clear_pending(symbol)
                self._missing_watch.pop(symbol, None)
                continue
            if filled > 0:
                continue
            if isinstance(order, dict) and (status in {"CANCELED", "REJECTED"} or status.startswith("EXPIRED")) and filled <= 0:
                self._clear_pending(symbol)
                continue
            missing_at = float((row or {}).get("missing_at") or 0)
            if order is None and missing_at <= 0:
                self._mark_pending_missing(symbol)
                missing_at = time.time()
            # A missing order can still fill. Hold the slot for the full 60 seconds.
            if order is None and symbol not in live and missing_at and now - missing_at >= 60:
                self._clear_pending(symbol)

    def _adopt_watched_fills(self) -> None:
        if not self.client or not self._missing_watch:
            return
        now = time.time()
        rows = self._read_positions()
        if rows is None:
            return
        live_rows = {str(row.get("symbol")): row for row in rows}
        known = {pos.get("symbol") for pos in self.state.get("open") or []}
        for symbol, row in list(self._missing_watch.items()):
            if now > float(row.get("until") or 0):
                self._missing_watch.pop(symbol, None)
                continue
            if symbol in live_rows and symbol not in known and symbol not in self._sending:
                pending = dict(self.state.get("pending_entries") or {})
                pending[symbol] = row
                self.state["pending_entries"] = pending
                self._adopt_one(symbol, live_rows[symbol], [])
                self._missing_watch.pop(symbol, None)

    def _adopt_pending_positions(self, live_rows: dict) -> None:
        pending = self.state.get("pending_entries") or {}
        known = {pos.get("symbol") for pos in self.state.get("open") or []}
        for symbol in list(pending):
            if symbol in live_rows and symbol not in known and symbol not in self._sending:
                self._adopt_one(symbol, live_rows[symbol], [])

    def _target_already_passed(self, exc: Exception) -> bool:
        text = str(exc).lower()
        return "immediately trigger" in text or "-2021" in text

    def _plain_price(self, symbol: str, price) -> str:
        known = None
        reader = getattr(self.client, "known_filters", None) if self.client else None
        if reader:
            known = reader(symbol)
        tick = str((known or {}).get("tick") or "")
        if tick:
            return _floor_step(float(price or 0), tick)
        text = format(float(price or 0), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text or "0"

    def _open_record(self, symbol, side, fill_px, stop_s, take_s, qty_s, margin_needed, risk_usdt) -> dict:
        return {
            "id": f"{symbol}-{int(time.time())}",
            "symbol": symbol,
            "side": side,
            "entry": fill_px,
            "stop": float(stop_s),
            "take": float(take_s),
            "qty": float(qty_s),
            "margin": round(margin_needed, 4),
            "leverage": float(getattr(self, "_trade_leverage", self.leverage) or self.leverage),
            "risk_usdt": risk_usdt,
            "opened_at": int(time.time()),
            "mark": fill_px,
            "live": True,
        }

    def trail_stop(self, symbol: str, trail_pct: float) -> None:
        """Move the stop only in the trade's favor. The target stays. Off when trail_pct is 0."""
        if trail_pct <= 0 or not self.client:
            return
        with self.lock:
            pos = next((p for p in self.state["open"] if p["symbol"] == symbol), None)
        if not pos:
            return
        mark = float(pos.get("mark") or 0)
        if mark <= 0:
            return
        filters = self._known_filters(symbol)
        if not filters:
            return
        if pos["side"] == "LONG":
            wanted = mark * (1.0 - trail_pct)
            if wanted <= float(pos["stop"]):
                return
        else:
            wanted = mark * (1.0 + trail_pct)
            if wanted >= float(pos["stop"]):
                return
        stop_s = _floor_step(wanted, filters["tick"])
        close_side = "SELL" if pos["side"] == "LONG" else "BUY"
        take_s = _floor_step(float(pos["take"]), filters["tick"])
        self.client.cancel_all(symbol)
        self.client.close_protect(symbol, close_side, stop_s, "STOP_MARKET")
        try:
            self.client.close_protect(symbol, close_side, take_s, "TAKE_PROFIT_MARKET")
        except Exception as exc:
            self.last_error = f"{symbol}: trail kept the stop, target retry later ({exc})"
        with self.lock:
            current = next((p for p in self.state["open"] if p["symbol"] == symbol), None)
            if current:
                current["stop"] = float(stop_s)
                self.save()

    def _close_known(self, symbol: str, why: str) -> dict | None:
        """Close a trade already in the book. Do not sync, so repair cannot call sync again."""
        if not self.client:
            return None
        with self.lock:
            pos = next((p for p in self.state["open"] if p["symbol"] == symbol), None)
        if not pos:
            return None
        filters = self._known_filters(symbol)
        if not filters:
            self.last_error = f"{symbol}: exchange filters unavailable, close skipped"
            return None
        close_side = "SELL" if pos["side"] == "LONG" else "BUY"
        self.client.cancel_all(symbol)
        self.client.market_order(symbol, close_side, _floor_step(float(pos["qty"]), filters["step"]), reduce_only=True)
        left = self._position_qty(symbol)
        if left != 0:
            self.last_error = f"{symbol}: close did not flatten the position"
            return None
        px = float(pos.get("mark") or pos["entry"])
        with self.lock:
            rec = self._close_locked(pos, px, why)
            self.state["open"] = [p for p in self.state["open"] if p["symbol"] != symbol]
            self._remember_closed(rec)
            self.save()
        return rec

    def close_symbol(self, symbol: str, why: str = "MANUAL") -> dict | None:
        if not self.client:
            return None
        self.sync()
        with self.lock:
            pos = next((p for p in self.state["open"] if p["symbol"] == symbol), None)
        if not pos:
            rows = [r for r in self.client.positions() if r.get("symbol") == symbol]
            if not rows:
                return None
            amt = abs(float(rows[0].get("positionAmt") or 0))
            side = "SELL" if float(rows[0].get("positionAmt") or 0) > 0 else "BUY"
            filters = self._known_filters(symbol)
            if not filters:
                self.last_error = f"{symbol}: exchange filters unavailable, close skipped"
                return None
            self.client.cancel_all(symbol)
            self.client.market_order(symbol, side, _floor_step(amt, filters["step"]), reduce_only=True)
            return {"symbol": symbol, "why": why}
        filters = self._known_filters(symbol)
        if not filters:
            self.last_error = f"{symbol}: exchange filters unavailable, close skipped"
            return None
        close_side = "SELL" if pos["side"] == "LONG" else "BUY"
        self.client.cancel_all(symbol)
        self.client.market_order(symbol, close_side, _floor_step(float(pos["qty"]), filters["step"]), reduce_only=True)
        leftover = [r for r in self.client.positions() if r.get("symbol") == symbol and abs(float(r.get("positionAmt") or 0)) > 0]
        if leftover:
            time.sleep(0.4)
            leftover = [r for r in self.client.positions() if r.get("symbol") == symbol and abs(float(r.get("positionAmt") or 0)) > 0]
        if leftover:
            left = abs(float(leftover[0].get("positionAmt") or 0))
            with self.lock:
                current = next((p for p in self.state["open"] if p["symbol"] == symbol), None)
                if current:
                    current["qty"] = left
                    self.save()
            self._repair_protections()
            self.last_error = f"{symbol}: close did not flatten the position"
            return None
        px = float(pos.get("mark") or pos["entry"])
        with self.lock:
            rec = self._close_locked(pos, px, why)
            self.state["open"] = [p for p in self.state["open"] if p["symbol"] != symbol]
            self._remember_closed(rec)
            self.save()
        return rec

    def _remember_closed(self, rec: dict) -> None:
        closed = self.state.setdefault("closed", [])
        trade_id = rec.get("id")
        if trade_id and any(row.get("id") == trade_id for row in closed):
            return
        closed.append(rec)
        self.state["closed"] = closed[-400:]

    def _unique_closed(self, rows: list[dict]) -> list[dict]:
        seen = set()
        unique = []
        for row in rows:
            trade_id = row.get("id")
            if trade_id:
                if trade_id in seen:
                    continue
                seen.add(trade_id)
            unique.append(row)
        return unique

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
        closed = self._unique_closed(list(self.state.get("closed") or []))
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
            closed = self._unique_closed(list(self.state["closed"]))[-50:]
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
        }
