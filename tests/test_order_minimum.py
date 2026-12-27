"""Skip a plan before issue when the $30 order cannot meet the exchange minimum."""

from trend_bot.four_hour import minimum_order_reason
from tests.test_two_hour_trading import Api, FakeClient, NOW, make_engine, series, LONG, TWO_HOURS


class FilterClient(FakeClient):
    def __init__(self, api, rows, note=""):
        super().__init__(api)
        self.rows = rows
        self.filter_note = note

    def known_filters(self, symbol):
        if self.filter_note == "missing":
            return None
        return self.rows.get(symbol)

    def filters(self, symbol):
        return self.rows.get(symbol) or {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5}


def test_minimum_reason_uses_step_rounding_and_both_zone_edges():
    # $30 at 100 buys 0.3 after the 0.1 step. A minimum of 0.301 does not fit.
    assert minimum_order_reason(99.0, 100.0, 0.1, 0.3, 5, 30) == ""
    assert "Binance minimum" in minimum_order_reason(99.0, 100.0, 0.1, 0.301, 5, 30)
    # Just under the cap fits. Just over does not.
    assert minimum_order_reason(100.0, 100.0, 0.001, 0.299, 5, 30) == ""
    assert minimum_order_reason(100.0, 100.0, 0.001, 0.301, 5, 30).startswith("Not traded:")
    # The low edge can fall under the minimum notional even when the high edge fits.
    assert minimum_order_reason(10.0, 20.0, 1, 1, 15, 30).startswith("Not traded:")


def test_btc_is_not_issued_and_the_next_coin_gets_the_plan(tmp_path, monkeypatch):
    api = Api(two=series(TWO_HOURS, LONG), price=100.1)
    engine, clock, _ = make_engine(tmp_path, monkeypatch, api, trade=True)
    client = FilterClient(api, {
        "BTCUSDT": {"step": "0.001", "tick": "0.1", "min_qty": 0.001, "min_notional": 50},
        "ETHUSDT": {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5},
    })
    engine.book.client = client
    engine.api.price = 50000
    # BTC zone is far above $30 at the minimum quantity. ETH uses the normal test price.
    from trend_bot.four_hour import breakout
    btc = breakout("BTCUSDT", series(TWO_HOURS, LONG), NOW, TWO_HOURS)
    eth = breakout("ETHUSDT", series(TWO_HOURS, LONG), NOW, TWO_HOURS)
    assert btc and eth
    engine.signals = [
        {"symbol": "BTCUSDT", "plan": None, "quote_volume": 90_000_000, "price": 100.1},
        {"symbol": "ETHUSDT", "plan": None, "quote_volume": 80_000_000, "price": 100.1},
    ]
    engine.two_hour.bars["BTCUSDT"] = (NOW, series(TWO_HOURS, LONG))
    engine.two_hour.bars["ETHUSDT"] = (NOW, series(TWO_HOURS, LONG))
    engine._cached_day_volume = lambda symbol, now: 30_000_000
    clock["now"] = NOW + 10
    engine._issue_two_hour(engine.signals)
    pending = engine.book.pending_setups()
    assert "BTCUSDT" not in pending
    assert "ETHUSDT" in pending
    from trend_bot.four_hour import dhaka_day
    assert engine.book.issued_two_hour_today(dhaka_day(NOW + 10)) == 1


def test_missing_filters_do_not_issue(tmp_path, monkeypatch):
    api = Api(two=series(TWO_HOURS, LONG), price=100.1)
    engine, clock, _ = make_engine(tmp_path, monkeypatch, api, trade=True)
    client = FilterClient(api, {}, note="missing")
    engine.book.client = client
    from trend_bot.four_hour import breakout
    plan = breakout("BTCUSDT", series(TWO_HOURS, LONG), NOW, TWO_HOURS)
    engine.signals = [{"symbol": "BTCUSDT", "plan": None, "quote_volume": 90_000_000, "price": 100.1}]
    engine.two_hour.bars["BTCUSDT"] = (NOW, series(TWO_HOURS, LONG))
    clock["now"] = NOW + 10
    engine._issue_two_hour(engine.signals)
    assert engine.book.pending_setups() == {}
    assert engine._minimum_block("BTCUSDT", plan.low, plan.high) == "Not traded: exchange filters unavailable"


def test_margin_change_can_allow_the_same_coin(tmp_path, monkeypatch):
    api = Api()
    engine, _, _ = make_engine(tmp_path, monkeypatch, api, trade=True)
    client = FilterClient(api, {
        "BTCUSDT": {"step": "0.001", "tick": "0.01", "min_qty": 0.4, "min_notional": 5},
    })
    engine.book.client = client
    engine.book.margin_usdt = 3
    engine.book.leverage = 10
    assert engine._minimum_block("BTCUSDT", 100.0, 100.2).startswith("Not traded:")
    engine.book.margin_usdt = 5
    assert engine._minimum_block("BTCUSDT", 100.0, 100.2) == ""


def test_stale_filters_use_the_last_good_read(tmp_path, monkeypatch):
    api = Api()
    engine, _, _ = make_engine(tmp_path, monkeypatch, api, trade=True)
    client = FilterClient(api, {
        "BTCUSDT": {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 50},
    })
    client.filter_note = "stale"
    engine.book.client = client
    reason = engine._minimum_block("BTCUSDT", 100.0, 100.2)
    assert reason.startswith("Not traded: Binance minimum is $50")
    assert "stale" in reason


def test_four_hour_skip_leaves_the_plan_for_the_next_coin(tmp_path, monkeypatch):
    api = Api(four=series(__import__("trend_bot.four_hour", fromlist=["FOUR_HOURS"]).FOUR_HOURS, LONG), price=100.1)
    engine, clock, _ = make_engine(tmp_path, monkeypatch, api, trade=True)
    client = FilterClient(api, {
        "BTCUSDT": {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 50},
        "ETHUSDT": {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5},
    })
    engine.book.client = client
    from trend_bot.four_hour import FOUR_HOURS, breakout, dhaka_day
    btc = breakout("BTCUSDT", series(FOUR_HOURS, LONG), NOW)
    eth = breakout("ETHUSDT", series(FOUR_HOURS, LONG), NOW)
    assert btc and eth
    engine.signals = [
        {"symbol": "BTCUSDT", "plan": btc, "quote_volume": 90_000_000, "price": 100.1, "stale": False},
        {"symbol": "ETHUSDT", "plan": eth, "quote_volume": 80_000_000, "price": 100.1, "stale": False},
    ]
    clock["now"] = NOW + 10
    engine._issue_four_hour(engine.signals)
    pending = engine.book.pending_setups()
    assert "BTCUSDT" not in pending
    assert "ETHUSDT" in pending
    assert engine.book.issued_today(dhaka_day(NOW + 10)) == 1


def test_blocked_chart_has_no_active_zone():
    from pathlib import Path
    text = Path("trend_bot/static/app.js").read_text()
    assert "sig.trade_block && !pending" in text
