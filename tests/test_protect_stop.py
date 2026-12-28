"""A rejected target must leave the stop in place. A missing stop must be repaired or flattened."""

from trend_bot.live import LiveBook


class ProtectClient:
    def __init__(self, reject_stop=False, reject_take=False, reject_close=False):
        self.reject_stop = reject_stop
        self.reject_take = reject_take
        self.reject_close = reject_close
        self.protect = []
        self.cancelled = []
        self.closed = []
        self.amt = 0.0
        self.orders = []

    def filters(self, symbol):
        return {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5}

    def known_filters(self, symbol):
        return self.filters(symbol)

    def set_isolated(self, symbol):
        return None

    def set_leverage(self, symbol, leverage):
        return None

    def symbol_risk(self, symbol):
        return {"marginType": "isolated", "leverage": "10"}

    def positions(self):
        if abs(self.amt) <= 0:
            return []
        return [{"symbol": "BTCUSDT", "positionAmt": self.amt, "entryPrice": 100.0, "markPrice": 100.0, "unRealizedProfit": 0, "leverage": 10, "notional": abs(self.amt) * 100}]

    def account(self):
        return {"totalWalletBalance": 100, "availableBalance": 100}

    def market_order(self, symbol, side, qty, reduce_only=False, client_order_id=None):
        if reduce_only:
            if self.reject_close:
                raise RuntimeError("close rejected")
            self.closed.append(symbol)
            self.amt = 0.0
            return {"avgPrice": "100.0", "executedQty": qty}
        self.amt = float(qty) if side == "BUY" else -float(qty)
        return {"avgPrice": "100.0", "executedQty": qty}

    def close_protect(self, symbol, side, price, kind):
        if kind == "STOP_MARKET" and self.reject_stop:
            raise RuntimeError("stop rejected")
        if kind == "TAKE_PROFIT_MARKET" and self.reject_take:
            raise RuntimeError("target rejected")
        self.protect.append({"kind": kind, "price": price})
        self.orders.append({"orderType": kind})
        return {"ok": True}

    def cancel_all(self, symbol):
        self.cancelled.append(symbol)
        self.orders = []

    def algo_orders(self, symbol):
        return list(self.orders)


def open_long(tmp_path, client):
    book = LiveBook(tmp_path / "live.json", leverage=10, margin_usdt=3, max_open=8)
    book.client = client
    book.wallet = 100
    book.available = 100
    opened = book.open_signal("BTCUSDT", "LONG", 100.0, 99.0, 104.0, 50_000_000)
    return book, opened


def test_rejected_target_keeps_the_stop_and_the_position(tmp_path):
    client = ProtectClient(reject_take=True)
    book, opened = open_long(tmp_path, client)
    assert opened is not None
    assert "stop_missing" not in opened
    assert opened.get("take_missing") is True
    assert book.snapshot()["open"][0]["symbol"] == "BTCUSDT"
    assert [row["kind"] for row in client.protect] == ["STOP_MARKET"]
    assert client.closed == []


def test_rejected_stop_flattens_and_does_not_leave_the_position(tmp_path):
    client = ProtectClient(reject_stop=True)
    book, opened = open_long(tmp_path, client)
    assert opened is None
    assert book.snapshot()["open"] == []
    assert client.closed == ["BTCUSDT"]


def test_stop_retry_after_failed_flatten_keeps_the_position(tmp_path):
    client = ProtectClient(reject_stop=True, reject_close=True)
    book, opened = open_long(tmp_path, client)
    assert opened is not None
    assert opened.get("stop_missing") is True
    assert book.snapshot()["open"][0]["symbol"] == "BTCUSDT"


def test_failed_flatten_is_repaired_with_the_same_stop(tmp_path):
    client = ProtectClient(reject_stop=True, reject_close=True)
    book, opened = open_long(tmp_path, client)
    assert opened.get("stop_missing") is True
    client.reject_stop = False
    client.reject_close = False
    book.sync()
    assert "stop_missing" not in book.state["open"][0]
    assert any(row["kind"] == "STOP_MARKET" for row in client.protect)
