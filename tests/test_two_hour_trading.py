"""2H trading stays off by default and, when on, uses the same path as 4H."""

import json

from trend_bot.engine import Engine
from trend_bot.four_hour import FOUR_HOURS, breakout, dhaka_day
from trend_bot.live import LiveBook
from trend_bot.two_hour import TWO_HOURS, TwoHourWatch

NOW = 1_783_468_800
QUOTE = 2_000_000


def candle(stamp, o, h, l, c, quote=QUOTE):
    return {"time": stamp, "open": o, "high": h, "low": l, "close": c, "quote_volume": quote}


def series(step, last, now=NOW):
    count = 15 - len(last)
    bars = [candle(now - (count + len(last) - i) * step, 90 + i, 92 + i, 89 + i, 91 + i) for i in range(count)]
    bars += [candle(now - (len(last) - i) * step, *row) for i, row in enumerate(last)]
    return bars + [candle(now, last[-1][3], last[-1][3], last[-1][3], last[-1][3], 1)]


LONG = [(98, 100, 97, 99), (98.5, 99.5, 97.5, 99), (99, 100.4, 98.8, 100.2)]
SHORT = [(102, 103, 100, 101), (101.5, 102.5, 100.5, 101), (101, 101.2, 99.6, 99.8)]
READY = [(97, 99, 96, 98), (98, 102, 97, 101), (100, 101, 98, 100.5)]


class Api:
    def __init__(self, two=None, four=None, price=100.1):
        self.two = two or series(TWO_HOURS, LONG)
        self.four = four or series(FOUR_HOURS, READY)
        self.price = price
        self.calls = []

    def klines(self, symbol, interval, limit=250, max_age=None, tries=4):
        self.calls.append((symbol, interval, limit))
        if interval == "2h":
            return self.two
        if interval == "4h":
            return self.four
        now = int(getattr(self, "now", NOW + 90))
        stamp = now - now % 60
        return [candle(stamp - (limit - 1 - i) * 60, self.price, self.price, self.price, self.price, 20_000) for i in range(limit)]

    def last_price(self, symbol):
        return self.price

    def mark_price(self, symbol):
        return self.price

    def top_movers(self, n, min_quote_volume=0):
        return [{"symbol": "BTCUSDT", "price": self.price, "change_pct": 1, "quote_volume": 30_000_000, "bucket": "GAINER"}]

    def ticker_row(self, symbol):
        return {"symbol": symbol, "price": self.price, "change_pct": 0, "quote_volume": 30_000_000, "bucket": "OPEN"}


class FakeClient:
    def __init__(self, api):
        self.api = api
        self.orders = []
        self.protect = []
        self.positions_ = []

    def account(self):
        return {"totalWalletBalance": 500, "availableBalance": 500}

    def positions(self):
        return list(self.positions_)

    def filters(self, symbol):
        return {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5}

    def set_isolated(self, symbol):
        return None

    def set_leverage(self, symbol, leverage):
        assert int(leverage) == 10

    def limit_ioc(self, symbol, side, quantity, price):
        fill = float(self.api.price)
        self.orders.append({"symbol": symbol, "side": side, "qty": quantity, "price": price, "fill": fill})
        amt = float(quantity) if side == "BUY" else -float(quantity)
        self.positions_ = [row for row in self.positions_ if row["symbol"] != symbol]
        self.positions_.append({
            "symbol": symbol, "positionAmt": str(amt), "entryPrice": str(fill), "markPrice": str(fill),
            "unRealizedProfit": "0", "leverage": "10", "notional": str(abs(amt) * fill),
        })
        return {"executedQty": quantity, "avgPrice": str(fill), "cumQuote": str(float(quantity) * fill)}

    def close_protect(self, symbol, side, stop, kind):
        self.protect.append({"kind": kind, "stop": stop, "side": side})
        return {"ok": True}

    def close(self):
        return None


def make_engine(tmp_path, monkeypatch, api, trade=False, now=NOW + 90):
    clock = {"now": now}
    monkeypatch.setattr("trend_bot.engine.time.time", lambda: clock["now"])
    monkeypatch.setattr("trend_bot.live.time.time", lambda: clock["now"])
    engine = Engine(tmp_path)
    engine.api = api
    api.now = now
    engine.started_at = NOW - 600
    engine.two_hour = TwoHourWatch(api, engine.started_at)
    engine.two_hour.limits = engine.book.two_hour_limits()
    client = FakeClient(api)
    engine.book.client = client
    engine.book.wallet = 500
    engine.book.available = 500
    engine.auto_trade = True
    engine.book.state["auto_trade"] = True
    engine.book.state["signal_rule"] = "four_hour_inside"
    if trade:
        engine.book.save_two_hour_settings(True, "separate", {})
        engine.two_hour.limits = engine.book.two_hour_limits()
    monkeypatch.setattr(engine, "_sync_book", lambda force=False: None)
    monkeypatch.setattr(engine.book, "adopt_missing", lambda signals: None)
    monkeypatch.setattr(engine, "_cached_day_volume", lambda symbol, now: 30_000_000)
    return engine, clock, client


def arm(engine, clock, price):
    engine.api.price = price
    engine.api.now = clock["now"]
    engine.two_hour.step([("BTCUSDT", price)], clock["now"], clock["now"])
    engine._scan()


def test_two_hour_off_does_not_issue_or_order(tmp_path, monkeypatch):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(), trade=False)
    arm(engine, clock, 100.1)
    assert engine.book.two_hour_trade() is False
    assert engine.book.pending_setups() == {}
    assert client.orders == []
    assert engine.state()["two_hour_trade"] is False
    assert engine.state()["two_hour"]["analysis_only"] is True


def test_two_hour_long_and_short_fill_with_stop_and_target(tmp_path, monkeypatch):
    for rows, side, price in ((LONG, "LONG", 100.1), (SHORT, "SHORT", 99.9)):
        engine, clock, client = make_engine(tmp_path / side, monkeypatch, Api(two=series(TWO_HOURS, rows), price=price), trade=True)
        clock["now"] = NOW + 10
        arm(engine, clock, price)
        pending = engine.book.pending_setups()["BTCUSDT"]
        assert pending["pattern_tf"] == "2h" and pending["side"] == side
        assert client.orders == []
        clock["now"] = NOW + 62
        arm(engine, clock, price)
        opened = engine.book.snapshot()["open"][0]
        assert opened["side"] == side and opened["pattern_tf"] == "2h"
        assert opened["leverage"] == 10
        assert [row["kind"] for row in client.protect] == ["STOP_MARKET", "TAKE_PROFIT_MARKET"]
        risk = abs(opened["entry"] - opened["stop"]) / opened["entry"]
        assert 0.009 <= risk <= 0.0125
        assert abs(abs(opened["take"] - opened["entry"]) / abs(opened["entry"] - opened["stop"]) - 4) < 0.05


def test_four_hour_wins_when_both_signal_the_same_coin(tmp_path, monkeypatch):
    api = Api(two=series(TWO_HOURS, LONG), four=series(FOUR_HOURS, LONG), price=100.1)
    engine, clock, client = make_engine(tmp_path, monkeypatch, api, trade=True)
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    pending = engine.book.pending_setups()["BTCUSDT"]
    assert pending["pattern_tf"] == "4h" and pending["side"] == "LONG"
    assert engine.book.issued_two_hour_today(dhaka_day(NOW)) == 0


def test_eight_trade_cap_blocks_a_ninth_two_hour_entry(tmp_path, monkeypatch):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(price=100.1), trade=True)
    engine.book.state["open"] = [
        {"symbol": f"C{i}USDT", "side": "LONG", "entry": 1, "stop": 0.9, "take": 1.4, "qty": 1, "pattern_tf": "4h"}
        for i in range(8)
    ]
    client.positions_ = [
        {"symbol": f"C{i}USDT", "positionAmt": "1", "entryPrice": "1", "markPrice": "1", "unRealizedProfit": "0", "leverage": "10", "notional": "1"}
        for i in range(8)
    ]
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    clock["now"] = NOW + 62
    arm(engine, clock, 100.1)
    assert client.orders == []
    assert len(engine.book.snapshot()["open"]) == 8


def test_separate_daily_limit_does_not_use_four_hour_slots(tmp_path, monkeypatch):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(), trade=True)
    day = dhaka_day(NOW)
    engine.book.state["issued_day"] = day
    engine.book.state["issued_count"] = 2
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    assert engine.book.pending_setups()["BTCUSDT"]["pattern_tf"] == "2h"
    assert engine.book.issued_today(day) == 2
    assert engine.book.issued_two_hour_today(day) == 1


def test_shared_daily_limit_counts_both_timeframes(tmp_path, monkeypatch):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(), trade=True)
    engine.book.save_two_hour_settings(True, "shared", {})
    day = dhaka_day(NOW)
    engine.book.state["issued_day"] = day
    engine.book.state["issued_count"] = 2
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    assert engine.book.pending_setups() == {}


def test_restart_keeps_a_pending_two_hour_setup(tmp_path, monkeypatch):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(), trade=True)
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    saved = json.loads((tmp_path / "live.json").read_text())
    assert saved["pending_setups"]["BTCUSDT"]["pattern_tf"] == "2h"
    book = LiveBook(tmp_path / "live.json")
    assert book.pending_setups()["BTCUSDT"]["pattern_tf"] == "2h"
    assert book.two_hour_trade() is True


def test_old_state_loads_without_new_keys(tmp_path):
    path = tmp_path / "live.json"
    path.write_text(json.dumps({
        "open": [], "closed": [], "pending_setups": {}, "consumed_setups": [],
        "issued_setups": [], "issued_day": "", "issued_count": 0,
        "signal_rule": "four_hour_inside", "auto_trade": True,
        "reentry_block": {}, "signal_seen": {}, "day_start_equity": 0, "day_key": "2026-12-26",
    }))
    before = path.read_text()
    book = LiveBook(path)
    assert book.two_hour_trade() is False
    assert book.daily_limit_mode() == "separate"
    assert path.read_text() == before


def test_saved_20m_volume_floor_reads_as_10m(tmp_path):
    book = LiveBook(tmp_path / "live.json")
    book.state["two_hour_limits"] = {"min_quote": 20_000_000}
    assert book.two_hour_limits()["min_quote"] == 10_000_000
    book.state["two_hour_limits"] = {}
    assert book.two_hour_limits()["min_quote"] == 10_000_000


def test_two_hour_breakout_uses_saved_rule_values():
    bars = series(TWO_HOURS, LONG)
    assert breakout("BTCUSDT", bars, NOW, TWO_HOURS) is not None
    assert breakout("BTCUSDT", bars, NOW, TWO_HOURS, {"break_max": 0.001}) is None


def test_pending_two_hour_cancels_at_two_r_and_fill_stays_four_r(tmp_path, monkeypatch):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(), trade=True)
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    pending = engine.book.pending_setups()["BTCUSDT"]
    level, stop = float(pending["level"]), float(pending["stop"])
    two_r = level + 2 * abs(level - stop)
    four_r = level + 4 * abs(level - stop)
    assert pending["pattern_tf"] == "2h"
    assert abs(float(pending["take"]) - two_r) < 1e-9
    assert abs(float(pending["take"]) - four_r) > 1e-6
    assert engine.book.two_hour_limits()["cancel_r"] == 2.0
    # Between 2R and 4R the pending plan cancels. A fill would still target 4R.
    clock["now"] = NOW + 90
    arm(engine, clock, two_r + 0.01)
    assert engine.book.pending_setups() == {}
    assert client.orders == []

    engine, clock, client = make_engine(tmp_path / "fill", monkeypatch, Api(), trade=True)
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    clock["now"] = NOW + 62
    arm(engine, clock, 100.1)
    opened = engine.book.snapshot()["open"][0]
    risk = abs(opened["entry"] - opened["stop"])
    assert abs(abs(opened["take"] - opened["entry"]) / risk - 4) < 0.05


def test_four_hour_pending_target_stays_four_r(tmp_path, monkeypatch):
    api = Api(four=series(FOUR_HOURS, LONG), price=100.1)
    engine, clock, client = make_engine(tmp_path, monkeypatch, api, trade=False)
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    pending = engine.book.pending_setups()["BTCUSDT"]
    level, stop = float(pending["level"]), float(pending["stop"])
    assert pending["pattern_tf"] == "4h"
    assert abs(float(pending["take"]) - (level + 4 * abs(level - stop))) < 1e-9


def test_entry_waits_for_the_minute_and_does_not_fill_mid_minute(tmp_path, monkeypatch, caplog):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(), trade=True)
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    clock["now"] = NOW + 90
    arm(engine, clock, 100.1)
    assert client.orders == []
    assert "BTCUSDT" in engine.book.pending_setups()
    clock["now"] = NOW + 122
    arm(engine, clock, 100.1)
    assert len(client.orders) == 1


def test_late_tick_skips_the_minute(tmp_path, monkeypatch, caplog):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(), trade=True)
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    clock["now"] = NOW + 68
    with caplog.at_level("WARNING"):
        arm(engine, clock, 100.1)
    assert client.orders == []
    assert "late scan" in caplog.text
    clock["now"] = NOW + 122
    arm(engine, clock, 100.1)
    assert len(client.orders) == 1


def test_clock_drift_skips_the_minute(tmp_path, monkeypatch, caplog):
    api = Api()
    api.server_time = lambda: api.now + 5
    engine, clock, client = make_engine(tmp_path, monkeypatch, api, trade=True)
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    clock["now"] = NOW + 62
    with caplog.at_level("WARNING"):
        arm(engine, clock, 100.1)
    assert client.orders == []
    assert "clock drift" in caplog.text


def test_slipped_fill_outside_the_zone_does_not_enter(tmp_path, monkeypatch):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(price=100.19), trade=True)
    clock["now"] = NOW + 10
    arm(engine, clock, 100.19)
    clock["now"] = NOW + 62
    arm(engine, clock, 100.19)
    assert client.orders == []
    assert "BTCUSDT" in engine.book.pending_setups()


def test_failed_minute_is_not_retried(tmp_path, monkeypatch):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(), trade=True)
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)

    def miss(symbol, side, quantity, price):
        client.orders.append({"symbol": symbol, "side": side, "qty": quantity, "price": price, "fill": 0})
        return {"executedQty": "0", "avgPrice": "0", "cumQuote": "0"}

    client.limit_ioc = miss
    clock["now"] = NOW + 62
    arm(engine, clock, 100.1)
    assert len(client.orders) == 1
    clock["now"] = NOW + 64
    arm(engine, clock, 100.1)
    assert len(client.orders) == 1
    assert engine.book.snapshot()["open"] == []


def test_partial_fill_keeps_the_filled_quantity(tmp_path, monkeypatch):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(), trade=True)
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    original = client.limit_ioc

    def half(symbol, side, quantity, price):
        filled = format(float(quantity) / 2, "f")
        return original(symbol, side, filled, price)

    client.limit_ioc = half
    clock["now"] = NOW + 62
    arm(engine, clock, 100.1)
    opened = engine.book.snapshot()["open"][0]
    assert 0 < float(opened["qty"]) < 0.3
    clock["now"] = NOW + 64
    arm(engine, clock, 100.1)
    assert len(client.orders) == 1


def test_restart_keeps_pending_plan_and_does_not_retry_the_same_minute(tmp_path, monkeypatch):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(), trade=True)
    clock["now"] = NOW + 10
    arm(engine, clock, 100.1)
    clock["now"] = NOW + 68
    arm(engine, clock, 100.1)
    assert client.orders == []
    saved_minute = engine.book.pending_setups()["BTCUSDT"]["entry_minute"]
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(), trade=True, now=NOW + 68)
    assert engine.book.pending_setups()["BTCUSDT"]["entry_minute"] == saved_minute
    clock["now"] = NOW + 68
    arm(engine, clock, 100.1)
    assert client.orders == []
    clock["now"] = NOW + 122
    arm(engine, clock, 100.1)
    assert len(client.orders) == 1


def test_several_pending_plans_are_checked_inside_the_minute(tmp_path, monkeypatch):
    engine, clock, client = make_engine(tmp_path, monkeypatch, Api(), trade=True)
    clock["now"] = NOW + 62
    symbols = ["BTCUSDT", "ETHUSDT", "BNBUSDT", "SOLUSDT"]
    for symbol in symbols:
        plan = breakout(symbol, series(TWO_HOURS, LONG), NOW, TWO_HOURS)
        setup = plan.as_setup(30_000_000, "2h")
        setup["expires_at"] = NOW + 1800
        engine.book.save_setup(setup)
    started = __import__("time").perf_counter()
    engine.api.now = clock["now"]
    engine._try_two_hour_entries()
    elapsed = __import__("time").perf_counter() - started
    assert elapsed < 1
    assert len(client.orders) == 4
    assert len(engine.book.snapshot()["open"]) == 4
