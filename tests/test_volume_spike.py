"""1m volume spike: 24h change band, first pass, flip, expiry, arrows, and late candles."""

import json
import time

from trend_bot.live import LiveBook
from trend_bot.volume_spike import (
    SETTINGS,
    SignalHistory,
    VolumeSpike,
    apply_pass,
    candle_day_quote,
    chart_limit,
    chart_marks,
    evaluate,
    expected_weight,
    history_marks,
    reading_from_replay,
    replay_history,
    seed_weight,
)

BAR = 60
BASE = 1000.0
PRIOR = (1440 - 15) * BASE


def _bars(count, start, quote, price, last_close=None):
    rows = []
    for i in range(count):
        close = price if last_close is None or i < count - 1 else last_close
        rows.append({
            "time": start + i * BAR,
            "open": price,
            "high": max(price, close),
            "low": min(price, close),
            "close": close,
            "volume": 1.0,
            "quote_volume": float(quote),
        })
    return rows


def _start_bars(last_close=102.0, last_quote=3000.0):
    """16 closed 1m bars. Last 15 sum to 2x the average 15m volume."""
    start = 1_700_000_000
    rows = _bars(1, start, BASE, 100.0)
    rows.extend(_bars(12, start + BAR, 1750.0, 100.0))
    rows.extend(_bars(2, start + 13 * BAR, last_quote, 100.0))
    rows.extend(_bars(1, start + 15 * BAR, last_quote, 100.0, last_close=last_close))
    now = start + 16 * BAR + 5
    ticker = PRIOR + sum(float(bar["quote_volume"]) for bar in rows[-15:])
    return rows, now, ticker



def _pass_tail(rows, close, quote=3000.0):
    """Append the 15m pass: 12 bars at 1750 and 3 bars at the pass volume, last close sets the move."""
    start = int(rows[-1]["time"]) + BAR
    price = float(rows[-1]["close"])
    rows.extend(_bars(12, start, 1750.0, price))
    rows.extend(_bars(3, start + 12 * BAR, quote, price, last_close=close))
    return int(rows[-1]["time"])


def _history(extra=0):
    """Enough quiet candles for the 24h base, the hold, and the shown day."""
    start = 1_700_000_000
    rows = _bars(4320 + extra, start, BASE, 100.0)
    return rows


def test_two_times_volume_signals_without_three_times_candles():
    """Last 15 minutes at 2x is enough. The last candles do not each need 3x."""
    rows = _history()
    start = int(rows[-1]["time"]) + BAR
    price = float(rows[-1]["close"])
    # 15 bars at 2000 is 2x the 1000 base. None of them is 3x.
    rows.extend(_bars(15, start, 2000.0, price, last_close=102.0))
    now = int(rows[-1]["time"]) + BAR + 5
    replay = replay_history(rows, now)
    assert replay["current"]["side"] == "LONG"
    assert replay["current"]["volume_multiple"] + 1e-9 >= 2.0


def test_first_pass_gives_one_signal_and_a_later_same_side_pass_is_ignored():
    rows = _history()
    first = _pass_tail(rows, 102.0)
    now = first + BAR + 5
    replay = replay_history(rows, now)
    assert replay["ready"] is True
    assert replay["current"]["side"] == "LONG"
    assert replay["current"]["start_time"] == first
    assert [row["start_time"] for row in replay["signals"]] == [first]
    assert abs(replay["current"]["day_change"] - 0.02) < 1e-9

    # Volume falls. The side stays, and there is no end.
    rows.append({
        "time": first + BAR, "open": 102.0, "high": 102.0, "low": 102.0, "close": 102.0,
        "volume": 1.0, "quote_volume": BASE,
    })
    stayed = replay_history(rows, first + 2 * BAR + 5)
    assert stayed["current"]["side"] == "LONG"
    assert stayed["current"]["start_time"] == first
    assert len(stayed["signals"]) == 1

    # A later LONG pass is ignored.
    quiet_until = int(rows[-1]["time"]) + BAR
    rows.extend(_bars(20, quiet_until, BASE, 102.0))
    again = _pass_tail(rows, 104.1, quote=6000.0)
    ignored = replay_history(rows, again + BAR + 5)
    assert ignored["current"]["start_time"] == first
    assert [row["start_time"] for row in ignored["signals"]] == [first]


def test_opposite_pass_flips_the_side():
    rows = _history()
    first = _pass_tail(rows, 102.0)
    rows.extend(_bars(20, first + BAR, BASE, 102.0))
    flip_at = _pass_tail(rows, 97.9, quote=6000.0)
    replay = replay_history(rows, flip_at + BAR + 5)
    assert replay["current"]["side"] == "SHORT"
    assert replay["current"]["start_time"] == flip_at
    assert replay["current"]["flip"] is True
    assert [(row["start_time"], row["side"]) for row in replay["signals"]] == [(first, "LONG"), (flip_at, "SHORT")]
    assert replay["signals"][-1]["flip"] is True
    assert replay["current"]["day_change"] <= -0.02


def test_signal_expires_after_24h_and_the_next_pass_is_new():
    rows = _history()
    first = _pass_tail(rows, 102.0)
    rows.extend(_bars(1440, first + BAR, BASE, 102.0))
    expired_at = int(rows[-1]["time"])
    expired = replay_history(rows, expired_at + BAR + 5)
    assert expired["current"] is None
    nxt = _pass_tail(rows, 104.1, quote=6000.0)
    fresh = replay_history(rows, nxt + BAR + 5)
    assert fresh["current"]["side"] == "LONG"
    assert fresh["current"]["start_time"] == nxt
    assert fresh["current"]["flip"] is False


def test_day_change_beyond_ten_percent_is_not_a_signal():
    rows = _history()
    start = _pass_tail(rows, 111.0)
    replay = replay_history(rows, start + BAR + 5)
    assert replay["current"] is None
    assert replay["signals"] == []
    reading = reading_from_replay(replay, 111.0, False)
    assert reading["note"] == "24h change +11.00%, 10%-এর বেশি"
    assert reading["signal"] == ""

    edge = _history()
    edge_at = _pass_tail(edge, 110.0)
    assert replay_history(edge, edge_at + BAR + 5)["current"]["side"] == "LONG"


def test_small_fifteen_minute_move_still_signals_when_the_day_change_is_in_range():
    rows = _history()
    rows.extend(_bars(20, int(rows[-1]["time"]) + BAR, BASE, 104.0))
    start = _pass_tail(rows, 104.2)
    replay = replay_history(rows, start + BAR + 5)
    assert replay["current"]["side"] == "LONG"
    assert replay["point"]["move"] < 0.02
    assert replay["current"]["day_change"] > 0.02


def test_day_change_under_two_percent_is_not_a_signal():
    rows = _history()
    start = _pass_tail(rows, 101.0)
    replay = replay_history(rows, start + BAR + 5)
    assert replay["current"] is None
    reading = reading_from_replay(replay, 101.0, False)
    assert reading["note"] == "24h change +1.00%, 2%-এর কম"


def test_existing_signal_stays_when_the_day_change_leaves_the_range():
    rows = _history()
    first = _pass_tail(rows, 102.0)
    rows.extend(_bars(30, first + BAR, BASE, 115.0))
    replay = replay_history(rows, int(rows[-1]["time"]) + BAR + 5)
    assert replay["current"]["side"] == "LONG"
    assert replay["current"]["start_time"] == first
    assert replay["point"]["day_change"] > 0.10


def test_quiet_volume_says_why_in_bengali():
    rows = _history()
    rows.extend(_bars(20, int(rows[-1]["time"]) + BAR, BASE, 104.0))
    replay = replay_history(rows, int(rows[-1]["time"]) + BAR + 5)
    reading = reading_from_replay(replay, 104.0, False)
    assert reading["signal"] == ""
    assert "2x দরকার" in reading["note"]
    assert reading["note"].startswith("15m volume")
    assert "2.0x" not in reading["note"]


def test_replay_matches_the_live_rule_at_each_minute():
    rows = _history()
    first = _pass_tail(rows, 102.0)
    rows.extend(_bars(5, first + BAR, BASE, 102.0))
    now = int(rows[-1]["time"]) + BAR + 5
    replay = replay_history(rows, now)
    current = None
    day = 1440
    for index in range(day - 1, len(rows)):
        prefix = rows[: index + 1]
        stamp = int(rows[index]["time"]) + BAR
        quote = candle_day_quote(rows, index, day)
        point = evaluate(prefix, stamp, ticker_quote=quote)
        current, _event = apply_pass(current, point, prefix)
    assert (current or {}).get("side") == (replay["current"] or {}).get("side")
    assert (current or {}).get("start_time") == (replay["current"] or {}).get("start_time")


def test_late_candle_is_waiting_not_the_old_side():
    rows = _history()
    first = _pass_tail(rows, 102.0)
    replay = replay_history(rows, first + BAR + 5)
    late = reading_from_replay(replay, 102.0, True)
    assert late["reason"] == "waiting"
    assert late["signal"] == ""
    assert late["ready"] is False


def test_chart_arrow_lands_on_the_candle_that_contains_the_signal():
    rows = _history()
    first = _pass_tail(rows, 102.0)
    now = first + BAR + 5
    host = first - (first % 300)
    chart = [{"time": host, "open": 1, "high": 1, "low": 1, "close": 1}]
    marks = chart_marks(rows, chart, "5m", now)
    assert len(marks) == 1
    assert marks[0]["time"] == host
    assert marks[0]["shape"] == "arrowUp"
    assert marks[0]["position"] == "belowBar"
    assert marks[0]["color"] == "#3dd68c"
    assert marks[0]["price"] == 102.0
    assert all(mark["shape"] != "circle" for mark in marks)


def test_one_signal_never_draws_two_arrows():
    host = 1_700_000_000
    chart = [{"time": host, "open": 1, "high": 1, "low": 1, "close": 1}]
    replay = {
        "signals": [
            {"start_time": host + 60, "side": "LONG", "price": 1.25},
            {"start_time": host + 60, "side": "LONG", "price": 1.25},
            {"start_time": host + 180, "side": "SHORT", "price": 1.10},
        ],
    }
    marks = history_marks(replay, chart, "5m")
    assert len(marks) == 2
    assert {mark["time"] for mark in marks} == {host}
    assert {mark["shape"] for mark in marks} == {"arrowUp", "arrowDown"}
    assert {mark["price"] for mark in marks} == {1.25, 1.10}


def test_chart_loads_a_full_day_on_one_and_five_minutes():
    assert chart_limit("1m") >= 1440
    assert chart_limit("5m") >= 288


def test_history_cache_survives_restart_and_keeps_the_same_side(tmp_path):
    rows = _history()
    first = _pass_tail(rows, 102.0)
    now = first + BAR + 5
    path = tmp_path / "volume_spike_history.json"

    class QuietApi:
        used_weight_1m = 0

        def klines(self, symbol, interval, limit, max_age=0, tries=1, end_time=None):
            raise AssertionError("restart must use the saved history")

    saved = SignalHistory(path, QuietApi())
    saved.merge("BTCUSDT", rows)
    saved._save()
    before = saved.replay("BTCUSDT", now)
    assert before["current"]["side"] == "LONG"

    again = SignalHistory(path, QuietApi())
    after = again.replay("BTCUSDT", now)
    assert after["current"]["side"] == before["current"]["side"]
    assert after["current"]["start_time"] == before["current"]["start_time"]
    assert again.snapshot("BTCUSDT")


def test_history_pull_uses_three_pages_for_one_coin(tmp_path):
    now = 1_700_000_000 + 5000 * BAR
    latest = now - (now % BAR) - BAR

    class CountingApi:
        used_weight_1m = 0

        def __init__(self):
            self.calls = []

        def klines(self, symbol, interval, limit, max_age=0, tries=1, end_time=None):
            self.calls.append((symbol, end_time))
            end = latest if end_time is None else (int(end_time) // 1000) - BAR
            start = end - (limit - 1) * BAR
            return _bars(limit, start, BASE, 100.0)

    api = CountingApi()
    hist = SignalHistory(tmp_path / "volume_spike_history.json", api)
    hist.ensure("BTCUSDT", [], now)
    assert {call[0] for call in api.calls} == {"BTCUSDT"}
    assert len(api.calls) == 3
    assert len(hist.snapshot("BTCUSDT")) >= 4320


def test_restart_reuses_fresh_cached_candles(tmp_path):
    now = int(time.time())
    start = now - (now % BAR) - 40 * BAR
    rows = _bars(40, start, 100.0, 100.0)

    class CountingApi:
        def __init__(self):
            self.calls = 0
            self.used_weight_1m = 0

        def klines(self, symbol, interval, limit, max_age=0, tries=1):
            self.calls += 1
            assert interval == "1m"
            return rows

    api = CountingApi()
    first = VolumeSpike(tmp_path, api)
    first.feed.watch = lambda symbols: None
    first.feed._wanted = ["BTCUSDT"]
    first.feed.seed_some(now)
    assert api.calls == 1
    assert (tmp_path / "volume_spike_bars.json").exists()

    api.calls = 0
    second = VolumeSpike(tmp_path, api)
    second.feed.watch = lambda symbols: None
    second.feed._wanted = ["BTCUSDT"]
    assert second.feed.seed_some(now) == 0
    assert api.calls == 0
    assert "BTCUSDT" in second.feed.seeded


def test_seed_waits_when_weight_is_already_high(tmp_path):
    class BusyApi:
        used_weight_1m = 800

        def klines(self, symbol, interval, limit, max_age=0, tries=1):
            raise AssertionError("seed must wait while weight is high")

    spike = VolumeSpike(tmp_path, BusyApi())
    spike.feed.watch = lambda symbols: None
    spike.feed._wanted = ["BTCUSDT"]
    assert spike.feed.seed_some(1_700_000_000) == 0


def test_kline_stream_uses_the_market_endpoint():
    from trend_bot.volume_spike import STREAM_INTERVAL, STREAM_URL

    assert STREAM_URL == "wss://fstream.binance.com/market/stream"
    assert STREAM_INTERVAL == "1m"


def test_closed_candles_do_not_rewrite_the_cache_on_the_stream(tmp_path):
    from trend_bot.volume_spike import CandleFeed

    class _Api:
        def klines(self, symbol, interval, limit, max_age=0, tries=1):
            return []

    path = tmp_path / "volume_spike_bars.json"
    feed = CandleFeed(_Api(), path)
    writes = []
    feed.save_cache = lambda: writes.append(1)
    bar = {
        "time": 1_700_000_000,
        "open": 1.0,
        "high": 1.0,
        "low": 1.0,
        "close": 1.0,
        "volume": 1.0,
        "quote_volume": 1.0,
    }
    for i in range(40):
        feed.note_closed(f"C{i}USDT", dict(bar, time=1_700_000_000 + i * BAR))
    assert writes == []
    assert feed.stream_updates == 40
    feed.flush_cache(force=True)
    assert writes == [1]


def test_stream_list_change_subscribes_without_a_new_socket():
    from trend_bot.volume_spike import CandleFeed

    class _Api:
        def klines(self, symbol, interval, limit, max_age=0, tries=1):
            return []

    class Socket:
        def __init__(self):
            self.sent = []

        def send(self, raw):
            self.sent.append(json.loads(raw))

    feed = CandleFeed(_Api())
    socket = Socket()
    subscribed = set()
    next_id = feed._sync_streams(socket, subscribed, {"BTCUSDT", "ETHUSDT"}, 1)
    assert "kline_1m" in socket.sent[0]["params"][0]
    next_id = feed._sync_streams(socket, subscribed, {"BTCUSDT", "SOLUSDT"}, next_id)
    assert [row["method"] for row in socket.sent] == ["SUBSCRIBE", "SUBSCRIBE", "UNSUBSCRIBE"]
    assert subscribed == {"BTCUSDT", "SOLUSDT"}
    feed.stop()


def test_request_weight_for_a_full_list():
    assert seed_weight(1) == 1
    weight = expected_weight(100)
    assert weight["weight_per_seed"] == 1
    assert weight["seed_total"] == 100
    assert weight["stream_weight"] == 0
    assert weight["seed_weight_per_tick"] == 8


def test_display_only_blocks_orders_even_if_enabled(tmp_path):
    from trend_bot.volume_spike import DISPLAY_ONLY

    assert DISPLAY_ONLY is False
    settings = dict(SETTINGS)
    settings["enabled"] = True
    spike = VolumeSpike(tmp_path, type("Api", (), {"klines": lambda *args, **kwargs: []})(), settings)
    spike.feed.watch = lambda symbols: None
    spike.feed.seed_some = lambda now=None: 0
    spike.feed.refresh_stale = lambda symbol, now: None
    rows = _history()
    first = _pass_tail(rows, 102.0)
    now = first + BAR + 5
    spike.feed.bars["BTCUSDT"] = rows[-90:]
    spike.feed.seeded.add("BTCUSDT")
    spike.history.merge("BTCUSDT", rows)
    spike.started_at = now - 10_000
    calls = []
    coins = [{"symbol": "BTCUSDT", "quote_volume": 50_000_000, "price": 102.0}]
    spike.step(coins, set(), 8, lambda *args: calls.append(args) or {"symbol": "BTCUSDT"}, now=now)
    spike.step(coins, set(), 8, lambda *args: calls.append(args) or {"symbol": "BTCUSDT"}, now=now)
    assert calls == []
    assert spike.reading("BTCUSDT")["signal"] == "LONG"


def test_stop_and_target_rebuild_from_the_fill(tmp_path):
    class Client:
        def __init__(self):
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
            return {"marginType": "isolated", "leverage": "10"}

        def positions(self):
            if abs(self.amt) <= 0:
                return []
            return [{"symbol": "BTCUSDT", "positionAmt": self.amt, "entryPrice": 99.5, "markPrice": 99.5, "unRealizedProfit": 0}]

        def account(self):
            return {"totalWalletBalance": 100, "availableBalance": 100}

        def market_order(self, symbol, side, qty, reduce_only=False, client_order_id=None):
            self.amt = 0.0 if reduce_only else float(qty)
            return {"avgPrice": "99.5", "executedQty": qty}

        def close_protect(self, symbol, side, price, kind):
            self.protect.append(float(price))
            return {"ok": True}

        def cancel_all(self, symbol):
            return None

        def algo_orders(self, symbol):
            return []

    book = LiveBook(tmp_path / "live.json")
    book.client = Client()
    book.wallet = 100
    book.available = 100
    opened = book.open_signal("BTCUSDT", "LONG", 100.0, 99.0, 104.0, 50_000_000)
    assert opened is not None, book.last_error
    assert opened["entry"] == 99.5
    qty = float(opened["qty"])
    assert abs((opened["entry"] - opened["stop"]) * qty - 0.20) < 0.02
    assert abs((opened["take"] - opened["entry"]) * qty - 0.60) < 0.02
