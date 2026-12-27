from trend_bot.keys import KeyStore
from trend_bot.live import _floor_step

def test_fill_rebuilds_one_r_from_the_fill():
    from trend_bot.safety import fill_still_open, levels_from_fill, price_in_zone

    assert price_in_zone(100.2, 100.0, 100.25)
    assert not price_in_zone(100.3, 100.0, 100.25)

    stop, take = levels_from_fill("LONG", 100.0, 0.01)
    assert stop == 99.0
    assert take == 101.0
    assert fill_still_open("LONG", 100.2, 99.0, 101.0)
    assert not fill_still_open("LONG", 98.9, 99.0, 101.0)
    stop, take = levels_from_fill("SHORT", 100.0, 0.01)
    assert stop == 101.0
    assert take == 99.0
    stop, take = levels_from_fill("LONG", 100.0, 0.01, 2.0)
    assert stop == 99.0
    assert take == 102.0


def test_reduced_long_skips_when_binance_minimum_would_raise_risk(tmp_path):
    from trend_bot.live import LiveBook

    class FakeClient:
        def account(self):
            return {"totalWalletBalance": 100, "availableBalance": 100}

        def positions(self):
            return []

        def filters(self, symbol):
            return {"step": "1", "tick": "0.00001", "min_qty": 1, "min_notional": 5}

        def set_isolated(self, symbol):
            raise AssertionError("must not place a wide-stop long below the risk cap")

        def set_leverage(self, symbol, leverage):
            raise AssertionError("must not place a wide-stop long below the risk cap")

        def market_order(self, *args, **kwargs):
            raise AssertionError("must not place a wide-stop long below the risk cap")

    book = LiveBook(tmp_path / "live.json", leverage=10, margin_usdt=3, max_open=6)
    book.client = FakeClient()
    opened = book.open_trade(
        {
            "symbol": "SKYAIUSDT",
            "side": "LONG",
            "entry": 0.12,
            "stop": 0.106,
            "take": 0.148,
            "rr": 2,
            "size_scale": 0.11,
            "quote_volume": 50_000_000,
            "reason": "test",
        }
    )
    assert opened is None
    assert "below Binance minimum" in book.last_error


def test_open_trade_resets_stop_and_target_from_fill(tmp_path):
    from trend_bot.live import LiveBook

    class FakeClient:
        def __init__(self):
            self.protect = []

        def account(self):
            return {"totalWalletBalance": 100, "availableBalance": 100}

        def positions(self):
            return []

        def filters(self, symbol):
            return {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5}

        def set_isolated(self, symbol):
            return None

        def set_leverage(self, symbol, leverage):
            return None

        def limit_ioc(self, symbol, side, qty, price):
            return {"avgPrice": "100.2", "executedQty": qty}

        def market_order(self, *args, **kwargs):
            raise AssertionError("new entry must not use a market order")

        def close_protect(self, symbol, side, price, kind):
            self.protect.append((kind, float(price)))

    book = LiveBook(tmp_path / "live.json", leverage=10, margin_usdt=3, max_open=6)
    client = FakeClient()
    book.client = client
    book.wallet = 100
    book.available = 100
    opened = book.open_trade(
        {
            "symbol": "BTCUSDT",
            "side": "LONG",
            "entry": 100.0,
            "stop": 99.0,
            "take": 101.0,
            "rr": 1.0,
            "quote_volume": 50_000_000,
            "zone_low": 99.9,
            "zone_high": 100.3,
            "reason": "Daily VWAP cross up · target 1R",
        }
    )
    assert opened is not None
    assert opened["entry"] == 100.2
    # 1% planned stop, rebuilt from the fill: 100.2 * 0.99 and 100.2 * 1.01
    assert opened["stop"] == 99.19
    assert opened["take"] == 101.20
    assert ("STOP_MARKET", 99.19) in client.protect
    assert ("TAKE_PROFIT_MARKET", 101.20) in client.protect


def test_top_movers_picks_gainers_and_losers():
    from trend_bot.binance import BinancePublic

    import threading

    api = BinancePublic.__new__(BinancePublic)
    api._cache_lock = threading.Lock()
    api._ticker_cache = None
    api.crypto_perps = lambda: {"AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT", "EEEUSDT"}
    api._get = lambda path: [
        {"symbol": "AAAUSDT", "lastPrice": "1", "priceChangePercent": "12", "quoteVolume": "25000000"},
        {"symbol": "BBBUSDT", "lastPrice": "1", "priceChangePercent": "8", "quoteVolume": "25000000"},
        {"symbol": "CCCUSDT", "lastPrice": "1", "priceChangePercent": "-3", "quoteVolume": "25000000"},
        {"symbol": "DDDUSDT", "lastPrice": "1", "priceChangePercent": "-9", "quoteVolume": "25000000"},
        {"symbol": "EEEUSDT", "lastPrice": "1", "priceChangePercent": "40", "quoteVolume": "15000000"},
        {"symbol": "NVDAUSDT", "lastPrice": "1", "priceChangePercent": "50", "quoteVolume": "90000000"},
    ]
    rows = api.top_movers(1)
    assert [r["symbol"] for r in rows] == ["AAAUSDT", "DDDUSDT"]
    assert [r["bucket"] for r in rows] == ["GAINER", "LOSER"]


def test_logo_asset_names_and_fallback(tmp_path):
    from trend_bot.logos import LogoStore, base_asset

    assert base_asset("HOMEUSDT") == "HOME"
    assert base_asset("1000PEPEUSDT") == "1000PEPE"
    store = LogoStore(tmp_path / "logos")
    store._download = lambda asset: (None, "", "")
    data, mime = store.get("NOLOGOCOINUSDT")
    assert mime == "image/svg+xml"
    assert b"NOLO" in data


def test_live_book_allows_eight_open_trades(tmp_path):
    from trend_bot.live import LiveBook

    book = LiveBook(tmp_path / "live.json")
    assert book.max_open == 8
    assert book.margin_usdt == 3
    assert book.leverage == 10

    class FakeClient:
        def account(self):
            return {"totalWalletBalance": 100, "availableBalance": 100}

        def positions(self):
            return [
                {"symbol": f"P{i}USDT", "positionAmt": "1", "entryPrice": "1", "markPrice": "1", "unRealizedProfit": "0"}
                for i in range(8)
            ]

        def market_order(self, *args, **kwargs):
            raise AssertionError("must not open a ninth trade")

    book.client = FakeClient()
    book.wallet = 100
    book.available = 100
    book.state["open"] = [{"symbol": f"P{i}USDT", "side": "LONG", "entry": 1, "qty": 1, "mark": 1} for i in range(8)]
    opened = book.open_trade({
        "symbol": "NEWUSDT",
        "side": "LONG",
        "entry": 1.0,
        "stop": 0.99,
        "take": 1.01,
        "rr": 1.0,
        "quote_volume": 50_000_000,
        "reason": "test",
    })
    assert opened is None
    assert len(book.state["open"]) == 8


def test_sync_marks_updates_exchange_pnl_without_closing(tmp_path):
    from trend_bot.live import LiveBook

    book = LiveBook(tmp_path / "live.json")
    book.client = type("Client", (), {})()
    book.state["open"] = [{
        "symbol": "ARBUSDT",
        "side": "SHORT",
        "entry": 1.0,
        "mark": 1.0,
        "qty": 10,
        "unrealized": 0.0,
    }]

    def positions():
        return [{
            "symbol": "ARBUSDT",
            "positionAmt": "-10",
            "entryPrice": "1.02",
            "markPrice": "1.01",
            "unRealizedProfit": "0.1",
        }]

    book.client.positions = positions
    assert book.sync_marks() is True
    pos = book.snapshot()["open"][0]
    assert pos["entry"] == 1.02
    assert pos["mark"] == 1.01
    assert pos["unrealized"] == 0.1
    assert book.snapshot()["unrealized"] == 0.1

    book.client.positions = lambda: []
    assert book.sync_marks() is False
    assert len(book.snapshot()["open"]) == 1


def test_closed_signal_cannot_reenter_until_setup_resets(tmp_path):
    from trend_bot.live import LiveBook

    book = LiveBook(tmp_path / "live.json")
    book.state["closed"] = [{
        "symbol": "BCHUSDT",
        "side": "SHORT",
        "why": "EXCHANGE",
        "closed_at": 1,
    }]
    book.seed_reentry_blocks()
    assert book.blocked_same_side("BCHUSDT", "SHORT") is True
    book.note_signal("BCHUSDT", "SHORT")
    assert book.blocked_same_side("BCHUSDT", "SHORT") is True
    book.note_signal("BCHUSDT", "WAIT")
    assert book.blocked_same_side("BCHUSDT", "SHORT") is False

    book.state["open"] = [{"symbol": "ADAUSDT", "side": "SHORT", "entry": 1, "qty": 1, "mark": 1}]
    book._block_reentry(book.state["open"][0], "MANUAL")
    assert book.blocked_same_side("ADAUSDT", "SHORT") is True
    book.note_signal("ADAUSDT", "LONG")
    assert book.blocked_same_side("ADAUSDT", "SHORT") is False

    book.state["open"] = [{"symbol": "BNBUSDT", "side": "LONG", "entry": 1, "qty": 1, "mark": 1}]
    book._block_reentry(book.state["open"][0], "SIGNAL")
    assert book.blocked_same_side("BNBUSDT", "LONG") is False
    book.state["reentry_block"]["BNBUSDT"] = {"side": "LONG", "why": "SIGNAL"}
    book.drop_signal_blocks()
    assert book.blocked_same_side("BNBUSDT", "LONG") is False


def test_only_a_new_signal_can_open(tmp_path):
    from trend_bot.live import LiveBook

    book = LiveBook(tmp_path / "live.json")
    book.remember_signals([
        {"symbol": "SKYAIUSDT", "side": "LONG"},
        {"symbol": "HOMEUSDT", "side": "WAIT"},
    ])
    assert book.is_new_signal("SKYAIUSDT", "LONG") is False
    assert book.is_new_signal("HOMEUSDT", "LONG") is True
    book.remember_signals([{"symbol": "HOMEUSDT", "side": "LONG"}])
    assert book.is_new_signal("HOMEUSDT", "LONG") is True
    assert book.state["signal_new"]["HOMEUSDT"]["until"] > 0
    book.state["signal_new"]["HOMEUSDT"]["until"] = 0
    assert book.is_new_signal("HOMEUSDT", "LONG") is False
    book.remember_signals([{"symbol": "HOMEUSDT", "side": "WAIT"}])
    assert book.is_new_signal("HOMEUSDT", "LONG") is True

    fresh = LiveBook(tmp_path / "fresh.json")
    assert fresh.is_new_signal("SKYAIUSDT", "LONG") is False
    fresh.remember_signals([{"symbol": "SKYAIUSDT", "side": "LONG"}])
    assert fresh.is_new_signal("SKYAIUSDT", "LONG") is False
    fresh.state["signal_rule"] = "old"
    fresh.save()
    again = LiveBook(tmp_path / "fresh.json")
    assert again.state["signal_seen_ready"] is False
    assert again.is_new_signal("SKYAIUSDT", "LONG") is False


def test_trade_priority_prefers_higher_volume():
    from trend_bot.engine import signal_volume

    signals = [
        {"symbol": "LOWUSDT", "quote_volume": 12_000_000, "change_pct": 18},
        {"symbol": "HIGHUSDT", "quote_volume": 80_000_000, "change_pct": 2},
        {"symbol": "MIDUSDT", "quote_volume": 25_000_000, "change_pct": 9},
    ]
    ordered = sorted(signals, key=signal_volume, reverse=True)
    assert [row["symbol"] for row in ordered] == ["HIGHUSDT", "MIDUSDT", "LOWUSDT"]


def test_opposite_close_can_open_the_new_side_on_the_same_scan(tmp_path):
    from trend_bot.live import LiveBook

    class FakeClient:
        def __init__(self):
            self.amt = 0.0

        def account(self):
            return {"totalWalletBalance": 100, "availableBalance": 100}

        def positions(self):
            if abs(self.amt) <= 0:
                return []
            return [{"symbol": "BTCUSDT", "positionAmt": self.amt, "entryPrice": 100.0, "markPrice": 100.0}]

        def filters(self, symbol):
            return {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5}

        def set_isolated(self, symbol):
            return None

        def set_leverage(self, symbol, leverage):
            return None

        def cancel_all(self, symbol):
            return None

        def limit_ioc(self, symbol, side, qty, price):
            qty = float(qty)
            self.amt = qty if side == "BUY" else -qty
            return {"avgPrice": "100.0", "executedQty": qty}

        def market_order(self, symbol, side, qty, reduce_only=False):
            if not reduce_only:
                raise AssertionError("new entry must not use a market order")
            self.amt = 0.0
            return {"avgPrice": "100.0"}

        def close_protect(self, symbol, side, price, kind):
            return None

    book = LiveBook(tmp_path / "live.json", leverage=10, margin_usdt=3, max_open=8)
    book.client = FakeClient()
    book.wallet = 100
    book.available = 100
    opened = book.open_trade({
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry": 100.0,
        "stop": 99.0,
        "take": 102.0,
        "rr": 1.0,
        "quote_volume": 50_000_000,
        "zone_low": 99.9,
        "zone_high": 100.1,
        "reason": "LONG · hammer rejected support",
        "pattern": "hammer",
    })
    assert opened is not None
    closed = book.close_symbol("BTCUSDT", "SIGNAL")
    assert closed is not None
    assert book.blocked_same_side("BTCUSDT", "SHORT") is False
    reversed_trade = book.open_trade({
        "symbol": "BTCUSDT",
        "side": "SHORT",
        "entry": 100.0,
        "stop": 101.0,
        "take": 98.0,
        "rr": 1.0,
        "quote_volume": 50_000_000,
        "zone_low": 99.9,
        "zone_high": 100.1,
        "reason": "SHORT · bearish engulfing rejected resistance",
        "pattern": "bearish engulfing",
    })
    assert reversed_trade is not None
    assert reversed_trade["side"] == "SHORT"
    assert book.snapshot()["open"][0]["side"] == "SHORT"


def test_trade_does_not_close_on_wait_or_a_pattern_alone():
    from pathlib import Path

    source = Path("trend_bot/engine.py").read_text()
    scan = source.split("def _scan")[1].split("def _sync_book")[0]
    assert "close_symbol" not in scan
    assert "profit_swing_break" not in scan
    assert "reverse_trade" not in source
    assert "opposite_reversal" not in source
    assert "Open trade stays on its own stop and target." in scan


def test_opposite_wait_resets_when_the_signal_returns(tmp_path):
    from trend_bot.live import LiveBook

    book = LiveBook(tmp_path / "live.json")
    book.state["open"] = [{"symbol": "ARBUSDT", "side": "SHORT", "entry": 1, "qty": 1, "mark": 1}]
    started = book.mark_opposite("ARBUSDT", 1000)
    assert started == 1000
    assert book.mark_opposite("ARBUSDT", 1060) == 1000
    book.clear_opposite("ARBUSDT")
    assert "opposite_since" not in book.state["open"][0]
    assert book.mark_opposite("ARBUSDT", 1200) == 1200


def test_new_trades_require_20m_quote_volume():
    from trend_bot.live import MIN_TRADE_QUOTE_VOLUME

    assert MIN_TRADE_QUOTE_VOLUME == 20_000_000


def test_restart_keeps_a_four_hour_pending_setup_until_it_expires(tmp_path, monkeypatch):
    from trend_bot.engine import Engine
    from trend_bot.four_hour import breakout
    from trend_bot.live import LiveBook

    confirmed = 1_783_468_800
    assert confirmed % 14400 == 0
    mother = {"time": confirmed - 3 * 14400, "open": 98, "high": 100, "low": 97, "close": 99}
    inside = {"time": confirmed - 2 * 14400, "open": 98.5, "high": 99.5, "low": 97.5, "close": 99}
    bar = {"time": confirmed - 14400, "open": 99, "high": 100.4, "low": 98.8, "close": 100.2}
    plan = breakout("BTCUSDT", [mother, inside, bar], confirmed + 90)
    path = tmp_path / "live.json"
    book = LiveBook(path)
    book.save_setup(plan.as_setup(30_000_000))
    engine = Engine.__new__(Engine)
    engine.book = LiveBook(path)
    engine.last_error = ""
    engine._day_volume = {}
    engine._day_bars = {}
    engine._day_lock = __import__("threading").Lock()
    engine._seed_bucket = 0
    engine._seed_used = 0

    class Api:
        def last_price(self, symbol):
            return 100.1

        def klines(self, symbol, interval, limit=250, max_age=None):
            if limit >= 1500 or limit == 5:
                rows = []
                start = confirmed - 1440 * 60
                count = 1440 if limit >= 1500 else limit
                if limit < 1500:
                    start = confirmed + 90 - count * 60
                for i in range(count):
                    rows.append({"time": start + i * 60, "open": 100.1, "high": 100.1, "low": 100.1, "close": 100.1, "quote_volume": 20000})
                return rows
            return [{"time": confirmed + 60, "open": 100.1, "high": 100.15, "low": 100.05, "close": 100.1, "quote_volume": 1}]

    engine.api = Api()
    monkeypatch.setattr("trend_bot.engine.time.time", lambda: confirmed + 120)
    engine._review_four_hour()
    assert "BTCUSDT" in engine.book.pending_setups()
    monkeypatch.setattr("trend_bot.engine.time.time", lambda: plan.expires)
    engine._review_four_hour()
    assert engine.book.pending_setups() == {}
    assert LiveBook(path).pending_setups() == {}


def test_scan_closes_from_the_fifteen_minute_side():
    from pathlib import Path

    source = Path("trend_bot/engine.py").read_text()
    scan = source.split("def _scan")[1].split("def _sync_book")[0]
    assert 'klines(symbol, "4h"' in source
    assert "close_side" not in scan
    assert "_issue_four_hour" in scan
    assert "_try_four_hour_entries" in scan


def test_chart_shows_the_plan_panel_and_hides_trade_lines():
    from pathlib import Path

    script = Path("trend_bot/static/app.js").read_text()
    page = Path("trend_bot/static/index.html").read_text()
    assert 'id="chartPlan"' in page
    assert 'class="chart-stage"' in page
    assert page.index('id="chart"') < page.index('id="chartPlan"')
    assert "app.js?v=111" in page
    assert "app.css?v=43" in page
    assert "renderChartPlan" in script
    assert 'id="chartVerdict"' in page
    assert page.index('id="chartVerdict"') < page.index('id="chart"')
    css = Path("trend_bot/static/app.css").read_text()
    assert "position: absolute" not in css.split(".chart-plan {")[1].split(".plan-top")[0]
    assert "grid-template-columns: minmax(0, 1fr) 248px" not in css
    assert ".chart-stage {\n  display: block;" in css
    assert 'addPriceLine(plan.entry' not in script
    assert 'addPriceLine(plan.stop' not in script
    assert 'addPriceLine(plan.take' not in script
    assert '"SL"' not in script
    assert '"TP"' not in script
    assert "lg-sl" not in page
    assert "lg-tp" not in page


def test_order_recheck_aborts_when_the_current_price_fails_the_plan(tmp_path):
    from trend_bot.live import LiveBook

    class FakeClient:
        def __init__(self):
            self.orders = 0

        def account(self):
            return {"totalWalletBalance": 100, "availableBalance": 100}

        def positions(self):
            return []

        def filters(self, symbol):
            return {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5}

        def set_isolated(self, symbol):
            return None

        def set_leverage(self, symbol, leverage):
            return None

        def market_order(self, *args, **kwargs):
            self.orders += 1
            return {"avgPrice": "100.2"}

        def close_protect(self, symbol, side, price, kind):
            return None

    book = LiveBook(tmp_path / "live.json", leverage=10, margin_usdt=3, max_open=8)
    client = FakeClient()
    book.client = client
    book.wallet = 100
    book.available = 100
    book.entry_guard = lambda signal: None
    opened = book.open_trade(
        {
            "symbol": "BTCUSDT",
            "side": "LONG",
            "entry": 100.0,
            "stop": 99.0,
            "take": 101.0,
            "rr": 1.0,
            "quote_volume": 50_000_000,
            "reason": "plan passed",
        }
    )
    assert opened is None
    assert client.orders == 0
    assert "entry aborted" in book.last_error


def test_order_recheck_uses_the_fresh_price_and_stop(tmp_path):
    from trend_bot.live import LiveBook

    class FakeClient:
        def __init__(self):
            self.protect = []
            self.qty = None

        def account(self):
            return {"totalWalletBalance": 100, "availableBalance": 100}

        def positions(self):
            return []

        def filters(self, symbol):
            return {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5}

        def set_isolated(self, symbol):
            return None

        def set_leverage(self, symbol, leverage):
            return None

        def limit_ioc(self, symbol, side, qty, price):
            self.qty = qty
            return {"avgPrice": "100.4", "executedQty": qty}

        def market_order(self, symbol, side, qty, reduce_only=False):
            raise AssertionError("new entry must not use a market order")

        def close_protect(self, symbol, side, price, kind):
            self.protect.append((kind, float(price)))

    book = LiveBook(tmp_path / "live.json", leverage=10, margin_usdt=3, max_open=8)
    client = FakeClient()
    book.client = client
    book.wallet = 100
    book.available = 100

    def guard(signal):
        fresh = dict(signal)
        fresh.update({"entry": 100.4, "stop": 99.4, "take": 101.4, "entry_ok": True, "side": "LONG", "rr": 1.0})
        return fresh

    book.entry_guard = guard
    opened = book.open_trade(
        {
            "symbol": "BTCUSDT",
            "side": "LONG",
            "entry": 100.0,
            "stop": 99.0,
            "take": 101.0,
            "rr": 1.0,
            "quote_volume": 50_000_000,
            "zone_low": 100.3,
            "zone_high": 100.5,
            "reason": "plan passed",
        }
    )
    assert opened is not None
    assert opened["entry"] == 100.4
    # Fresh plan stop is 1.0 below 100.4, rebuilt from the fill.
    assert opened["stop"] == 99.4
    assert opened["take"] == 101.4


def test_pending_setup_survives_restart_and_rejects_a_duplicate(tmp_path):
    from trend_bot.live import LiveBook

    path = tmp_path / "live.json"
    book = LiveBook(path)
    setup = {"symbol": "BTCUSDT", "side": "LONG", "zone_low": 100.0, "zone_high": 100.2, "expires_at": 10}
    assert book.save_setup(setup) is True
    assert book.save_setup(setup) is False
    again = LiveBook(path)
    pending = again.pending_setups()
    assert list(pending) == ["BTCUSDT"]
    assert pending["BTCUSDT"]["zone_high"] == 100.2
    again.drop_setup("BTCUSDT", "expired")
    assert LiveBook(path).pending_setups() == {}


def _zone_book(tmp_path, client):
    from trend_bot.live import LiveBook

    book = LiveBook(tmp_path / "live.json", leverage=10, margin_usdt=3, max_open=8)
    book.client = client
    book.wallet = 100
    book.available = 100
    book.entry_guard = lambda signal: signal
    return book


class _ZoneClient:
    def __init__(self, fill="100.2", executed="0.3", fail=False):
        self.fill = fill
        self.executed = executed
        self.fail = fail
        self.limits = []
        self.closes = []
        self.protect = []
        self.held = []

    def account(self):
        return {"totalWalletBalance": 100, "availableBalance": 100}

    def positions(self):
        return list(self.held)

    def filters(self, symbol):
        return {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5}

    def set_isolated(self, symbol):
        return None

    def set_leverage(self, symbol, leverage):
        return None

    def limit_ioc(self, symbol, side, qty, price):
        self.limits.append((side, price))
        if self.fail:
            raise RuntimeError("order rejected")
        if float(self.executed or 0) > 0:
            amt = float(self.executed) if side == "BUY" else -float(self.executed)
            self.held = [{"symbol": symbol, "positionAmt": amt, "entryPrice": float(self.fill or 0), "markPrice": float(self.fill or 0)}]
        return {"avgPrice": self.fill, "executedQty": self.executed}

    def market_order(self, symbol, side, qty, reduce_only=False):
        self.closes.append((side, reduce_only))
        if reduce_only:
            self.held = []
        return {"avgPrice": self.fill}

    def close_protect(self, symbol, side, price, kind):
        self.protect.append(kind)

    def cancel_all(self, symbol):
        return None

    def trade_fees(self, symbol, start_ms):
        return 0.02


def _zone_signal(entry=100.2):
    return {
        "symbol": "BTCUSDT",
        "side": "LONG",
        "entry": entry,
        "stop": 99.0,
        "take": 102.0,
        "rr": 1.0,
        "quote_volume": 50_000_000,
        "zone_low": 100.0,
        "zone_high": 100.25,
        "support": 100.0,
        "resistance": 104.0,
        "pattern_time": 1_000,
        "pattern_tf": "15m",
        "reason": "plan passed",
    }


def test_zone_order_does_not_send_when_price_is_outside_the_zone(tmp_path):
    client = _ZoneClient()
    book = _zone_book(tmp_path, client)
    assert book.open_trade(_zone_signal(100.3)) is None
    assert client.limits == []
    assert book.snapshot()["open"] == []


def test_zone_limit_fill_inside_the_zone_opens_once(tmp_path):
    client = _ZoneClient(fill="100.2", executed="0.299")
    book = _zone_book(tmp_path, client)
    opened = book.open_trade(_zone_signal(100.2))
    assert opened is not None
    assert opened["entry"] == 100.2
    assert client.limits == [("BUY", "100.25")]
    assert "STOP_MARKET" in client.protect


def test_zone_fill_outside_the_zone_is_closed_and_not_kept(tmp_path):
    client = _ZoneClient(fill="100.4", executed="0.3")
    book = _zone_book(tmp_path, client)
    assert book.open_trade(_zone_signal(100.2)) is None
    assert client.closes == [("SELL", True)]
    assert book.snapshot()["open"] == []
    assert "fill left the entry zone" in book.last_error


def test_zone_order_failure_leaves_no_open_trade(tmp_path):
    client = _ZoneClient(fail=True)
    book = _zone_book(tmp_path, client)
    book.save_setup({"symbol": "BTCUSDT", "side": "LONG", "zone_low": 100.0, "zone_high": 100.25})
    assert book.open_trade(_zone_signal(100.2)) is None
    assert book.snapshot()["open"] == []
    assert "BTCUSDT" in book.pending_setups()
    assert "order rejected" in book.last_error


def test_unfilled_zone_limit_does_not_open(tmp_path):
    client = _ZoneClient(executed="0")
    book = _zone_book(tmp_path, client)
    assert book.open_trade(_zone_signal(100.2)) is None
    assert book.snapshot()["open"] == []
    assert "did not fill" in book.last_error


def test_zone_boundaries_volume_and_max_open_are_checked_before_the_order(tmp_path):
    inside = _ZoneClient(fill="100.25", executed="0.299")
    book = _zone_book(tmp_path, inside)
    opened = book.open_trade(_zone_signal(100.25))
    assert opened is not None
    assert opened["entry"] == 100.25
    assert inside.limits == [("BUY", "100.25")]

    low = _ZoneClient(fill="100.0", executed="0.3")
    book = _zone_book(tmp_path / "low", low)
    assert book.open_trade(_zone_signal(100.0)) is not None
    assert low.limits == [("BUY", "100.25")]

    quiet = _ZoneClient()
    book = _zone_book(tmp_path / "quiet", quiet)
    thin = _zone_signal(100.2)
    thin["quote_volume"] = 1_000_000
    assert book.open_trade(thin) is None
    assert quiet.limits == []

    full = _ZoneClient()
    full.held = [
        {"symbol": f"C{i}USDT", "positionAmt": 1, "entryPrice": 1, "markPrice": 1}
        for i in range(8)
    ]
    book = _zone_book(tmp_path / "full", full)
    book.state["open"] = [
        {"symbol": f"C{i}USDT", "side": "LONG", "entry": 1, "qty": 1, "mark": 1}
        for i in range(8)
    ]
    assert book.open_trade(_zone_signal(100.2)) is None
    assert full.limits == []

    again = _ZoneClient()
    book = _zone_book(tmp_path / "dup", again)
    assert book.open_trade(_zone_signal(100.2)) is not None
    assert book.open_trade(_zone_signal(100.2)) is None
    assert len(again.limits) == 1


def test_short_zone_limit_stays_on_the_zone_floor(tmp_path):
    client = _ZoneClient(fill="99.8", executed="0.3")
    book = _zone_book(tmp_path, client)
    opened = book.open_trade({
        "symbol": "BTCUSDT",
        "side": "SHORT",
        "entry": 99.8,
        "stop": 101.0,
        "take": 98.0,
        "rr": 1.0,
        "quote_volume": 50_000_000,
        "zone_low": 99.75,
        "zone_high": 100.0,
        "reason": "plan passed",
    })
    assert opened is not None
    assert client.limits == [("SELL", "99.75")]
    assert opened["entry"] == 99.8


def test_missing_zone_fill_price_closes_the_position(tmp_path):
    client = _ZoneClient(fill="0", executed="0.3")
    book = _zone_book(tmp_path, client)
    assert book.open_trade(_zone_signal(100.2)) is None
    assert client.closes == [("SELL", True)]
    assert book.snapshot()["open"] == []
    assert "zone fill price missing" in book.last_error


def test_zone_fill_close_failure_is_reported(tmp_path):
    client = _ZoneClient(fill="100.4", executed="0.3")

    def boom(symbol, side, qty, reduce_only=False):
        raise RuntimeError("close rejected")

    client.market_order = boom
    book = _zone_book(tmp_path, client)
    assert book.open_trade(_zone_signal(100.2)) is None
    assert book.snapshot()["open"] == []
    assert "close failed" in book.last_error


def test_confirm_zone_entry_requires_the_zone_and_room_at_the_live_price(tmp_path, monkeypatch):
    from trend_bot.engine import Engine
    from trend_bot.four_hour import breakout
    from trend_bot.live import LiveBook

    minute = 1_783_468_800 + 120
    now = minute + 2
    monkeypatch.setattr("trend_bot.engine.time.time", lambda: now)
    confirmed = minute - 120
    hour = 14400
    mother = {"time": confirmed - 3 * hour, "open": 98, "high": 100, "low": 97, "close": 99}
    inside = {"time": confirmed - 2 * hour, "open": 98.5, "high": 99.5, "low": 97.5, "close": 99}
    bar = {"time": confirmed - hour, "open": 99, "high": 100.4, "low": 98.8, "close": 100.2}
    plan = breakout("BTCUSDT", [mother, inside, bar], confirmed + 90)
    assert plan is not None

    class FakeApi:
        def __init__(self, price):
            self.price = price

        def last_price(self, symbol):
            return self.price

        def klines(self, symbol, interval, limit=250, max_age=None):
            rows = []
            start = minute - (limit - 1) * 60
            for i in range(limit):
                rows.append({"time": start + i * 60, "open": self.price, "high": self.price, "low": self.price, "close": self.price, "quote_volume": 20000})
            return rows

    setup = plan.as_setup(20_000_000)
    setup["confirmed"] = now - 90
    setup["confirm_close_at"] = now - 90
    setup["expires_at"] = now + 600
    engine = Engine.__new__(Engine)
    engine.last_error = ""
    engine.started_at = now - 3600
    engine.book = LiveBook(tmp_path / "live.json")
    engine._day_volume = {}
    engine._day_bars = {}
    engine._day_lock = __import__("threading").Lock()
    engine._seed_bucket = 0
    engine._seed_used = 0
    engine._entry_minutes = set()
    engine._exchange_sample = None
    engine._pending_entry_minute = 0

    class MarkApi(FakeApi):
        def mark_price(self, symbol):
            return self.price

    engine.api = MarkApi(100.3)
    assert engine.confirm_zone_entry(setup) is None

    engine.api = MarkApi(99.9)
    engine._entry_minutes.clear()
    setup.pop("entry_minute", None)
    assert engine.confirm_zone_entry(setup) is None

    engine.api = MarkApi(100.1)
    engine._entry_minutes.clear()
    setup.pop("entry_minute", None)
    checked = engine.confirm_zone_entry(setup)
    assert checked is not None
    assert checked["entry"] == 100.1
    assert checked["stop"] == plan.stop
    assert checked["fixed_stop"] is True
    assert checked["size_price"] == plan.high


def test_ioc_ack_without_fill_fields_is_resolved_before_the_zone_check(tmp_path):
    from trend_bot.live import BinanceSigned, LiveBook

    client = BinanceSigned.__new__(BinanceSigned)
    calls = []

    def capture(method, path, params, protect=False):
        calls.append((method, path, dict(params)))
        if method == "POST":
            return {"orderId": 77, "status": "NEW", "executedQty": "0", "avgPrice": "0"}
        return {"orderId": 77, "status": "EXPIRED", "executedQty": "44", "avgPrice": "0.3714341", "cumQuote": "16.3431"}

    client._request = capture
    resolved = client.limit_ioc("FRAXUSDT", "SELL", "44", "0.3714")
    assert calls[0][2]["newOrderRespType"] == "RESULT"
    assert calls[1][0] == "GET"
    assert resolved["executedQty"] == "44"
    assert resolved["avgPrice"] == "0.3714341"

    class AckThenFill(_ZoneClient):
        def limit_ioc(self, symbol, side, qty, price):
            self.limits.append((side, price))
            self.held = [{"symbol": symbol, "positionAmt": -44, "entryPrice": 0.3714341, "markPrice": 0.3714341}]
            return {"avgPrice": "0.3714341", "executedQty": "44"}

        def filters(self, symbol):
            return {"step": "1", "tick": "0.0001", "min_qty": 1, "min_notional": 5}

    book = LiveBook(tmp_path / "live.json", leverage=10, margin_usdt=3, max_open=8)
    fake = AckThenFill(fill="0.3714341", executed="44")
    book.client = fake
    book.wallet = 100
    book.available = 100
    book.entry_guard = lambda signal: signal
    signal = {
        "symbol": "FRAXUSDT",
        "side": "SHORT",
        "entry": 0.3714,
        "stop": 0.3736,
        "take": 0.3673,
        "rr": 1.0,
        "quote_volume": 50_000_000,
        "zone_low": 0.3714,
        "zone_high": 0.3714,
        "support": 0.3568,
        "resistance": 0.3714,
        "pattern_time": 1_000,
        "reason": "plan passed",
    }
    assert book.open_trade(signal) is None
    assert fake.closes == [("BUY", True)]
    assert book.snapshot()["open"] == []
    assert book.snapshot()["closed"][0]["cause"] == "fill left the entry zone"


def test_floor_step_and_key_mask(tmp_path):
    assert _floor_step(1.239, "0.01") == "1.23"
    store = KeyStore(tmp_path / "keys.json")
    store.save("ABCD1234KEY", "SECRETVALUE")
    pub = store.public()
    assert pub["configured"] is True
    assert "SECRET" not in str(pub)
    assert pub["api_key_masked"].startswith("ABCD")


def test_missing_zone_cannot_open_a_market_entry(tmp_path):
    client = _ZoneClient()
    book = _zone_book(tmp_path, client)
    signal = _zone_signal(100.2)
    signal.pop("zone_low")
    signal.pop("zone_high")
    assert book.open_trade(signal) is None
    assert client.limits == []
    assert client.closes == []
    assert "entry zone missing" in book.last_error
    assert book.open_trade(signal, replace=True) is None
    assert client.limits == []


def test_outside_zone_fill_is_journaled_and_the_setup_is_consumed(tmp_path):
    client = _ZoneClient(fill="100.4", executed="0.3")
    book = _zone_book(tmp_path, client)
    assert book.open_trade(_zone_signal(100.2)) is None
    closed = book.snapshot()["closed"]
    assert len(closed) == 1
    assert closed[0]["why"] == "ZONE"
    assert closed[0]["cause"] == "fill left the entry zone"
    assert closed[0]["fees"] == 0.02
    assert book.setup_consumed(_zone_signal(100.2)) is True
    assert book.open_trade(_zone_signal(100.2)) is None
    assert len(client.limits) == 1


def test_missing_fill_price_journals_and_does_not_retry(tmp_path):
    client = _ZoneClient(fill="0", executed="0.3")
    book = _zone_book(tmp_path, client)
    assert book.open_trade(_zone_signal(100.2)) is None
    closed = book.snapshot()["closed"]
    assert closed[0]["cause"] == "zone fill price missing"
    assert book.setup_consumed(_zone_signal()) is True
    assert book.open_trade(_zone_signal(100.2)) is None
    assert len(client.limits) == 1


def test_actual_fill_on_the_zone_edge_is_kept_and_just_outside_is_closed(tmp_path):
    edge = _ZoneClient(fill="100.25", executed="0.299")
    book = _zone_book(tmp_path, edge)
    opened = book.open_trade(_zone_signal(100.25))
    assert opened is not None
    assert opened["entry"] == 100.25

    outside = _ZoneClient(fill="100.2500001", executed="0.3")
    book = _zone_book(tmp_path / "out", outside)
    assert book.open_trade(_zone_signal(100.2)) is None
    assert outside.closes == [("SELL", True)]
    assert book.snapshot()["open"] == []


def test_consumed_setup_stays_blocked_after_wait_and_restart(tmp_path):
    from trend_bot.live import LiveBook

    path = tmp_path / "live.json"
    client = _ZoneClient(fill="100.2", executed="0.299")
    book = _zone_book(tmp_path, client)
    book.path = path
    opened = book.open_trade(_zone_signal(100.2))
    assert opened is not None
    book.note_signal("BTCUSDT", "WAIT")
    assert book.setup_consumed(_zone_signal(100.2)) is True
    restarted = LiveBook(path)
    assert restarted.setup_consumed(_zone_signal(100.2)) is True
    fresh = _zone_signal(100.2)
    fresh["pattern_time"] = 2_000
    assert restarted.setup_consumed(fresh) is False
    moved = _zone_signal(100.2)
    moved["support"] = 100.4
    assert restarted.setup_consumed(moved) is False
    assert restarted.save_setup({**_zone_signal(100.2), "expires_at": 4_000_000_000}) is False


def test_pending_setup_is_dropped_when_the_same_setup_is_consumed(tmp_path):
    from trend_bot.engine import Engine

    client = _ZoneClient()
    book = _zone_book(tmp_path, client)
    book.consume_setup(_zone_signal())
    book.state["pending_setups"]["BTCUSDT"] = {
        "symbol": "BTCUSDT",
        "side": "LONG",
        "support": 100.0,
        "resistance": 104.0,
        "pattern_time": 1_000,
        "zone_low": 100.0,
        "zone_high": 100.25,
        "expires_at": 4_000_000_000,
    }
    engine = Engine.__new__(Engine)
    engine.book = book
    engine.last_error = ""
    engine._review_four_hour()
    assert book.pending_setups() == {}


def test_protective_failure_is_journaled_with_fees(tmp_path):
    client = _ZoneClient(fill="100.2", executed="0.3")

    def boom(symbol, side, price, kind):
        raise RuntimeError("protect rejected")

    client.close_protect = boom
    book = _zone_book(tmp_path, client)
    assert book.open_trade(_zone_signal(100.2)) is None
    closed = book.snapshot()["closed"]
    assert len(closed) == 1
    assert closed[0]["why"] == "PROTECT"
    assert "protect rejected" in closed[0]["cause"]
    assert closed[0]["fees"] == 0.02
    assert closed[0]["fee_source"] == "exchange"
    assert book.snapshot()["open"] == []
    assert book.setup_consumed(_zone_signal()) is True


def test_take_profit_uses_contract_price_and_stop_stays_on_mark():
    from trend_bot.live import BinanceSigned

    client = BinanceSigned.__new__(BinanceSigned)
    sent = []

    def capture(method, path, params, protect=False):
        sent.append(params)
        return {}

    client._request = capture
    client.close_protect("WLFIUSDT", "SELL", "0.006649", "TAKE_PROFIT_MARKET")
    client.close_protect("WLFIUSDT", "SELL", "0.006608", "STOP_MARKET")
    assert sent[0]["workingType"] == "CONTRACT_PRICE"
    assert sent[1]["workingType"] == "MARK_PRICE"


def test_duplicate_close_rows_are_not_counted_twice(tmp_path):
    from trend_bot.live import LiveBook

    book = LiveBook(tmp_path / "live.json")
    row = {"id": "DOTUSDT-1798221609", "symbol": "DOTUSDT", "side": "LONG", "pnl": -0.2, "r_multiple": -1, "why": "EXCHANGE"}
    book.state["closed"] = [row, {**row, "why": "MOVE"}, {"id": "OTHER-1", "symbol": "ADAUSDT", "pnl": 0.1, "r_multiple": 1}]
    stats = book.stats()
    assert stats["trades"] == 2
    assert stats["realized"] == -0.1
    shown = book.snapshot()["closed"]
    assert [item["id"] for item in shown] == ["DOTUSDT-1798221609", "OTHER-1"]
    book._remember_closed(row)
    assert len(book.state["closed"]) == 3


def test_concurrent_entries_send_only_one_order(tmp_path):
    import threading

    client = _ZoneClient(fill="100.2", executed="0.299")
    started = threading.Event()
    release = threading.Event()
    original = client.limit_ioc

    def slow(symbol, side, qty, price):
        started.set()
        release.wait(2)
        return original(symbol, side, qty, price)

    client.limit_ioc = slow
    book = _zone_book(tmp_path, client)
    results = []

    def run():
        results.append(book.open_trade(_zone_signal(100.2)))

    first = threading.Thread(target=run)
    first.start()
    assert started.wait(2)
    second = book.open_trade(_zone_signal(100.2))
    release.set()
    first.join(2)
    assert second is None
    assert sum(1 for item in results if item) == 1
    assert len(client.limits) == 1


def test_overlapping_scan_is_skipped(tmp_path):
    import threading
    from trend_bot.engine import Engine

    engine = Engine.__new__(Engine)
    engine.scan_lock = threading.Lock()
    engine.calls = 0

    def slow():
        engine.calls += 1

    engine._scan = slow
    engine.scan_lock.acquire()
    engine.scan()
    engine.scan_lock.release()
    assert engine.calls == 0
    engine.scan()
    assert engine.calls == 1


def test_pending_setups_are_serialized_without_secrets(tmp_path):
    from trend_bot.live import LiveBook, public_pending_setups

    book = LiveBook(tmp_path / "live.json")
    book.state["pending_setups"]["DOGEUSDT"] = {
        "symbol": "DOGEUSDT",
        "side": "LONG",
        "zone_low": 0.04987,
        "zone_high": 0.04987,
        "pattern": "bullish engulfing",
        "pattern_tf": "5m",
        "pattern_time": 1_798_226_400,
        "expires_at": 1_798_228_500,
        "reason": "plan passed",
        "api_secret": "SECRETVALUE",
    }
    rows = public_pending_setups(
        book.pending_setups(),
        [{"symbol": "DOGEUSDT", "price": 0.04995, "reason": "No trade. Chart structure is messy."}],
        now=1_798_227_000,
    )
    assert len(rows) == 1
    row = rows[0]
    assert row["symbol"] == "DOGEUSDT"
    assert row["side"] == "LONG"
    assert row["zone_low"] == 0.04987
    assert row["zone_high"] == 0.04987
    assert row["pattern_time"] == 1_798_226_400
    assert row["expires_at"] == 1_798_228_500
    assert row["status"] == "WAITING"
    assert "Waiting for price to enter the entry zone." in row["reason"]
    assert "Chart structure is messy" in row["reason"]
    assert "api_secret" not in row
    assert "SECRETVALUE" not in str(row)
    snap = book.snapshot()
    assert snap["pending_count"] == 1
    assert snap["open"] == []
    assert snap["pending_setups"][0]["symbol"] == "DOGEUSDT"
    assert "SECRETVALUE" not in str(snap)
    assert "api_secret" not in str(snap["pending_setups"])


def test_pending_setup_status_covers_zone_expiry_and_empty():
    from trend_bot.live import public_pending_setups

    setup = {
        "symbol": "FRAXUSDT",
        "side": "SHORT",
        "zone_low": 0.3711,
        "zone_high": 0.3714,
        "pattern": "shooting star",
        "pattern_tf": "15m",
        "pattern_time": 100,
        "expires_at": 200,
    }
    inside = public_pending_setups({"FRAXUSDT": setup}, [{"symbol": "FRAXUSDT", "price": 0.3712}], now=150)
    assert inside[0]["status"] == "IN ZONE"
    expired = public_pending_setups({"FRAXUSDT": setup}, [{"symbol": "FRAXUSDT", "price": 0.3712}], now=200)
    assert expired[0]["status"] == "EXPIRED"
    assert expired[0]["reason"].startswith("Pending setup expired.")
    assert public_pending_setups({}, [], now=150) == []


def test_dashboard_pending_view_escapes_and_does_not_count_as_live():
    from pathlib import Path

    script = Path("trend_bot/static/app.js").read_text()
    page = Path("trend_bot/static/index.html").read_text()
    assert 'id="pendingPanel"' in page
    assert "Pending Entry Zones" in page
    assert 'id="countPending"' in page
    assert 'id="pendingRows"' in page
    assert "not an open trade" in page
    assert "function renderPending" in script
    assert "No pending entry zone." in script
    assert "escapeHtml" in script
    assert "Asia/Dhaka" in script
    assert "state.open || []).length" in script
    assert "pending_setups" in script
    render = script.split("function render(state)")[1].split("function pickChartSymbol")[0]
    assert "renderPending(state)" in render
    assert 'openN").textContent = String((state.open || []).length)' in render
    assert "countLive" in render
    pending_fn = script.split("function renderPending")[1].split("function render(state)")[0]
    assert "escapeHtml(row.symbol)" in pending_fn
    assert "escapeHtml(row.reason" in pending_fn
    assert "LIVE" not in pending_fn


def test_chart_pending_zone_matches_engine_setup():
    from trend_bot.live import chart_pending_setup, public_pending_setups

    setup = {
        "symbol": "FRAXUSDT",
        "side": "SHORT",
        "zone_low": 0.3711,
        "zone_high": 0.3714,
        "support": 0.3698,
        "resistance": 0.3714,
        "pattern": "shooting star",
        "pattern_tf": "15m",
        "pattern_time": 1_798_226_400,
        "expires_at": 1_798_228_500,
        "api_secret": "SECRETVALUE",
    }
    signal = {"symbol": "FRAXUSDT", "price": 0.3700, "reason": "No trade. Plan step 5 failed."}
    row = chart_pending_setup({"FRAXUSDT": setup}, "FRAXUSDT", signal, now=1_798_227_000)
    public = public_pending_setups({"FRAXUSDT": setup}, [signal], now=1_798_227_000)[0]
    assert row["zone_low"] == public["zone_low"] == 0.3711
    assert row["zone_high"] == public["zone_high"] == 0.3714
    assert row["status"] == public["status"] == "WAITING"
    assert row["expires_at"] == public["expires_at"]
    assert row["pattern_time"] == public["pattern_time"]
    assert row["support"] == 0.3698
    assert row["resistance"] == 0.3714
    assert "api_secret" not in row
    assert "SECRETVALUE" not in str(row)
    assert chart_pending_setup({}, "FRAXUSDT", signal, now=1_798_227_000) is None
    inside = chart_pending_setup({"FRAXUSDT": setup}, "FRAXUSDT", {"symbol": "FRAXUSDT", "price": 0.3712}, now=1_798_227_000)
    assert inside["status"] == "IN ZONE"
    expired = chart_pending_setup({"FRAXUSDT": setup}, "FRAXUSDT", signal, now=1_798_228_500)
    assert expired["status"] == "EXPIRED"


def test_chart_shows_only_used_analysis_and_pending_zone():
    from pathlib import Path

    script = Path("trend_bot/static/app.js").read_text()
    page = Path("trend_bot/static/index.html").read_text()
    css = Path("trend_bot/static/app.css").read_text()
    source = Path("trend_bot/engine.py").read_text()
    assert 'id="zoneBands"' in page
    assert "Long entry zone" in script
    assert "Short entry zone" in script
    assert "4 Retest zone" in page
    assert "Day high / low" not in page
    assert "Trendline" not in page
    assert "Swing H / L" not in page
    assert 'id="chartPlan"' in page
    assert page.index('id="chart"') < page.index('id="chartPlan"')
    assert "function pendingForChart" in script
    assert "function drawZoneBand" in script
    assert "zone.zone_low" in script
    assert "zone.zone_high" in script
    assert "pendingForChart(viewSymbol, data.pending)" in script
    assert "Active " in script
    assert "minutes left" in script
    assert "zone-side-label" in css
    assert "Dhaka" in script
    assert "WAIT" in script
    assert "rejection" not in script
    assert "no rejection yet" not in script
    assert "Breakout confirmed, not issued" in script
    assert "startup_skip" in script
    assert "Not issued" in script
    assert "actionable" in script
    assert "Rejection / confirmation" not in page
    assert "1 Mother high / low" in page
    assert "2 Inside bar" in page
    assert "3 Breakout close" in page
    assert 'id="analysisMarks"' in page
    assert 'place(sig.mother_time, "1"' in script
    assert "paintAnalysisMarks" in script
    assert "refreshChartOverlays" in script
    assert "band.style.height = span + \"px\"" in script
    assert "Math.max(2, span)" not in script
    assert 'insidePass ? "2"' in script
    assert 'breakState === "PASS" ? "3" : "3×"' in script
    assert "Mother high" in script
    assert "· low" in script
    assert "reject · " not in script
    assert "Day high" not in script
    assert "Prev day high" not in script
    assert "trendSeries.setData(ov.trendline" not in script
    assert 'title: "SL"' not in script
    assert 'title: "TP"' not in script
    assert "addPriceLine" in script
    assert ".zone-band" in css
    assert ".zone-band.thin .zone-high" in css
    assert ".chart-stage {\n  display: block;" in css
    assert 'id="pendingEmpty"' in page
    assert 'id="pendingCards"' in page
    assert "chart_pending_setup" in source
    assert '"pending": pending' in source
    chart_fn = source.split("def _chart_live")[1].split("def state")[0]
    assert "save_setup" not in chart_fn
    assert "limit_ioc" not in chart_fn
    assert "app.js?v=111" in page
    assert "app.css?v=43" in page
