"""A fake Binance USDT-M account behind the real BinanceSigned client. No network and no real key."""

import itertools
import threading
import time

import httpx

from trend_bot.live import BinanceSigned


class FakeFutures:
    """Answers the signed REST calls. `faults[(name, nth)]` runs on that call; "*" means every call.

    A fault may raise (the request never arrived), return a Response (Binance refused it),
    or return "lost" (Binance did it, then the reply timed out).
    """

    def __init__(self, prices, step="1", tick="0.0001"):
        self.prices = dict(prices)
        self.step, self.tick = step, tick
        self.pos, self.algo, self.orders = {}, {}, {}
        self.leverage = {}
        self.max_leverage = {}
        self.calls, self.log, self.faults = {}, [], {}
        self.entries = []
        self.max_open = 0
        self.slip = 0.0
        self.fill_part = 1.0
        self.latency = 0.0
        self.lock = threading.RLock()
        self.ids = itertools.count(1)

    def client(self):
        signed = BinanceSigned("k" * 16, "s" * 16)
        signed._client.close()
        signed._client = httpx.Client(transport=httpx.MockTransport(self._handle))
        row = {"step": self.step, "tick": self.tick, "min_qty": float(self.step), "min_notional": 5.0}
        signed._filters = {symbol: dict(row) for symbol in self.prices}
        signed._filters_at = time.time()
        return signed

    def without_stop(self):
        found = []
        for symbol, (amt, _entry) in self.pos.items():
            side = "SELL" if amt > 0 else "BUY"
            if not any(o["orderType"] == "STOP_MARKET" and o["side"] == side for o in self.algo.get(symbol, [])):
                found.append(symbol)
        return found

    def _handle(self, request):
        if self.latency:
            time.sleep(self.latency)
        q = dict(request.url.params)
        if request.content:
            q.update(httpx.QueryParams(request.content.decode()))
        path, method = request.url.path, request.method
        name = self._name(method, path, q)
        with self.lock:
            nth = self.calls[name] = self.calls.get(name, 0) + 1
            self.log.append((name, q))
            fault = self.faults.get((name, nth)) or self.faults.get((name, "*"))
        result = fault() if fault else None
        if isinstance(result, httpx.Response):
            return result
        with self.lock:
            body = getattr(self, "_" + name)(q)
        if result == "lost":
            raise httpx.ReadTimeout("timed out", request=request)
        return body if isinstance(body, httpx.Response) else httpx.Response(200, json=body)

    def _name(self, method, path, q):
        tail = path.rsplit("/", 1)[-1]
        if tail == "order" and method == "POST":
            return "close" if q.get("reduceOnly") == "true" else "entry"
        if tail == "algoOrder" and method == "POST":
            return "stop" if q["type"] == "STOP_MARKET" else "target"
        return {
            "account": "account", "positionRisk": "positions", "order": "query", "openAlgoOrders": "algos",
            "algoOpenOrders": "cancel_algos", "allOpenOrders": "cancel_orders", "algoOrder": "cancel_algos",
            "leverage": "ok", "marginType": "ok", "dual": "dual", "userTrades": "none", "openOrders": "none",
            "allOrders": "all_orders",
        }[tail]

    def _account(self, q):
        return {"totalWalletBalance": "100", "availableBalance": "100"}

    def _ok(self, q):
        if "leverage" in q and q.get("symbol"):
            want = int(q["leverage"])
            cap = int(self.max_leverage.get(q["symbol"], 10))
            if want > cap:
                return refuse(-4028, f"Current symbol leverage cannot exceed {cap}x leverage.")
            self.leverage[q["symbol"]] = want
            return {"symbol": q["symbol"], "leverage": want, "maxNotionalValue": "60000"}
        return {}

    def _none(self, q):
        return []

    def _dual(self, q):
        return {"dualSidePosition": False}

    def _positions(self, q):
        symbols = [q["symbol"]] if q.get("symbol") else list(self.pos)
        rows = []
        for symbol in symbols:
            amt, entry = self.pos.get(symbol, (0.0, 0.0))
            mark = self.prices[symbol]
            rows.append({
                "symbol": symbol, "positionAmt": str(amt), "entryPrice": str(entry), "markPrice": str(mark),
                "unRealizedProfit": str((mark - entry) * amt), "leverage": str(self.leverage.get(symbol, 10)), "marginType": "isolated",
                "notional": str(amt * mark),
            })
        return rows

    def _fill(self, q, part=1.0):
        symbol, sign = q["symbol"], 1 if q["side"] == "BUY" else -1
        price = self.prices[symbol] * (1 + sign * self.slip)
        qty = float(q["quantity"]) * part
        amt, entry = self.pos.get(symbol, (0.0, 0.0))
        if q.get("reduceOnly") == "true":
            if amt * sign >= 0:
                return refuse(-2022, "ReduceOnly Order is rejected.")
            qty = min(qty, abs(amt))
        else:
            entry = price
            self.entries.append((symbol, q["side"], qty))
        amt += sign * qty
        if abs(amt) < 1e-9:
            self.pos.pop(symbol, None)
            self.algo.pop(symbol, None)  # Binance drops closePosition orders with the position.
        else:
            self.pos[symbol] = (amt, entry)
        self.max_open = max(self.max_open, len(self.pos))
        order_id = next(self.ids)
        row = {
            "orderId": order_id, "clientOrderId": q.get("newClientOrderId") or f"auto-{order_id}", "symbol": symbol,
            "side": q["side"], "avgPrice": f"{price:.10f}", "executedQty": str(qty), "cumQuote": str(qty * price),
            "status": "FILLED" if part == 1.0 else "EXPIRED", "reduceOnly": q.get("reduceOnly") == "true",
        }
        self.orders[order_id] = row
        return row

    def _entry(self, q):
        return self._fill(q, self.fill_part)

    def _close(self, q):
        return self._fill(q)

    def _query(self, q):
        for row in self.orders.values():
            if str(row["orderId"]) == q.get("orderId") or row["clientOrderId"] == q.get("origClientOrderId"):
                return row
        return refuse(-2013, "Order does not exist.")

    def _all_orders(self, q):
        return [row for row in self.orders.values() if row["symbol"] == q["symbol"]]

    def _algos(self, q):
        return [dict(row) for row in self.algo.get(q.get("symbol"), [])]

    def _cancel_algos(self, q):
        if q.get("symbol"):
            self.algo.pop(q["symbol"], None)
        return {}

    def _cancel_orders(self, q):
        return {}

    def _protect(self, q):
        symbol, side, kind = q["symbol"], q["side"], q["type"]
        amt = self.pos.get(symbol, (0.0, 0.0))[0]
        if amt == 0:
            return refuse(-4509, "TIF GTE can only be used with open positions.")
        if any(o["side"] == side and o["orderType"] == kind for o in self.algo.get(symbol, [])):
            return refuse(-4130, "An open stop or take profit order with GTE and closePosition in the direction is existing.")
        mark, trigger = self.prices[symbol], float(q["triggerPrice"])
        rises = (kind == "STOP_MARKET") == (side == "BUY")
        if (rises and mark >= trigger) or (not rises and mark <= trigger):
            return refuse(-2021, "Order would immediately trigger.")
        self.algo.setdefault(symbol, []).append({"orderType": kind, "side": side, "triggerPrice": q["triggerPrice"]})
        return {"algoId": next(self.ids)}

    _stop = _protect
    _target = _protect


def refuse(code, msg, status=400):
    return httpx.Response(status, json={"code": code, "msg": msg})


def lost():
    return "lost"


def no_reply():
    raise httpx.ConnectTimeout("timed out")
