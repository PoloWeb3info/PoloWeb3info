"""A fake signal can open through the one entry point. The live loop cannot."""

from pathlib import Path

from trend_bot.engine import Engine
from trend_bot.live import LiveBook
from trend_bot.orders import minimum_order_reason, size_quantity


class FakeClient:
    def __init__(self):
        self.orders = []
        self.protect = []
        self.amt = 0.0

    def filters(self, symbol):
        return {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5}

    def known_filters(self, symbol):
        return self.filters(symbol)

    def set_isolated(self, symbol):
        return None

    def set_leverage(self, symbol, leverage):
        return None

    def symbol_risk(self, symbol):
        return {"symbol": symbol, "marginType": "isolated", "leverage": "10", "positionAmt": str(self.amt)}

    def positions(self):
        if abs(self.amt) <= 0:
            return []
        return [{"symbol": "BTCUSDT", "positionAmt": self.amt, "entryPrice": 100.0, "markPrice": 100.0, "unRealizedProfit": 0, "leverage": 10, "notional": abs(self.amt) * 100}]

    def account(self):
        return {"totalWalletBalance": 100, "availableBalance": 100}

    def market_order(self, symbol, side, qty, reduce_only=False, client_order_id=None):
        self.orders.append((side, qty, reduce_only))
        if reduce_only:
            self.amt = 0.0
        else:
            self.amt = float(qty) if side == "BUY" else -float(qty)
        return {"avgPrice": "100.0", "executedQty": qty}

    def close_protect(self, symbol, side, price, kind):
        self.protect.append({"kind": kind, "price": price})
        return {"ok": True}

    def cancel_all(self, symbol):
        return None

    def algo_orders(self, symbol):
        return [{"orderType": row["kind"]} for row in self.protect]


def test_fake_signal_places_size_stop_and_target(tmp_path):
    client = FakeClient()
    book = LiveBook(tmp_path / "live.json")
    book.client = client
    book.wallet = 100
    book.available = 100
    opened = book.open_signal("BTCUSDT", "LONG", 100.0, 99.0, 104.0, 50_000_000)
    assert opened is not None
    assert opened["side"] == "LONG"
    qty = float(opened["qty"])
    assert abs((opened["entry"] - opened["stop"]) * qty - 0.20) < 0.02
    assert abs((opened["take"] - opened["entry"]) * qty - 0.60) < 0.02
    assert client.orders and client.orders[0][2] is False
    assert [row["kind"] for row in client.protect] == ["STOP_MARKET", "TAKE_PROFIT_MARKET"]
    assert float(opened["qty"]) * 100 <= 30


def test_exchange_minimum_above_the_cap_is_skipped(tmp_path):
    assert size_quantity(100, 0.001, 0.001, 5) > 0
    assert size_quantity(100, 0.001, 1, 50) == 0
    assert minimum_order_reason(100, 0.001, 1, 50)

    class Wide(FakeClient):
        def filters(self, symbol):
            return {"step": "0.001", "tick": "0.01", "min_qty": 1, "min_notional": 50}

    client = Wide()
    book = LiveBook(tmp_path / "live.json")
    book.client = client
    book.wallet = 100
    book.available = 100
    assert book.open_signal("BTCUSDT", "LONG", 100.0, 99.0, 104.0, 50_000_000) is None
    assert client.orders == []


def test_ninth_trade_is_not_opened(tmp_path):
    client = FakeClient()
    book = LiveBook(tmp_path / "live.json")
    book.client = client
    book.wallet = 100
    book.available = 100
    book.state["open"] = [{"symbol": f"P{i}USDT", "side": "LONG", "entry": 1, "qty": 1, "mark": 1} for i in range(8)]
    client.positions = lambda: [
        {"symbol": f"P{i}USDT", "positionAmt": "1", "entryPrice": "1", "markPrice": "1", "unRealizedProfit": "0"}
        for i in range(8)
    ]
    assert book.open_signal("BTCUSDT", "LONG", 100.0, 99.0, 104.0, 50_000_000) is None
    assert client.orders == []
    assert len(book.state["open"]) == 8


def test_scan_does_not_open_a_trade(tmp_path, monkeypatch):
    engine = Engine(tmp_path)
    calls = []

    def boom(*args, **kwargs):
        calls.append(args)
        raise AssertionError("scan must not open a trade")

    engine.open_from_signal = boom
    engine.book.open_signal = boom
    engine.api.top_movers = lambda n, min_quote_volume=10_000_000: [
        {"symbol": "BTCUSDT", "price": 100, "change_pct": 1.2, "quote_volume": 50_000_000, "bucket": "GAINER"}
    ]
    engine.scan()
    assert calls == []
    assert engine.coins[0]["symbol"] == "BTCUSDT"
    assert engine.book.snapshot()["open"] == []


def test_live_loop_never_names_the_entry_point(tmp_path):
    root = Path(__file__).resolve().parents[1] / "trend_bot"
    engine = (root / "engine.py").read_text()
    app = (root / "app.py").read_text()
    scan = engine.split("def scan(")[1].split("def chart(")[0]
    assert "open_from_signal" not in scan
    assert "open_signal" not in scan
    assert "open_from_signal" not in app
    assert "open_signal" not in app
    assert "def open_from_signal" in engine
    assert "self.spike.step" in engine
    from trend_bot.volume_spike import SETTINGS
    assert SETTINGS["enabled"] is True
    engine = Engine(tmp_path)
    assert engine.trade_enabled() is False


def test_engine_entry_point_uses_the_coin_volume(tmp_path):
    engine = Engine(tmp_path)
    client = FakeClient()
    engine.book.client = client
    engine.book.wallet = 100
    engine.book.available = 100
    engine.coins = [{"symbol": "BTCUSDT", "price": 100, "quote_volume": 50_000_000}]
    opened = engine.open_from_signal("BTCUSDT", "LONG", 100.0, 99.0, 104.0)
    assert opened is not None
    qty = float(opened["qty"])
    assert abs((opened["entry"] - opened["stop"]) * qty - 0.20) < 0.02
    assert abs((opened["take"] - opened["entry"]) * qty - 0.60) < 0.02
