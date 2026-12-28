"""1m volume spike start, 10% block, live, end, and late candles."""

import json
import time

from trend_bot.live import LiveBook
from trend_bot.volume_spike import SETTINGS, VolumeSpike, chart_marks, evaluate, expected_weight, seed_weight, walk_signals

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
    """16 closed 1m bars. Last 15 sum to 2x the average 15m volume. Last 3 are 3x the base."""
    start = 1_700_000_000
    rows = _bars(1, start, BASE, 100.0)
    rows.extend(_bars(12, start + BAR, 1750.0, 100.0))
    rows.extend(_bars(2, start + 13 * BAR, last_quote, 100.0))
    rows.extend(_bars(1, start + 15 * BAR, last_quote, 100.0, last_close=last_close))
    now = start + 16 * BAR + 5
    ticker = PRIOR + sum(float(bar["quote_volume"]) for bar in rows[-15:])
    return rows, now, ticker


def test_start_long_short_and_exact_thresholds():
    rows, now, ticker = _start_bars(102.0)
    read = walk_signals(rows, now, ticker_quote=ticker)["reading"]
    assert read["ready"] is True
    assert abs(read["volume_multiple"] - 2.0) < 1e-9
    assert abs(read["move"] - 0.02) < 1e-12
    assert read["signal"] == "LONG"
    assert read["status"] == "live"
    assert read["minute_multiple"] >= 3.0

    short, short_now, short_ticker = _start_bars(98.0)
    short_read = walk_signals(short, short_now, ticker_quote=short_ticker)["reading"]
    assert short_read["signal"] == "SHORT"
    assert abs(short_read["move"] + 0.02) < 1e-12

    weak, weak_now, weak_ticker = _start_bars(101.99)
    assert walk_signals(weak, weak_now, ticker_quote=weak_ticker)["reading"]["signal"] == ""

    quiet, quiet_now, quiet_ticker = _start_bars(102.0, last_quote=2999.0)
    assert walk_signals(quiet, quiet_now, ticker_quote=quiet_ticker)["reading"]["signal"] == ""


def test_move_beyond_ten_percent_is_blocked_both_ways():
    up, up_now, up_ticker = _start_bars(111.0)
    up_read = walk_signals(up, up_now, ticker_quote=up_ticker)["reading"]
    assert up_read["signal"] == ""
    assert up_read["status"] == "blocked"
    assert up_read["note"] == "10% এর বেশি move, entry নয়"

    down, down_now, down_ticker = _start_bars(89.0)
    down_read = walk_signals(down, down_now, ticker_quote=down_ticker)["reading"]
    assert down_read["signal"] == ""
    assert down_read["status"] == "blocked"
    assert down_read["note"] == "10% এর বেশি move, entry নয়"

    edge, edge_now, edge_ticker = _start_bars(110.0)
    assert walk_signals(edge, edge_now, ticker_quote=edge_ticker)["reading"]["signal"] == "LONG"


def _ticker(rows):
    return PRIOR + sum(float(bar["quote_volume"]) for bar in rows[-15:])


def test_live_while_each_new_minute_stays_at_least_3x_and_ends_below():
    rows, now, ticker = _start_bars()
    nxt = dict(rows[-1])
    nxt["time"] = int(rows[-1]["time"]) + BAR
    nxt["quote_volume"] = 4000.0
    nxt["close"] = 102.4
    spike = VolumeSpike.__new__(VolumeSpike)
    spike.settings = dict(SETTINGS)
    spike.runs = {}
    spike.events = {}
    start = spike.advance("BTCUSDT", evaluate(rows, now, ticker_quote=ticker))
    assert start["status"] == "live"
    assert start["start_time"] == rows[-1]["time"]

    grown = rows + [nxt]
    live = spike.advance("BTCUSDT", evaluate(grown, now + BAR, ticker_quote=_ticker(grown)))
    assert live["status"] == "live"
    assert live["signal"] == "LONG"
    assert live["start_time"] == rows[-1]["time"]

    drop = dict(nxt)
    drop["time"] = int(nxt["time"]) + BAR
    drop["quote_volume"] = 1000.0
    ended_rows = grown + [drop]
    ended = spike.advance("BTCUSDT", evaluate(ended_rows, now + 2 * BAR, ticker_quote=_ticker(ended_rows)))
    assert ended["signal"] == ""
    assert ended["status"] == "ended"
    assert ended["end_time"] == drop["time"]

    again = dict(drop)
    again["time"] = int(drop["time"]) + BAR
    again["quote_volume"] = 4000.0
    again_rows = ended_rows + [again]
    restarted = spike.advance("BTCUSDT", evaluate(again_rows, now + 3 * BAR, ticker_quote=_ticker(again_rows)))
    assert restarted["signal"] == ""
    assert restarted["status"] == "ended"


def test_late_or_missing_candle_is_not_a_current_signal():
    rows, now, ticker = _start_bars()
    assert walk_signals(rows, now, ticker_quote=ticker)["reading"]["signal"] == "LONG"
    late_point = evaluate(rows, now + BAR, ticker_quote=ticker)
    assert late_point["reason"] == "waiting"
    spike = VolumeSpike.__new__(VolumeSpike)
    spike.settings = dict(SETTINGS)
    spike.runs = {"BTCUSDT": {"status": "live", "side": "LONG", "start_time": rows[-1]["time"], "candle_time": rows[-1]["time"]}}
    spike.events = {}
    late = spike.advance("BTCUSDT", late_point)
    assert late["ready"] is False
    assert late["reason"] == "waiting"
    assert late["signal"] == ""
    assert late["status"] == ""
    missing = evaluate(rows[:10], now, ticker_quote=ticker)
    assert missing["ready"] is False
    assert missing["signal"] == ""


def test_chart_marks_land_on_the_candle_that_contains_the_start():
    rows, now, ticker = _start_bars()
    start = int(rows[-1]["time"])
    chart = [{"time": start - (start % 300), "open": 1, "high": 1, "low": 1, "close": 1}]
    marks = chart_marks(rows, chart, "5m", now, ticker_quote=ticker)
    assert marks
    assert marks[0]["time"] == chart[0]["time"]
    assert marks[0]["shape"] == "arrowUp"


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

    assert DISPLAY_ONLY is True
    settings = dict(SETTINGS)
    settings["enabled"] = True
    spike = VolumeSpike(tmp_path, type("Api", (), {"klines": lambda *args, **kwargs: []})(), settings)
    spike.feed.watch = lambda symbols: None
    spike.feed.seed_some = lambda now=None: 0
    spike.feed.refresh_stale = lambda symbol, now: None
    rows, now, ticker = _start_bars()
    spike.feed.bars["BTCUSDT"] = rows
    spike.feed.seeded.add("BTCUSDT")
    spike.started_at = now - 10_000
    calls = []
    coins = [{"symbol": "BTCUSDT", "quote_volume": ticker}]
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

        def set_isolated(self, symbol):
            return None

        def set_leverage(self, symbol, leverage):
            return None

        def positions(self):
            if abs(self.amt) <= 0:
                return []
            return [{"symbol": "BTCUSDT", "positionAmt": self.amt, "entryPrice": 99.5, "markPrice": 99.5, "unRealizedProfit": 0}]

        def account(self):
            return {"totalWalletBalance": 100, "availableBalance": 100}

        def market_order(self, symbol, side, qty, reduce_only=False):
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
    assert opened["stop"] == 98.5
    assert opened["take"] == 103.48
