"""Running-candle trigger, one order per signal, and fake-exchange exits."""

import time

from trend_bot.live import LiveBook
from trend_bot.signal_trade import SignalOrders, TradeLog, dollar_exits, skip_reason, trade_switch_on
from trend_bot.volume_spike import evaluate_running, pass_side

BAR = 60
BASE = 1000.0


def _bars(count, start, quote, price):
    rows = []
    for i in range(count):
        rows.append({
            "time": start + i * BAR,
            "open": price,
            "high": price,
            "low": price,
            "close": price,
            "volume": 1.0,
            "quote_volume": float(quote),
        })
    return rows


def test_recent_signal_coin_stays_on_the_watch_list(tmp_path):
    from trend_bot.volume_spike import VolumeSpike

    spike = VolumeSpike(tmp_path, type("Api", (), {"klines": lambda *args, **kwargs: []})())
    now = time.time()
    spike.history.walk["OLDUSDT"] = {"events": [{"side": "LONG", "start_time": int(now) - 3600, "price": 1.0}]}
    spike.live_events["GONEUSDT"] = [{"side": "SHORT", "start_time": int(now) - 7200, "price": 2.0}]
    spike.history.walk["EXPIREDUSDT"] = {"events": [{"side": "LONG", "start_time": int(now) - 90000, "price": 3.0}]}
    watched = spike.recent_signal_symbols(now)
    assert "OLDUSDT" in watched
    assert "GONEUSDT" in watched
    assert "EXPIREDUSDT" not in watched
    spike.stop()


def test_off_list_coin_does_not_open_a_trade(tmp_path):
    from trend_bot.engine import Engine

    engine = Engine(tmp_path)
    engine.coins = [{"symbol": "BTCUSDT", "price": 100.0, "quote_volume": 50_000_000}]
    engine.switch_path.write_text('{"enabled": true}')
    engine.sides_path.write_text('{"buy": true, "sell": false}')
    engine.spike.feed.connected = True
    engine.spike.feed.last_beat_at = time.time()
    engine.spike.started_at = time.time() - 30
    engine._maybe_order(
        "OLDUSDT",
        {"side": "LONG", "start_time": int(time.time()), "price": 1.0, "trigger_time": time.time()},
        {"symbol": "OLDUSDT", "price": 1.0, "quote_volume": 0},
        time.time(),
    )
    assert engine.book.snapshot().get("open") == []
    engine.spike.stop()


def test_quiet_coin_is_not_a_disconnect_when_the_socket_is_alive(tmp_path):
    from trend_bot.volume_spike import VolumeSpike

    spike = VolumeSpike(tmp_path, type("Api", (), {"klines": lambda *args, **kwargs: []})())
    spike.feed.connected = True
    spike.feed.last_message_at = time.time() - 30
    spike.feed.last_beat_at = time.time()
    assert spike.stream_healthy() is True
    spike.feed.last_beat_at = time.time() - 4
    assert spike.stream_healthy() is False
    spike.feed.connected = False
    spike.feed.last_beat_at = time.time()
    assert spike.stream_healthy() is False
    spike.stop()


def test_fast_replay_matches_the_signal_and_continue_stays_cheap():
    from tests.test_volume_spike import _history, _pass_tail
    from trend_bot.volume_spike import continue_replay, replay_history

    rows = _history()
    first = _pass_tail(rows, 102.0)
    replay = replay_history(rows, first + BAR + 5)
    assert replay["current"]["side"] == "LONG"
    walk = {"last": replay["last"], "current": replay["current"], "events": replay["events"]}
    again = continue_replay(walk, rows, first + BAR + 5)
    assert again["current"]["start_time"] == replay["current"]["start_time"]


def test_running_candle_can_complete_the_rule_before_it_closes():
    start = 1_700_000_000
    closed = _bars(1440, start, BASE, 100.0)
    # Last two closed candles and the running candle are the burst.
    closed[-2]["quote_volume"] = 4000.0
    closed[-1]["quote_volume"] = 4000.0
    forming = {
        "time": start + 1440 * BAR,
        "open": 100.0,
        "high": 104.0,
        "low": 100.0,
        "close": 104.0,
        "volume": 1.0,
        "quote_volume": 4000.0,
    }
    # Lift the 15m window so it is at least 2x.
    for bar in closed[-12:]:
        bar["quote_volume"] = max(float(bar["quote_volume"]), 2500.0)
    now = forming["time"] + 20
    point = evaluate_running(closed, forming, now)
    assert point["ready"] is True
    assert point["day_change"] > 0.02
    assert pass_side(point, closed + [forming]) == "LONG"
    assert point["candle_time"] == forming["time"]
    assert point["close"] == 104.0


def test_master_switch_defaults_off(tmp_path):
    assert trade_switch_on(tmp_path / "missing.json") is False
    path = tmp_path / "trade_switch.json"
    path.write_text('{"enabled": false}')
    assert trade_switch_on(path) is False


def test_skip_reasons_cover_stale_spread_chase_startup_and_slots():
    now = 1_700_000_100
    base = dict(
        switch_on=True,
        started_at=now - 30,
        trigger_time=now - 1,
        now=now,
        signal_price=100.0,
        last_price=100.0,
        bid=99.99,
        ask=100.01,
        stream_age=0.4,
        paused=False,
        slots=2,
        min_reason="",
    )
    assert skip_reason(**base) == ""
    assert skip_reason(**{**base, "switch_on": False}) == "master switch off"
    assert skip_reason(**{**base, "trigger_time": now - 40}) == "signal existed before startup"
    assert skip_reason(**{**base, "trigger_time": now - 9}) == "signal missed, older than a few seconds"
    assert skip_reason(**{**base, "stream_age": 9}) == "stream data stale"
    assert skip_reason(**{**base, "last_price": 101.0}) == "price already moved away from the signal"
    assert skip_reason(**{**base, "bid": 99.0, "ask": 101.0}) == "spread too wide"
    assert skip_reason(**{**base, "slots": 0}) == "8-trade limit"
    assert skip_reason(**{**base, "paused": True}) == "exchange pause"


def test_claim_is_saved_before_a_restart_can_send_again(tmp_path):
    log = TradeLog(tmp_path / "signal_trades.jsonl")
    orders = SignalOrders(tmp_path / "signal_orders.json", log)
    assert orders.claim("BTCUSDT:1:LONG") is True
    again = SignalOrders(tmp_path / "signal_orders.json", log)
    assert again.claim("BTCUSDT:1:LONG") is False
    assert again.claim("BTCUSDT:1:LONG") is False


def test_dollar_exits_follow_the_filled_quantity():
    stop, take = dollar_exits("LONG", 100.0, 0.3, "0.01")
    assert abs((100.0 - float(stop)) * 0.3 - 0.20) < 0.01
    assert abs((float(take) - 100.0) * 0.3 - 0.60) < 0.01
    stop, take = dollar_exits("SHORT", 100.0, 0.3, "0.01")
    assert abs((float(stop) - 100.0) * 0.3 - 0.20) < 0.01
    assert abs((100.0 - float(take)) * 0.3 - 0.60) < 0.01


class FakeExchange:
    def __init__(self):
        self.orders = []
        self.protect = []
        self.amt = 0.0
        self.fill_qty = None
        self.reject_stop = False
        self.fail_entry = False

    def filters(self, symbol):
        return {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5}

    def known_filters(self, symbol):
        return self.filters(symbol)

    def set_isolated(self, symbol):
        return None

    def set_leverage(self, symbol, leverage):
        return None

    def symbol_risk(self, symbol):
        return {"marginType": "isolated", "leverage": "10", "positionAmt": str(self.amt)}

    def positions(self):
        if abs(self.amt) <= 0:
            return []
        return [{"symbol": "BTCUSDT", "positionAmt": self.amt, "entryPrice": 100.0, "markPrice": 100.0, "unRealizedProfit": 0}]

    def account(self):
        return {"totalWalletBalance": 100, "availableBalance": 100}

    def market_order(self, symbol, side, qty, reduce_only=False, client_order_id=None):
        if self.fail_entry and not reduce_only:
            raise RuntimeError("429 rate limit")
        self.orders.append((side, qty, reduce_only))
        filled = float(self.fill_qty if self.fill_qty is not None else qty)
        if reduce_only:
            self.amt = 0.0
            filled = float(qty)
        else:
            self.amt = filled if side == "BUY" else -filled
        return {"avgPrice": "100.0", "executedQty": str(filled)}

    def close_protect(self, symbol, side, price, kind):
        if kind == "STOP_MARKET" and self.reject_stop:
            raise RuntimeError("stop rejected")
        self.protect.append(kind)
        return {"ok": True}

    def cancel_all(self, symbol):
        self.protect = []

    def algo_orders(self, symbol):
        return [{"orderType": kind} for kind in self.protect]


def _book(tmp_path, client):
    book = LiveBook(tmp_path / "live.json")
    book.client = client
    book.wallet = 100
    book.available = 100
    return book


def test_partial_fill_sizes_the_stop_from_the_filled_quantity(tmp_path):
    client = FakeExchange()
    client.fill_qty = 0.15
    opened = _book(tmp_path, client).open_signal("BTCUSDT", "LONG", 100.0, 0, 0, 50_000_000)
    assert opened is not None
    assert opened["qty"] == 0.15
    assert abs((opened["entry"] - opened["stop"]) * opened["qty"] - 0.20) < 0.02


def test_rejected_stop_closes_the_partial_or_full_fill(tmp_path):
    client = FakeExchange()
    client.reject_stop = True
    book = _book(tmp_path, client)
    assert book.open_signal("BTCUSDT", "LONG", 100.0, 0, 0, 50_000_000) is None
    assert client.amt == 0.0
    assert any(order[2] is True for order in client.orders)


def test_rate_limit_does_not_leave_a_position(tmp_path):
    client = FakeExchange()
    client.fail_entry = True
    book = _book(tmp_path, client)
    assert book.open_signal("BTCUSDT", "LONG", 100.0, 0, 0, 50_000_000) is None
    assert client.amt == 0.0


def test_unconfirmed_leverage_blocks_the_order(tmp_path):
    client = FakeExchange()
    client.symbol_risk = lambda symbol: {"marginType": "cross", "leverage": "5"}
    book = _book(tmp_path, client)
    assert book.open_signal("BTCUSDT", "LONG", 100.0, 0, 0, 50_000_000) is None
    assert client.orders == []


def test_daily_loss_limit_stays_off(tmp_path):
    book = LiveBook(tmp_path / "live.json")
    assert book.daily_loss_limit is False


def test_ack_without_a_fill_is_queried_and_not_sent_again(tmp_path):
    client = FakeExchange()

    def ack(symbol, side, qty, reduce_only=False, client_order_id=None):
        client.orders.append((side, qty, reduce_only))
        if reduce_only:
            client.amt = 0.0
            return {"avgPrice": "100.0", "executedQty": qty}
        client.amt = float(qty)
        return {"orderId": 7, "avgPrice": "0", "executedQty": "0"}

    def query(symbol, order_id):
        return {"orderId": order_id, "avgPrice": "100.0", "executedQty": str(client.amt)}

    client.market_order = ack
    client.query_order = query
    opened = _book(tmp_path, client).open_signal("BTCUSDT", "LONG", 100.0, 0, 0, 50_000_000)
    assert opened is not None
    assert opened["entry"] == 100.0
    assert len([order for order in client.orders if order[2] is False]) == 1
    assert "STOP_MARKET" in client.protect


def test_startup_arm_marks_the_running_signal_and_does_not_order(tmp_path):
    from trend_bot.engine import Engine

    engine = Engine(tmp_path)
    engine.switch_path.write_text('{"enabled": true}')
    calls = []
    engine.open_from_signal = lambda *args, **kwargs: calls.append(args) or {"entry": 1}
    engine.api.book_ticker = lambda symbol: (99.99, 100.01)
    now = time.time()
    engine._coin_history_ready = lambda symbol, stamp: True
    fired = {"done": False}

    def once(symbol, stamp):
        if fired["done"]:
            return None
        fired["done"] = True
        return {
            "side": "LONG",
            "start_time": int(now),
            "price": 100.0,
            "trigger_time": stamp,
        }

    engine.spike.consider_running = once
    engine.spike.history.replay = lambda symbol, stamp, settings: {"ready": True, "current": None}
    coins = [{"symbol": "BTCUSDT", "price": 100.0, "quote_volume": 50_000_000}]
    engine._trade_running(coins)
    engine._trade_running(coins)
    assert calls == []
    assert "BTCUSDT" in engine.trade_armed_coins


def test_opposite_signal_closes_then_opens_the_other_side(tmp_path):
    from trend_bot.engine import Engine

    engine = Engine(tmp_path)
    client = FakeExchange()
    engine.book.client = client
    engine.book.wallet = 100
    engine.book.available = 100
    engine.coins = [{"symbol": "BTCUSDT", "price": 100.0, "quote_volume": 50_000_000}]
    engine.api.book_ticker = lambda symbol: (99.99, 100.01)
    engine.switch_path.write_text('{"enabled": true}')
    engine.sides_path.write_text('{"buy": true, "sell": true}')
    engine.spike.feed.connected = True
    engine.spike.feed.last_message_at = time.time()
    opened = engine.book.open_signal("BTCUSDT", "LONG", 100.0, 0, 0, 50_000_000)
    assert opened is not None
    engine.trade_armed_coins.add("BTCUSDT")
    engine.trade_checked_at["BTCUSDT"] = time.time()
    engine.spike.started_at = time.time() - 30
    engine.spike.feed.note_forming("BTCUSDT", {"time": int(time.time()) // 60 * 60, "close": 100.0, "quote_volume": 1}, time.time())
    engine._maybe_order(
        "BTCUSDT",
        {"side": "SHORT", "start_time": int(time.time()), "price": 100.0, "trigger_time": time.time()},
        engine.coins[0],
        time.time(),
    )
    sides = [pos["side"] for pos in engine.book.snapshot()["open"]]
    assert sides == ["SHORT"]
    assert any(order[2] is True for order in client.orders)


def _armed_engine(tmp_path, sides=None):
    from trend_bot.engine import Engine

    engine = Engine(tmp_path)
    client = FakeExchange()
    engine.book.client = client
    engine.book.wallet = 100
    engine.book.available = 100
    engine.coins = [{"symbol": "BTCUSDT", "price": 100.0, "quote_volume": 50_000_000}]
    engine.api.book_ticker = lambda symbol: (99.99, 100.01)
    engine.switch_path.write_text('{"enabled": true}')
    if sides is not None:
        engine.sides_path.write_text(sides)
    engine.spike.feed.connected = True
    engine.spike.feed.last_beat_at = time.time()
    engine.spike.feed.last_message_at = time.time()
    engine.trade_armed_coins.add("BTCUSDT")
    engine.trade_checked_at["BTCUSDT"] = time.time()
    engine.spike.started_at = time.time() - 30
    engine.spike.feed.note_forming("BTCUSDT", {"time": int(time.time()) // 60 * 60, "close": 100.0, "quote_volume": 1}, time.time())
    return engine, client


def test_missing_side_setting_blocks_a_sell_and_still_allows_a_buy(tmp_path):
    engine, client = _armed_engine(tmp_path)
    now = time.time()
    engine._maybe_order(
        "BTCUSDT",
        {"side": "SHORT", "start_time": int(now), "price": 100.0, "trigger_time": now},
        engine.coins[0],
        now,
    )
    assert engine.book.snapshot().get("open") == []
    assert client.orders == []
    engine._maybe_order(
        "BTCUSDT",
        {"side": "LONG", "start_time": int(now) + 1, "price": 100.0, "trigger_time": now},
        engine.coins[0],
        now,
    )
    sides = [pos["side"] for pos in engine.book.snapshot()["open"]]
    assert sides == ["LONG"]
    engine.spike.stop()


def test_sell_signal_seen_while_sell_is_off_is_not_traded_after_sell_turns_on(tmp_path):
    engine, client = _armed_engine(tmp_path, '{"buy": true, "sell": false}')
    now = time.time()
    event = {"side": "SHORT", "start_time": int(now), "price": 100.0, "trigger_time": now}
    engine._maybe_order("BTCUSDT", event, engine.coins[0], now)
    assert client.orders == []
    engine.sides_path.write_text('{"buy": true, "sell": true}')
    engine._maybe_order("BTCUSDT", event, engine.coins[0], time.time())
    assert engine.book.snapshot().get("open") == []
    assert client.orders == []
    engine.spike.stop()


def test_trade_settings_reject_bad_dollars_and_sell_on_does_not_trade_an_old_sell(tmp_path):
    from trend_bot.engine import Engine
    from trend_bot.signal_trade import exit_dollars

    engine = Engine(tmp_path)
    try:
        engine.save_trade_settings({"live": True, "buy": True, "sell": False, "stop_usd": 0.6, "take_usd": 0.2})
        raise AssertionError("bad dollars were saved")
    except ValueError:
        pass
    engine.sides_path.write_text('{"buy": true, "sell": false}')
    engine.spike.live_events["BTCUSDT"] = [{"side": "SHORT", "start_time": int(time.time()), "price": 100.0}]
    saved = engine.save_trade_settings({"live": True, "buy": True, "sell": True, "stop_usd": 0.2, "take_usd": 0.6})
    assert saved["sell"] is True
    assert saved["stop_usd"] == 0.2
    signal_id = engine.spike.state.signal_id("BTCUSDT", int(engine.spike.live_events["BTCUSDT"][0]["start_time"]), "SHORT")
    assert signal_id in engine.orders.seen
    assert exit_dollars(engine.exits_path) == (0.2, 0.6)
    engine.spike.stop()


def test_flip_is_allowed_when_eight_trades_are_open(tmp_path):
    from trend_bot.signal_trade import skip_reason

    now = 1_700_000_100
    assert skip_reason(
        switch_on=True,
        started_at=now - 30,
        trigger_time=now - 1,
        now=now,
        signal_price=100.0,
        last_price=100.0,
        bid=99.99,
        ask=100.01,
        stream_age=0.2,
        paused=False,
        slots=1,
        min_reason="",
    ) == ""
