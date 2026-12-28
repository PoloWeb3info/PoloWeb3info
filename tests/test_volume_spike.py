"""Volume spike formula, reset, restart, stale data, slots, and the off switch."""

import json
import time

from trend_bot.live import LiveBook
from trend_bot.volume_spike import SETTINGS, VolumeSpike, evaluate, expected_weight, seed_weight

BAR = 300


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


def _spike(start, now_close, quote=200.0, last_close=102.0):
    """294 closed 5m bars. Previous 24h quote is 100 per bar. Last 6 bars are the window."""
    rows = _bars(288, start, 100.0, 100.0)
    window_start = start + 288 * BAR
    rows.extend(_bars(6, window_start, quote, 100.0, last_close=last_close))
    now = window_start + 6 * BAR + 5
    assert now_close is None or True
    return rows, now


def test_formula_long_short_and_exact_thresholds():
    start = 1_700_000_000
    rows, now = _spike(start, None, quote=200.0, last_close=102.0)
    long_read = evaluate(rows, now)
    assert long_read["ready"] is True
    assert long_read["volume_multiple"] == 2.0
    assert abs(long_read["move"] - 0.02) < 1e-12
    assert long_read["signal"] == "LONG"

    short_rows, short_now = _spike(start, None, quote=200.0, last_close=98.0)
    short_read = evaluate(short_rows, short_now)
    assert short_read["signal"] == "SHORT"
    assert abs(short_read["move"] + 0.02) < 1e-12

    under_vol, under_now = _spike(start, None, quote=199.9, last_close=102.0)
    assert evaluate(under_vol, under_now)["signal"] == ""

    under_move, move_now = _spike(start, None, quote=200.0, last_close=101.99)
    assert evaluate(under_move, move_now)["signal"] == ""

    shifted = [dict(bar) for bar in rows]
    shifted[-7]["close"] = 100.0
    shifted[-6]["open"] = 110.0
    assert abs(evaluate(shifted, now)["move"] - 0.02) < 1e-12

    forming = list(rows)
    forming.append({
        "time": int(rows[-1]["time"]) + BAR,
        "open": 102.0,
        "high": 110.0,
        "low": 102.0,
        "close": 110.0,
        "volume": 1.0,
        "quote_volume": 9000.0,
    })
    assert evaluate(forming, now)["signal"] == "LONG"


def test_late_candle_is_waiting_not_an_old_signal():
    start = 1_700_000_000
    rows, now = _spike(start, None, last_close=102.0)
    assert evaluate(rows, now)["signal"] == "LONG"
    late = evaluate(rows, now + BAR)
    assert late["ready"] is False
    assert late["reason"] == "waiting"
    assert late["signal"] == ""


def test_missing_and_stale_data_give_no_signal():
    start = 1_700_000_000
    rows, now = _spike(start, None)
    assert evaluate(rows[:10], now)["signal"] == ""
    assert evaluate(rows[:10], now)["reason"] == "missing"
    stale = evaluate(rows, now + BAR + 120)
    assert stale["ready"] is False
    assert stale["reason"] == "waiting"
    assert stale["signal"] == ""


def test_restart_reuses_fresh_cached_candles(tmp_path):
    now = int(time.time())
    start = now - (now % BAR) - 320 * BAR
    rows = _bars(320, start, 100.0, 100.0)

    class CountingApi:
        def __init__(self):
            self.calls = 0
            self.used_weight_1m = 0

        def klines(self, symbol, interval, limit, max_age=0, tries=1):
            self.calls += 1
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
    from trend_bot.volume_spike import STREAM_URL

    assert STREAM_URL == "wss://fstream.binance.com/market/stream"


def test_closed_candles_do_not_rewrite_the_cache_on_the_stream(tmp_path):
    from trend_bot.volume_spike import CandleFeed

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
        feed.note_closed(f"C{i}USDT", dict(bar, time=1_700_000_000 + i))
    assert writes == []
    assert feed.stream_updates == 40
    feed.flush_cache(force=True)
    assert writes == [1]


def test_stream_list_change_subscribes_without_a_new_socket():
    from trend_bot.volume_spike import CandleFeed

    class Socket:
        def __init__(self):
            self.sent = []

        def send(self, raw):
            self.sent.append(json.loads(raw))

    feed = CandleFeed(_Api())
    socket = Socket()
    subscribed = set()
    next_id = feed._sync_streams(socket, subscribed, {"BTCUSDT", "ETHUSDT"}, 1)
    assert subscribed == {"BTCUSDT", "ETHUSDT"}
    assert socket.sent[0]["method"] == "SUBSCRIBE"
    next_id = feed._sync_streams(socket, subscribed, {"BTCUSDT", "SOLUSDT"}, next_id)
    methods = [row["method"] for row in socket.sent]
    assert methods == ["SUBSCRIBE", "SUBSCRIBE", "UNSUBSCRIBE"]
    assert subscribed == {"BTCUSDT", "SOLUSDT"}
    assert next_id == 4


def test_stream_watch_list_ignores_coin_order():
    from trend_bot.volume_spike import CandleFeed

    feed = CandleFeed(_Api())
    feed.watch(["ETHUSDT", "BTCUSDT"])
    first = list(feed._wanted)
    feed.watch(["BTCUSDT", "ETHUSDT"])
    assert first == ["BTCUSDT", "ETHUSDT"]
    assert feed._wanted == first
    feed.stop()


def test_request_weight_for_a_full_list():
    assert seed_weight(1) == 2
    weight = expected_weight(100)
    assert weight["weight_per_seed"] == 2
    assert weight["seed_total"] == 200
    assert weight["stream_weight"] == 0
    assert weight["seed_weight_per_tick"] == 8


class _Api:
    def klines(self, symbol, interval, limit, max_age=0, tries=1):
        return []


def _runner(tmp_path, enabled):
    settings = dict(SETTINGS)
    settings["enabled"] = enabled
    spike = VolumeSpike(tmp_path, _Api(), settings)
    spike.feed.watch = lambda symbols: None
    spike.feed.seed_some = lambda now=None: 0
    spike.feed.refresh_stale = lambda symbol, now: None
    return spike


def _load(spike, symbol, rows):
    rows = [dict(bar) for bar in rows]
    if len(rows) >= 3:
        base = float(rows[-3]["quote_volume"])
        rows[-2]["quote_volume"] = base + 10
        rows[-1]["quote_volume"] = base + 20
    spike.feed.bars[symbol] = rows
    spike.feed.seeded.add(symbol)


def test_display_only_blocks_orders_even_if_enabled(tmp_path):
    from trend_bot.volume_spike import DISPLAY_ONLY

    assert DISPLAY_ONLY is True
    spike = _runner(tmp_path, True)
    start = 1_700_000_000
    flat = _bars(294, start, 100.0, 100.0)
    now = start + 294 * BAR + 5
    spike.started_at = start
    calls = []
    coins = [{"symbol": "BTCUSDT", "quote_volume": 50_000_000}]
    _load(spike, "BTCUSDT", flat)
    spike.step(coins, set(), 8, lambda *args: calls.append(args), now=now)
    rows, spike_now = _spike(start + BAR, None)
    _load(spike, "BTCUSDT", rows)
    spike.step(coins, set(), 8, lambda *args: calls.append(args) or {"symbol": "BTCUSDT"}, now=spike_now)
    assert calls == []
    assert spike.window_reading("BTCUSDT", 30)["signal"] == "LONG"


def test_off_switch_never_opens(tmp_path):
    spike = _runner(tmp_path, False)
    start = 1_700_000_000
    flat = _bars(294, start, 100.0, 100.0)
    now = start + 294 * BAR + 5
    spike.started_at = now - 10_000
    calls = []
    coins = [{"symbol": "BTCUSDT", "quote_volume": 50_000_000}]
    _load(spike, "BTCUSDT", flat)
    spike.step(coins, set(), 8, lambda *args: calls.append(args), now=now)
    spike_rows, spike_now = _spike(start + BAR, None)
    # New closed window after the startup candle.
    _load(spike, "BTCUSDT", spike_rows)
    spike.step(coins, set(), 8, lambda *args: calls.append(args) or {"symbol": "BTCUSDT"}, now=spike_now)
    assert calls == []
    assert spike.reading("BTCUSDT")["signal"] == "LONG"


def test_reset_restart_and_one_signal_once(tmp_path, monkeypatch):
    monkeypatch.setattr("trend_bot.volume_spike.DISPLAY_ONLY", False)
    spike = _runner(tmp_path, True)
    start = 1_700_000_000
    flat = _bars(294, start, 100.0, 100.0)
    now = start + 294 * BAR + 5
    spike.started_at = start
    calls = []

    def opener(symbol, side, entry, stop, take):
        calls.append((symbol, side))
        return {"symbol": symbol, "side": side}

    coins = [{"symbol": "BTCUSDT", "quote_volume": 40_000_000}]
    _load(spike, "BTCUSDT", flat)
    spike.step(coins, set(), 8, opener, now=now)
    assert calls == []

    rows, spike_now = _spike(start + BAR, None, last_close=102.0)
    spike.started_at = start
    _load(spike, "BTCUSDT", rows)
    spike.step(coins, set(), 8, opener, now=spike_now)
    assert calls == [("BTCUSDT", "LONG")]
    spike.step(coins, set(), 8, opener, now=spike_now)
    assert calls == [("BTCUSDT", "LONG")]

    # Same coin stays disarmed while the spike continues on a later candle.
    later, later_now = _spike(start + 2 * BAR, None, last_close=103.0)
    _load(spike, "BTCUSDT", later)
    spike.step(coins, set(), 8, opener, now=later_now)
    assert calls == [("BTCUSDT", "LONG")]

    # Multiple still at 2x does not reset, even when the move is back inside 2%.
    held, held_now = _spike(start + 3 * BAR, None, quote=200.0, last_close=100.5)
    _load(spike, "BTCUSDT", held)
    spike.step(coins, set(), 8, opener, now=held_now)
    still, still_now = _spike(start + 4 * BAR, None, last_close=102.0)
    _load(spike, "BTCUSDT", still)
    spike.step(coins, set(), 8, opener, now=still_now)
    assert calls == [("BTCUSDT", "LONG")]

    # Reset only when the volume multiple falls below the threshold.
    reset = _bars(294, start + 5 * BAR, 100.0, 100.0)
    reset_now = start + 5 * BAR + 294 * BAR + 5
    _load(spike, "BTCUSDT", reset)
    spike.step(coins, set(), 8, opener, now=reset_now)
    again, again_now = _spike(start + 6 * BAR, None, last_close=102.0)
    _load(spike, "BTCUSDT", again)
    spike.step(coins, set(), 8, opener, now=again_now)
    assert calls == [("BTCUSDT", "LONG"), ("BTCUSDT", "LONG")]

    restarted = _runner(tmp_path, True)
    restarted.started_at = again_now + 1
    _load(restarted, "BTCUSDT", again)
    restarted.step(coins, set(), 8, opener, now=again_now + 2)
    assert calls == [("BTCUSDT", "LONG"), ("BTCUSDT", "LONG")]


def test_higher_volume_first_and_max_eight(tmp_path, monkeypatch):
    monkeypatch.setattr("trend_bot.volume_spike.DISPLAY_ONLY", False)
    spike = _runner(tmp_path, True)
    start = 1_700_000_000
    flat = _bars(294, start, 100.0, 100.0)
    now = start + 294 * BAR + 5
    spike.started_at = start
    coins = [
        {"symbol": "LOWUSDT", "quote_volume": 12_000_000},
        {"symbol": "HIGHUSDT", "quote_volume": 90_000_000},
    ]
    for symbol in ("LOWUSDT", "HIGHUSDT"):
        _load(spike, symbol, flat)
    calls = []
    spike.step(coins, set(), 8, lambda *args: calls.append(args[0]) or {"symbol": args[0]}, now=now)
    rows, spike_now = _spike(start + BAR, None)
    for symbol in ("LOWUSDT", "HIGHUSDT"):
        _load(spike, symbol, rows)
    spike.step(coins, set(), 1, lambda *args: calls.append(args[0]) or {"symbol": args[0]}, now=spike_now)
    assert calls == ["HIGHUSDT"]

    blocked = _runner(tmp_path / "full", True)
    blocked.started_at = start
    for symbol in ("LOWUSDT", "HIGHUSDT"):
        _load(blocked, symbol, flat)
    blocked.step(coins, set(), 8, lambda *args: None, now=now)
    for symbol in ("LOWUSDT", "HIGHUSDT"):
        _load(blocked, symbol, rows)
    opened = []
    blocked.step(coins, {f"P{i}" for i in range(8)}, 0, lambda *args: opened.append(args) or {"ok": True}, now=spike_now)
    assert opened == []


def test_stop_and_target_rebuild_from_the_fill(tmp_path):
    class Fill(LiveBook):
        pass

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


def _rising_spike(last_close=102.0, quote_tail=(200.0, 240.0, 280.0)):
    start = 1_700_000_000
    rows, now = _spike(start, None, quote=200.0, last_close=last_close)
    rows = [dict(bar) for bar in rows]
    rows[-3]["quote_volume"] = quote_tail[0]
    rows[-2]["quote_volume"] = quote_tail[1]
    rows[-1]["quote_volume"] = quote_tail[2]
    return rows, now


def test_signal_starts_after_three_rising_volume_candles():
    from trend_bot.volume_spike import walk_signals

    rows, now = _rising_spike()
    walked = walk_signals(rows, now)
    assert walked["reading"]["signal"] == "LONG"
    assert walked["reading"]["status"] == "live"
    assert walked["reading"]["start_time"] == rows[-1]["time"]
    flat, flat_now = _spike(1_700_000_000, None, last_close=102.0)
    assert walk_signals(flat, flat_now)["reading"]["signal"] == ""


def test_move_beyond_ten_percent_is_blocked_both_ways():
    from trend_bot.volume_spike import BLOCK_NOTE, walk_signals

    up, up_now = _rising_spike(last_close=111.0)
    up_read = walk_signals(up, up_now)["reading"]
    assert up_read["signal"] == ""
    assert up_read["status"] == "blocked"
    assert up_read["note"] == BLOCK_NOTE

    down, down_now = _rising_spike(last_close=89.0)
    down_read = walk_signals(down, down_now)["reading"]
    assert down_read["signal"] == ""
    assert down_read["status"] == "blocked"
    assert down_read["note"] == BLOCK_NOTE

    edge, edge_now = _rising_spike(last_close=110.0)
    assert walk_signals(edge, edge_now)["reading"]["signal"] == "LONG"


def test_live_signal_continues_while_volume_rises_and_ends_when_it_falls():
    from trend_bot.volume_spike import walk_signals

    rows, now = _rising_spike()
    nxt = dict(rows[-1])
    nxt["time"] = int(rows[-1]["time"]) + BAR
    nxt["quote_volume"] = 320.0
    nxt["close"] = 102.5
    continued = walk_signals(rows + [nxt], now + BAR)
    assert continued["reading"]["status"] == "live"
    assert continued["reading"]["signal"] == "LONG"
    assert continued["reading"]["start_time"] == rows[-1]["time"]

    drop = dict(nxt)
    drop["time"] = int(nxt["time"]) + BAR
    drop["quote_volume"] = 100.0
    ended = walk_signals(rows + [nxt, drop], now + 2 * BAR)
    assert ended["reading"]["signal"] == ""
    assert ended["reading"]["status"] == "ended"
    assert ended["reading"]["end_time"] == drop["time"]
    assert ended["events"][-1]["status"] == "ended"


def test_late_or_missing_candle_is_not_a_current_signal():
    from trend_bot.volume_spike import walk_signals

    rows, now = _rising_spike()
    assert walk_signals(rows, now)["reading"]["signal"] == "LONG"
    late = walk_signals(rows, now + BAR)["reading"]
    assert late["ready"] is False
    assert late["reason"] == "waiting"
    assert late["signal"] == ""
    missing = walk_signals(rows[:10], now)["reading"]
    assert missing["ready"] is False
    assert missing["signal"] == ""


def test_chart_marks_land_on_the_candle_that_contains_the_start():
    from trend_bot.volume_spike import chart_marks

    rows, now = _rising_spike()
    start = int(rows[-1]["time"])
    chart = [{"time": start - (start % 14400), "open": 1, "high": 1, "low": 1, "close": 1}]
    marks = chart_marks(rows, chart, "4h", now)
    assert marks
    assert marks[0]["time"] == chart[0]["time"]
    assert marks[0]["shape"] == "arrowUp"
