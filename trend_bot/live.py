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

from trend_bot.ban_guard import check, note_limit, paused
from trend_bot.binance import REST
from trend_bot.safety import fill_still_open, levels_from_fill, price_in_zone

FEE_RATE = 0.0004
MIN_TRADE_QUOTE_VOLUME = 10_000_000


def public_pending_setups(pending: dict, signals: list | None = None, now: int | None = None) -> list[dict]:
    """Dashboard rows for pending entry zones. Pending setups are not open trades."""
    stamp = int(time.time() if now is None else now)
    by_symbol = {str(row.get("symbol") or ""): row for row in signals or []}
    rows = []
    for symbol, setup in (pending or {}).items():
        signal = by_symbol.get(str(symbol)) or {}
        zone_low = float(setup.get("zone_low") or 0)
        zone_high = float(setup.get("zone_high") or 0)
        expires_at = int(setup.get("expires_at") or 0)
        price = float(signal.get("price") or 0)
        scan_reason = str(signal.get("reason") or "")
        if expires_at and stamp >= expires_at:
            status = "EXPIRED"
            reason = "Pending setup expired."
        elif price > 0 and price_in_zone(price, zone_low, zone_high):
            status = "IN ZONE"
            reason = "Price is inside the entry zone. Waiting for the zone checks."
        else:
            status = "WAITING"
            reason = "Waiting for price to enter the entry zone."
        if scan_reason:
            reason = reason + " Scan: " + scan_reason
        rows.append({
            "symbol": str(setup.get("symbol") or symbol),
            "side": str(setup.get("side") or ""),
            "zone_low": zone_low,
            "zone_high": zone_high,
            "pattern": str(setup.get("pattern") or ""),
            "pattern_tf": str(setup.get("pattern_tf") or ""),
            "pattern_time": int(setup.get("pattern_time") or 0),
            "expires_at": expires_at,
            "price": price,
            "status": status,
            "reason": reason,
        })
    rows.sort(key=lambda row: (row["expires_at"], row["symbol"]))
    return rows


def chart_pending_setup(pending: dict, symbol: str, signal: dict | None = None, now: int | None = None) -> dict | None:
    """Exact pending zone for one chart. Display only; this does not arm or cancel a setup."""
    setup = (pending or {}).get(symbol)
    if not setup:
        return None
    rows = public_pending_setups({symbol: setup}, [signal] if signal else [], now=now)
    if not rows:
        return None
    row = dict(rows[0])
    row["support"] = float(setup.get("support") or 0)
    row["resistance"] = float(setup.get("resistance") or 0)
    return row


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
        self._filters_at = 0.0
        self.filter_note = ""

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

    def positions(self) -> list[dict]:
        rows = self._request("GET", "/fapi/v2/positionRisk", protect=True)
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

    def limit_ioc(self, symbol: str, side: str, quantity: str, price: str) -> dict:
        # Default ACK can return executedQty 0 before an IOC fill is visible.
        # RESULT returns the final FILLED or EXPIRED status for a LIMIT IOC.
        placed = self._request(
            "POST",
            "/fapi/v1/order",
            {
                "symbol": symbol,
                "side": side,
                "type": "LIMIT",
                "timeInForce": "IOC",
                "quantity": quantity,
                "price": price,
                "newOrderRespType": "RESULT",
            },
        )
        if float(placed.get("executedQty") or 0) > 0 and float(placed.get("avgPrice") or 0) > 0:
            return placed
        order_id = placed.get("orderId")
        if not order_id:
            return placed
        resolved = placed
        for _ in range(3):
            time.sleep(0.15)
            resolved = self._request(
                "GET",
                "/fapi/v1/order",
                {"symbol": symbol, "orderId": order_id},
            )
            status = str(resolved.get("status") or "")
            if float(resolved.get("executedQty") or 0) > 0 or status in {"FILLED", "EXPIRED", "CANCELED", "REJECTED"}:
                return resolved
        return resolved

    def market_order(self, symbol: str, side: str, quantity: str, reduce_only: bool = False) -> dict:
        params = {
            "symbol": symbol,
            "side": side,
            "type": "MARKET",
            "quantity": quantity,
        }
        if reduce_only:
            params["reduceOnly"] = "true"
        return self._request("POST", "/fapi/v1/order", params, protect=reduce_only)

    def close_protect(self, symbol: str, side: str, stop: str, kind: str) -> dict:
        # Binance USD-M conditional SL/TP now live on the Algo Order API.
        # TP uses the last traded price so a mark spike alone cannot close it.
        # SL stays on mark price.
        working = "CONTRACT_PRICE" if kind == "TAKE_PROFIT_MARKET" else "MARK_PRICE"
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
                "workingType": working,
            },
            protect=kind in {"STOP_MARKET", "TAKE_PROFIT_MARKET"},
        )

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
        try:
            data = self._request("GET", "/fapi/v1/openAlgoOrders", {"symbol": symbol}, protect=True)
        except RuntimeError:
            return None
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            rows = data.get("orders") or data.get("data")
            return rows if isinstance(rows, list) else None
        return None

    def cancel_all(self, symbol: str) -> None:
        try:
            self._request("DELETE", "/fapi/v1/allOpenOrders", {"symbol": symbol}, protect=True)
        except RuntimeError:
            pass
        try:
            self._request("DELETE", "/fapi/v1/algoOpenOrders", {"symbol": symbol}, protect=True)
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
        self.order_lock = threading.Lock()
        self.last_error = ""
        self.wallet = 0.0
        self.available = 0.0
        self.state = {"open": [], "closed": [], "reentry_block": {}, "signal_seen": {}, "pending_setups": {}, "consumed_setups": [], "day_start_equity": 0.0, "day_key": time.strftime("%Y-%m-%d")}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                self.state.update(json.loads(self.path.read_text(encoding="utf-8")))
            except Exception:
                pass
        # A rule change must record the current board once before any new order.
        if self.state.get("signal_rule") != "four_hour_inside":
            # Old 15m pending setups must not fire after the rule change.
            # Open trades keep the stop and target they already have.
            self.state["pending_setups"] = {}
            self.state["signal_seen_ready"] = False
            self.state["signal_rule"] = "four_hour_inside"
            self.save()
        self.state.setdefault("pending_setups", {})
        self.state.setdefault("consumed_setups", [])
        self.state.setdefault("issued_setups", [])
        self.state.setdefault("issued_day", "")
        self.state.setdefault("issued_count", 0)
        # Missing 2H keys stay absent until a setting is saved, so an old file loads unchanged.
        self._seed_consumed_setups()

    def two_hour_trade(self) -> bool:
        return bool(self.state.get("two_hour_trade"))

    def daily_limit_mode(self) -> str:
        mode = str(self.state.get("daily_limit_mode") or "separate")
        return mode if mode in {"separate", "shared"} else "separate"

    def two_hour_limits(self) -> dict:
        saved = self.state.get("two_hour_limits") if isinstance(self.state.get("two_hour_limits"), dict) else {}
        return {
            "break_min": float(saved.get("break_min", 0.0005)),
            "break_max": float(saved.get("break_max", 0.0025)),
            "stop_gap": float(saved.get("stop_gap", 0.0095)),
            "min_risk": float(saved.get("min_risk", 0.009)),
            "max_risk": float(saved.get("max_risk", 0.0125)),
            "retest_delay": int(saved.get("retest_delay", 60)),
            "retest_window": int(saved.get("retest_window", 1800)),
            "min_quote": 10_000_000.0 if float(saved.get("min_quote", 10_000_000)) == 20_000_000 else float(saved.get("min_quote", 10_000_000)),
            "max_issued_per_day": int(saved.get("max_issued_per_day", 2)),
            # Pending 2H plans cancel at this many R. The fill target stays 4R.
            "cancel_r": float(saved.get("cancel_r", 2.0)),
        }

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
        if paused():
            with self.lock:
                has_open = bool(self.state.get("open"))
            if not has_open:
                return
            # While paused, only refresh an open position. Do not read the wallet.
            live_rows = {str(r.get("symbol")): r for r in self.client.positions()}
            with self.lock:
                for pos in self.state["open"]:
                    row = live_rows.get(pos["symbol"])
                    if not row:
                        continue
                    pos["mark"] = float(row.get("markPrice") or pos.get("mark") or pos["entry"])
                    pos["qty"] = abs(float(row.get("positionAmt") or 0))
                self.save()
            self._repair_protections()
            return
        acct = self.client.account()
        self.wallet = float(acct.get("totalWalletBalance") or 0)
        self.available = float(acct.get("availableBalance") or 0)
        live_rows = {str(r.get("symbol")): r for r in self.client.positions()}
        gone = []
        with self.lock:
            self._roll_day(self.wallet)
            still = []
            for pos in self.state["open"]:
                row = live_rows.get(pos["symbol"])
                if not row:
                    px = float(pos.get("mark") or pos["entry"])
                    still_closed = self._close_locked(pos, px, "EXCHANGE")
                    self._remember_closed(still_closed)
                    self._block_reentry(pos, "EXCHANGE")
                    gone.append(pos)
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
        for pos in gone:
            self.consume_setup(pos)
        self._repair_protections()

    def _repair_protections(self) -> None:
        """A filled position must keep a stop. A missing 4R target is retried, not replaced."""
        if not self.client:
            return
        reader = getattr(self.client, "algo_orders", None)
        with self.lock:
            opens = [dict(pos) for pos in self.state.get("open") or [] if pos.get("stop_missing") or pos.get("take_missing")]
        for pos in opens:
            symbol = str(pos.get("symbol") or "")
            close_side = "SELL" if pos.get("side") == "LONG" else "BUY"
            rows = reader(symbol) if reader else None
            if rows is None and reader is not None:
                self.last_error = f"{symbol}: could not read protections, repair skipped"
                continue
            kinds = []
            for order in rows or []:
                kinds.append(str(order.get("orderType") or order.get("type") or ""))
            has_stop = any("STOP" in kind and "TAKE_PROFIT" not in kind for kind in kinds)
            has_take = any("TAKE_PROFIT" in kind for kind in kinds)
            if pos.get("stop_missing") and not has_stop:
                try:
                    self.client.close_protect(symbol, close_side, str(pos.get("stop")), "STOP_MARKET")
                    has_stop = True
                except Exception as exc:
                    self.last_error = f"{symbol}: stop repair failed ({exc})"
                    try:
                        self.client.market_order(symbol, close_side, str(pos.get("qty")), reduce_only=True)
                    except Exception as close_exc:
                        self.last_error = f"{symbol}: stop repair failed and close failed ({exc}; {close_exc})"
                    continue
            if has_stop and pos.get("take_missing") and not has_take:
                try:
                    self.client.close_protect(symbol, close_side, str(pos.get("take")), "TAKE_PROFIT_MARKET")
                    has_take = True
                except Exception as exc:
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

    def return_unfilled_slot(self) -> bool:
        return bool(self.state.get("return_unfilled_slot"))

    def _fills_today_locked(self, day: str, tf: str | None) -> int:
        from trend_bot.four_hour import dhaka_day

        seen = set()
        count = 0
        rows = list(self.state.get("open") or []) + list(self.state.get("closed") or [])
        for row in rows:
            opened = int(row.get("opened_at") or 0)
            if opened <= 0 or dhaka_day(opened) != day:
                continue
            row_tf = str(row.get("pattern_tf") or "4h")
            if tf and row_tf != tf:
                continue
            trade_id = str(row.get("id") or "")
            if trade_id:
                if trade_id in seen:
                    continue
                seen.add(trade_id)
            count += 1
        return count

    def _pending_today_locked(self, tf: str | None) -> int:
        count = 0
        for setup in (self.state.get("pending_setups") or {}).values():
            row_tf = str(setup.get("pattern_tf") or "4h")
            if tf and row_tf != tf:
                continue
            count += 1
        return count

    def _held_today_locked(self, day: str, tf: str | None) -> int:
        pending_keys = {
            str(setup.get("setup_key") or "")
            for setup in (self.state.get("pending_setups") or {}).values()
        }
        count = 0
        for hold in self.state.get("slot_holds") or []:
            if str(hold.get("day") or "") != day:
                continue
            row_tf = str(hold.get("tf") or "4h")
            if tf and row_tf != tf:
                continue
            key = str(hold.get("key") or "")
            if key and key in pending_keys:
                continue
            count += 1
        return count

    def _hold_slot_locked(self, day: str, key: str, tf: str) -> None:
        holds = [row for row in (self.state.get("slot_holds") or []) if str(row.get("key") or "") != key]
        holds.append({"key": key, "day": day, "tf": tf})
        self.state["slot_holds"] = holds[-400:]

    def _release_hold_locked(self, key: str) -> None:
        if not key:
            return
        self.state["slot_holds"] = [
            row for row in (self.state.get("slot_holds") or []) if str(row.get("key") or "") != key
        ]

    def _slot_used_locked(self, day: str, tf: str) -> int:
        if self.daily_limit_mode() == "shared":
            return (
                self._fills_today_locked(day, None)
                + self._pending_today_locked(None)
                + self._held_today_locked(day, None)
            )
        return (
            self._fills_today_locked(day, tf)
            + self._pending_today_locked(tf)
            + self._held_today_locked(day, tf)
        )

    def issued_today(self, day: str) -> int:
        with self.lock:
            if self.return_unfilled_slot():
                return self._slot_used_locked(day, "4h")
            four = int(self.state.get("issued_count") or 0) if self.state.get("issued_day") == day else 0
            if self.daily_limit_mode() != "shared":
                return four
            two = int(self.state.get("issued_2h_count") or 0) if self.state.get("issued_2h_day") == day else 0
            return four + two

    def issued_two_hour_today(self, day: str) -> int:
        with self.lock:
            if self.return_unfilled_slot():
                return self._slot_used_locked(day, "2h")
            if self.daily_limit_mode() == "shared":
                four = int(self.state.get("issued_count") or 0) if self.state.get("issued_day") == day else 0
                two = int(self.state.get("issued_2h_count") or 0) if self.state.get("issued_2h_day") == day else 0
                return four + two
            if self.state.get("issued_2h_day") != day:
                return 0
            return int(self.state.get("issued_2h_count") or 0)

    def setup_issued(self, key: str) -> bool:
        with self.lock:
            return key in set(self.state.get("issued_setups") or [])

    def record_issue(self, day: str, key: str) -> bool:
        """Count an issued plan toward the Dhaka-day cap, including later unfilled plans."""
        with self.lock:
            if self.state.get("issued_day") != day:
                self.state["issued_day"] = day
                self.state["issued_count"] = 0
            if key in set(self.state.get("issued_setups") or []):
                return False
            if self.return_unfilled_slot():
                if self._slot_used_locked(day, "4h") >= 2:
                    return False
                issued = list(self.state.get("issued_setups") or [])
                issued.append(key)
                self.state["issued_setups"] = issued[-400:]
                self._hold_slot_locked(day, key, "4h")
                self.save()
                return True
            used = int(self.state.get("issued_count") or 0)
            if self.daily_limit_mode() == "shared" and self.state.get("issued_2h_day") == day:
                used += int(self.state.get("issued_2h_count") or 0)
            if used >= 2:
                return False
            issued = list(self.state.get("issued_setups") or [])
            issued.append(key)
            self.state["issued_setups"] = issued[-400:]
            self.state["issued_count"] = int(self.state.get("issued_count") or 0) + 1
            self.save()
            return True

    def record_two_hour_issue(self, day: str, key: str) -> bool:
        """2H slots stay separate unless the shared daily limit is selected."""
        with self.lock:
            if key in set(self.state.get("issued_setups") or []):
                return False
            if self.return_unfilled_slot():
                cap = 2 if self.daily_limit_mode() == "shared" else int(self.two_hour_limits()["max_issued_per_day"])
                if self._slot_used_locked(day, "2h") >= cap:
                    return False
                issued = list(self.state.get("issued_setups") or [])
                issued.append(key)
                self.state["issued_setups"] = issued[-400:]
                self._hold_slot_locked(day, key, "2h")
                self.save()
                return True
            cap = int(self.two_hour_limits()["max_issued_per_day"])
            if self.daily_limit_mode() == "shared":
                if self.state.get("issued_day") != day:
                    self.state["issued_day"] = day
                    self.state["issued_count"] = 0
                if self.state.get("issued_2h_day") != day:
                    self.state["issued_2h_day"] = day
                    self.state["issued_2h_count"] = 0
                used = int(self.state.get("issued_count") or 0) + int(self.state.get("issued_2h_count") or 0)
                if used >= 2:
                    return False
            else:
                if self.state.get("issued_2h_day") != day:
                    self.state["issued_2h_day"] = day
                    self.state["issued_2h_count"] = 0
                if int(self.state.get("issued_2h_count") or 0) >= cap:
                    return False
            issued = list(self.state.get("issued_setups") or [])
            issued.append(key)
            self.state["issued_setups"] = issued[-400:]
            self.state["issued_2h_day"] = day
            self.state["issued_2h_count"] = int(self.state.get("issued_2h_count") or 0) + 1
            self.save()
            return True

    def save_two_hour_settings(self, trade: bool, mode: str, limits: dict, return_unfilled_slot: bool | None = None) -> dict:
        mode = mode if mode in {"separate", "shared"} else "separate"
        clean = self.two_hour_limits()
        for key in clean:
            if key in limits and limits[key] is not None:
                clean[key] = type(clean[key])(limits[key])
        with self.lock:
            self.state["two_hour_trade"] = bool(trade)
            self.state["daily_limit_mode"] = mode
            self.state["two_hour_limits"] = clean
            if return_unfilled_slot is not None:
                self.state["return_unfilled_slot"] = bool(return_unfilled_slot)
            self.save()
        return {
            "two_hour_trade": bool(trade),
            "daily_limit_mode": mode,
            "two_hour_limits": clean,
            "return_unfilled_slot": self.return_unfilled_slot(),
        }

    def save_setup(self, setup: dict) -> bool:
        symbol = str(setup.get("symbol") or "")
        if not symbol:
            return False
        if self.setup_consumed(setup):
            self.last_error = f"{symbol}: setup already used, waiting for a new confirmation or level"
            if self.return_unfilled_slot():
                with self.lock:
                    self._release_hold_locked(str(setup.get("setup_key") or ""))
                    self.save()
            return False
        with self.lock:
            pending = self.state.setdefault("pending_setups", {})
            if symbol in pending:
                if self.return_unfilled_slot():
                    self._release_hold_locked(str(setup.get("setup_key") or ""))
                    self.save()
                return False
            if any(p.get("symbol") == symbol for p in self.state.get("open") or []):
                if self.return_unfilled_slot():
                    self._release_hold_locked(str(setup.get("setup_key") or ""))
                    self.save()
                return False
            pending[symbol] = dict(setup)
            self.save()
            return True

    def drop_setup(self, symbol: str, why: str = "") -> None:
        with self.lock:
            pending = self.state.setdefault("pending_setups", {})
            setup = pending.pop(symbol, None)
            if setup is not None:
                self._release_hold_locked(str(setup.get("setup_key") or ""))
                self.save()
        if why:
            self.last_error = f"{symbol}: pending setup cancelled, {why}"

    def _close_zone_fill(self, symbol: str, close_side: str, qty_s: str, why: str) -> dict | None:
        try:
            return self.client.market_order(symbol, close_side, qty_s, reduce_only=True) or {}
        except Exception as exc:
            self.last_error = f"{symbol}: {why} and close failed ({exc})"
            return None

    def open_trade(self, signal: dict, max_open: int | None = None, daily_loss_pct: float = 2.0, replace: bool = False) -> dict | None:
        if not self.order_lock.acquire(blocking=False):
            self.last_error = f"{signal.get('symbol')}: another entry is already being sent"
            return None
        try:
            return self._open_trade(signal, max_open, daily_loss_pct, replace)
        finally:
            self.order_lock.release()

    def _open_trade(self, signal: dict, max_open: int | None = None, daily_loss_pct: float = 2.0, replace: bool = False) -> dict | None:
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
            self.last_error = f"{symbol}: 24h volume below 10M, trade skipped"
            return None
        if self.blocked_same_side(symbol, side) or self.setup_consumed(signal):
            self.last_error = f"{symbol}: waiting for a fresh signal after the last close"
            return None
        if self.client:
            leftover = [r for r in self.client.positions() if r.get("symbol") == symbol]
            if leftover:
                self.last_error = f"{symbol}: exchange already has this position"
                return None
        hard_cap = bool(signal.get("hard_notional"))
        size_price = float(signal.get("size_price") or entry)
        notional = self.margin_usdt * self.leverage * scale
        filters = self.client.filters(symbol)
        if hard_cap:
            from trend_bot.four_hour import size_quantity

            qty = size_quantity(
                size_price,
                float(filters["step"]),
                float(filters["min_qty"]),
                float(filters["min_notional"]),
            )
            if qty <= 0:
                self.last_error = f"{symbol}: size skipped, $30 cap or exchange minimum"
                return None
            qty_s = _floor_step(qty, filters["step"])
            reduced_long = False
        else:
            qty = notional / entry
            qty_s = _floor_step(qty, filters["step"])
            reduced_long = side == "LONG" and scale < 1
            if float(qty_s) < float(filters["min_qty"]):
                qty_s = _floor_step(float(filters["min_qty"]), filters["step"])
            if float(qty_s) * entry < float(filters["min_notional"]):
                need = float(filters["min_notional"]) / entry
                qty_s = _floor_step(need + float(filters["step"]), filters["step"])
        actual_notional = float(qty_s) * (size_price if hard_cap else entry)
        # A reduced long must stay inside the risk-capped size. Do not bump it
        # up to Binance minimum if that would put more dollars at the wide stop.
        if reduced_long and actual_notional > notional * 1.02:
            self.last_error = f"{symbol}: reduced long size is below Binance minimum"
            return None
        # Keep the ticket near $3 margin. Skip coins whose Binance minimum is larger.
        if hard_cap and float(qty_s) * size_price > 30:
            self.last_error = f"{symbol}: notional above $30 at the zone high"
            return None
        if not hard_cap and actual_notional > notional * 1.35:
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
                if hard_cap:
                    from trend_bot.four_hour import size_quantity

                    qty = size_quantity(
                        size_price,
                        float(filters["step"]),
                        float(filters["min_qty"]),
                        float(filters["min_notional"]),
                    )
                    if qty <= 0:
                        self.last_error = f"{symbol}: size skipped, $30 cap or exchange minimum"
                        return None
                    qty_s = _floor_step(qty, filters["step"])
                else:
                    qty = notional / entry
                    qty_s = _floor_step(qty, filters["step"])
                    if float(qty_s) < float(filters["min_qty"]):
                        qty_s = _floor_step(float(filters["min_qty"]), filters["step"])
                    if float(qty_s) * entry < float(filters["min_notional"]):
                        need = float(filters["min_notional"]) / entry
                        qty_s = _floor_step(need + float(filters["step"]), filters["step"])
                actual_notional = float(qty_s) * (size_price if hard_cap else entry)
                if reduced_long and actual_notional > notional * 1.02:
                    self.last_error = f"{symbol}: reduced long size is below Binance minimum"
                    return None
                if hard_cap and float(qty_s) * size_price > 30:
                    self.last_error = f"{symbol}: notional above $30 at the zone high"
                    return None
                if not hard_cap and actual_notional > notional * 1.35:
                    self.last_error = f"{symbol}: Binance minimum size is above $3 x {int(self.leverage)}"
                    return None
                risk_usdt = abs(entry - stop) * float(qty_s)
                stop_s = _floor_step(stop, filters["tick"])
                take_s = _floor_step(take, filters["tick"])
            zone_low = float(signal.get("zone_low") or 0)
            zone_high = float(signal.get("zone_high") or 0)
            if zone_low <= 0 or zone_high < zone_low:
                self.last_error = f"{symbol}: entry zone missing, order not sent"
                return None
            if not price_in_zone(entry, zone_low, zone_high):
                self.last_error = f"{symbol}: price left the entry zone, order not sent"
                return None
            limit_px = _floor_step(zone_high, filters["tick"]) if side == "LONG" else _ceil_step(zone_low, filters["tick"])
            if not price_in_zone(float(limit_px), zone_low, zone_high):
                self.last_error = f"{symbol}: zone limit price is outside the entry zone, order not sent"
                return None
            still_open = getattr(self, "entry_still_open", None)
            if still_open and not still_open(signal):
                self.last_error = f"{symbol}: entry window closed, order not sent"
                return None
            commit = getattr(self, "entry_commit", None)
            if commit:
                commit(signal)
            opened_ms = int(time.time() * 1000) - 5_000
            filled = self.client.limit_ioc(symbol, order_side, qty_s, limit_px)
            filled_qty = float(filled.get("executedQty") or 0)
            if filled_qty <= 0:
                self.last_error = f"{symbol}: zone limit order did not fill"
                return None
            qty_s = _floor_step(filled_qty, filters["step"])
            fill_px = float(filled.get("avgPrice") or 0)
            if fill_px <= 0:
                executed = float(filled.get("executedQty") or 0)
                quote = float(filled.get("cumQuote") or 0)
                if executed > 0 and quote > 0:
                    fill_px = quote / executed
            if float(qty_s) <= 0:
                self._reject_filled_entry(signal, close_side, format(filled_qty, "f"), fill_px or entry, "zone fill was below the quantity step", opened_ms)
                return None
            if fill_px <= 0:
                self._reject_filled_entry(signal, close_side, qty_s, entry, "zone fill price missing", opened_ms)
                return None
            if not price_in_zone(fill_px, zone_low, zone_high):
                self._reject_filled_entry(signal, close_side, qty_s, fill_px, "fill left the entry zone", opened_ms)
                return None
            planned_pct = abs(entry - stop) / entry
            # A 4h stop stays on the mother edge. The target is 4R from the fill.
            # Older tickets still rebuild stop distance from the fill.
            if signal.get("fixed_stop"):
                risk = abs(fill_px - stop) / fill_px
                if not 0.009 <= risk <= 0.0125:
                    self._reject_filled_entry(signal, close_side, qty_s, fill_px, "fill risk left the 4h stop band", opened_ms)
                    return None
                take = fill_px + (4.0 * (fill_px - stop))
            else:
                if not fill_still_open(side, fill_px, stop, take):
                    self._reject_filled_entry(signal, close_side, qty_s, fill_px, "fill already through the planned stop or target", opened_ms)
                    return None
                stop, take = levels_from_fill(side, fill_px, planned_pct, float(signal.get("rr") or 1.0))
            if not fill_still_open(side, fill_px, stop, take):
                self._reject_filled_entry(signal, close_side, qty_s, fill_px, "fill already through the planned stop or target", opened_ms)
                return None
            if hard_cap and float(qty_s) * fill_px > 30:
                self._reject_filled_entry(signal, close_side, qty_s, fill_px, "fill notional above $30", opened_ms)
                return None
            # Round the fixed stop toward the entry so tick size cannot widen the tested risk.
            if signal.get("fixed_stop") and side == "LONG":
                stop_s = _ceil_step(stop, filters["tick"])
            else:
                stop_s = _floor_step(stop, filters["tick"])
            take_s = _floor_step(take, filters["tick"])
            if signal.get("fixed_stop"):
                rounded_risk = abs(fill_px - float(stop_s)) / fill_px
                if rounded_risk > 0.0125 or rounded_risk < 0.009:
                    self._reject_filled_entry(signal, close_side, qty_s, fill_px, "rounded stop left the tested risk band", opened_ms)
                    return None
            risk_usdt = abs(fill_px - float(stop_s)) * float(qty_s)
            take_missing = False
            try:
                self.client.close_protect(symbol, close_side, stop_s, "STOP_MARKET")
            except Exception as exc:
                self.client.cancel_all(symbol)
                opened_ms = int(time.time() * 1000) - 60_000
                flattened = False
                try:
                    closed_fill = self.client.market_order(symbol, close_side, qty_s, reduce_only=True)
                    flattened = True
                except Exception as close_exc:
                    self.last_error = f"{symbol}: stop failed and close failed ({exc}; {close_exc})"
                    try:
                        self.client.close_protect(symbol, close_side, stop_s, "STOP_MARKET")
                    except Exception as retry_exc:
                        # Keep the filled position in the book so the next sync can place the stop or flatten.
                        pos = self._open_record(signal, symbol, side, fill_px, stop_s, take_s, qty_s, margin_needed, risk_usdt)
                        pos["stop_missing"] = True
                        with self.lock:
                            self.state["open"].append(pos)
                            self.save()
                        self.consume_setup(signal)
                        self.last_error = f"{symbol}: stop failed and close failed ({exc}; {close_exc}; retry {retry_exc})"
                        return pos
                    # The stop is on after the retry. Continue and place the unchanged target.
                if flattened:
                    self._record_protect_flatten(signal, fill_px, closed_fill, qty_s, stop_s, take_s, str(exc), opened_ms)
                    self.last_error = f"{symbol}: stop failed, position closed ({exc})"
                    return None
            try:
                self.client.close_protect(symbol, close_side, take_s, "TAKE_PROFIT_MARKET")
            except Exception as exc:
                # The stop is already on the exchange. Keep it. The 4R target stays unchanged and is retried later.
                take_missing = True
                self.last_error = f"{symbol}: target order failed, stop remains ({exc})"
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
        if take_missing:
            pos["take_missing"] = True
        with self.lock:
            self.state["open"].append(pos)
            self.save()
        self.consume_setup(signal)
        return pos

    def _open_record(self, signal, symbol, side, fill_px, stop_s, take_s, qty_s, margin_needed, risk_usdt) -> dict:
        return {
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
            self._remember_closed(rec)
            self._block_reentry(pos, why)
            self.save()
        self.consume_setup(pos)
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
            filters = self.client.filters(symbol)
            close_side = "SELL" if side == "LONG" else "BUY"
            existing = self.client.algo_orders(symbol)
            if existing is None:
                self.last_error = f"{symbol}: could not read existing protections, adoption skipped"
                continue
            stop_s = ""
            take_s = ""
            for order in existing:
                kind = str(order.get("orderType") or order.get("type") or "")
                trigger = str(order.get("triggerPrice") or order.get("stopPrice") or "")
                if "STOP" in kind and "TAKE_PROFIT" not in kind and trigger:
                    stop_s = trigger
                if "TAKE_PROFIT" in kind and trigger:
                    take_s = trigger
            try:
                # Keep protections that are already on the exchange.
                # Do not invent a new stop or target from the current chart read.
                if not stop_s or not take_s:
                    self.last_error = f"{symbol}: adopted position has no stored protection"
                    continue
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
            self.last_error = f"{symbol}: reverse skipped, 24h volume below 10M"
            return None
        with self.lock:
            pos = next((p for p in self.state["open"] if p["symbol"] == symbol), None)
        if not pos or pos.get("side") == side:
            return None
        closed = self.close_symbol(symbol, "REVERSE")
        if not closed:
            self.last_error = f"{symbol}: reverse stopped because the open trade did not close"
            return None
        # A reverse may open only through the same zone-only entry path.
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

    def _held_level(self, row: dict) -> float:
        side = str(row.get("side") or "")
        if side == "LONG":
            return float(row.get("support") or 0)
        if side == "SHORT":
            return float(row.get("resistance") or 0)
        return 0.0

    def _same_level(self, left: float, right: float) -> bool:
        if left <= 0 or right <= 0:
            return False
        return abs(left - right) <= max(abs(left), abs(right)) * 1e-8

    def _seed_consumed_setups(self) -> None:
        known = {
            (
                str(row.get("symbol") or ""),
                str(row.get("side") or ""),
                int(row.get("pattern_time") or 0),
                float(row.get("level") or 0),
            )
            for row in self.state.get("consumed_setups") or []
        }
        changed = False
        for trade in list(self.state.get("closed") or []) + list(self.state.get("open") or []):
            key = self._consumed_row(trade)
            if not key:
                continue
            stamp = (key["symbol"], key["side"], key["pattern_time"], key["level"])
            if stamp in known:
                continue
            self.state.setdefault("consumed_setups", []).append(key)
            known.add(stamp)
            changed = True
        if changed:
            self.save()

    def _consumed_row(self, row: dict) -> dict | None:
        symbol = str(row.get("symbol") or "")
        side = str(row.get("side") or "")
        pattern_time = int(row.get("pattern_time") or 0)
        level = self._held_level(row)
        if not symbol or side not in {"LONG", "SHORT"} or pattern_time <= 0 or level <= 0:
            return None
        return {"symbol": symbol, "side": side, "pattern_time": pattern_time, "level": level}

    def setup_consumed(self, signal: dict) -> bool:
        key = self._consumed_row(signal)
        if not key:
            return False
        for row in self.state.get("consumed_setups") or []:
            if (
                row.get("symbol") == key["symbol"]
                and row.get("side") == key["side"]
                and int(row.get("pattern_time") or 0) == key["pattern_time"]
                and self._same_level(float(row.get("level") or 0), key["level"])
            ):
                return True
        return False

    def consume_setup(self, signal: dict) -> None:
        key = self._consumed_row(signal)
        if not key or self.setup_consumed(signal):
            return
        with self.lock:
            self.state.setdefault("consumed_setups", []).append(key)
            pending = self.state.setdefault("pending_setups", {})
            setup = pending.pop(key["symbol"], None) or signal
            self._release_hold_locked(str(setup.get("setup_key") or signal.get("setup_key") or ""))
            self.state["consumed_setups"] = self.state["consumed_setups"][-400:]
            self.save()

    def _record_protect_flatten(
        self,
        signal: dict,
        fill_px: float,
        closed_fill: dict,
        qty_s: str,
        stop_s: str,
        take_s: str,
        cause: str,
        opened_ms: int,
    ) -> None:
        symbol = str(signal.get("symbol") or "")
        side = str(signal.get("side") or "")
        qty = float(qty_s)
        exit_px = float((closed_fill or {}).get("avgPrice") or 0) or fill_px
        fees = None
        if hasattr(self.client, "trade_fees"):
            fees = self.client.trade_fees(symbol, opened_ms)
        fee_source = "exchange"
        if fees is None:
            fees = (qty * fill_px * FEE_RATE) + (qty * exit_px * FEE_RATE)
            fee_source = "estimated"
        gross = (exit_px - fill_px) * qty if side == "LONG" else (fill_px - exit_px) * qty
        pnl = gross - float(fees)
        rec = {
            "id": f"{symbol}-protect-{int(time.time())}",
            "symbol": symbol,
            "side": side,
            "entry": fill_px,
            "exit": exit_px,
            "stop": float(stop_s),
            "take": float(take_s),
            "qty": qty,
            "why": "PROTECT",
            "cause": cause,
            "fees": round(float(fees), 8),
            "fee_source": fee_source,
            "pnl": round(pnl, 4),
            "pattern_time": int(signal.get("pattern_time") or 0),
            "pattern_tf": signal.get("pattern_tf") or "15m",
            "support": float(signal.get("support") or 0),
            "resistance": float(signal.get("resistance") or 0),
            "opened_at": int(time.time()),
            "closed_at": int(time.time()),
            "reason": signal.get("reason") or "",
            "live": True,
        }
        with self.lock:
            self._remember_closed(rec)
            self.save()
        self.consume_setup(signal)
        self._block_reentry(rec, "PROTECT")

    def _reject_filled_entry(self, signal: dict, close_side: str, qty_s: str, fill_px: float, why: str, opened_ms: int) -> None:
        symbol = str(signal.get("symbol") or "")
        closed_fill = self._close_zone_fill(symbol, close_side, qty_s, why)
        if closed_fill is None:
            self.consume_setup(signal)
            return
        self._record_entry_flatten(signal, fill_px, closed_fill, qty_s, why, opened_ms)
        self.last_error = f"{symbol}: {why}, position closed"

    def _record_entry_flatten(self, signal: dict, fill_px: float, closed_fill: dict, qty_s: str, why: str, opened_ms: int) -> None:
        symbol = str(signal.get("symbol") or "")
        side = str(signal.get("side") or "")
        qty = float(qty_s)
        exit_px = float((closed_fill or {}).get("avgPrice") or 0) or fill_px
        fees = None
        if hasattr(self.client, "trade_fees"):
            fees = self.client.trade_fees(symbol, opened_ms)
        fee_source = "exchange"
        if fees is None:
            fees = (qty * fill_px * FEE_RATE) + (qty * exit_px * FEE_RATE)
            fee_source = "estimated"
        gross = (exit_px - fill_px) * qty if side == "LONG" else (fill_px - exit_px) * qty
        rec = {
            "id": f"{symbol}-zone-{int(time.time())}",
            "symbol": symbol,
            "side": side,
            "entry": fill_px,
            "exit": exit_px,
            "stop": float(signal.get("stop") or 0),
            "take": float(signal.get("take") or 0),
            "qty": qty,
            "why": "ZONE",
            "cause": why,
            "fees": round(float(fees), 8),
            "fee_source": fee_source,
            "pnl": round(gross - float(fees), 4),
            "pattern_time": int(signal.get("pattern_time") or 0),
            "pattern_tf": signal.get("pattern_tf") or "15m",
            "support": float(signal.get("support") or 0),
            "resistance": float(signal.get("resistance") or 0),
            "opened_at": int(time.time()),
            "closed_at": int(time.time()),
            "reason": signal.get("reason") or "",
            "live": True,
        }
        with self.lock:
            self._remember_closed(rec)
            self.save()
        self.consume_setup(signal)
        self._block_reentry(rec, "ZONE")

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
        pending = public_pending_setups(self.pending_setups())
        return {
            "cash": round(self.available, 4),
            "equity": round(equity, 4),
            "unrealized": round(unreal, 4),
            "used_margin": round(max(equity - self.available, 0), 4),
            "open": opens,
            "closed": closed,
            "pending_setups": pending,
            "pending_count": len(pending),
            "stats": self.stats(),
            "risk_pct": self.risk_pct,
            "leverage": self.leverage,
            "margin_usdt": self.margin_usdt,
            "max_open": self.max_open,
            "rr_target": 4.0,
        }
