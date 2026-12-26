from trend_bot.indicators import ema, supertrend
from trend_bot.keys import KeyStore
from trend_bot.live import _floor_step
from trend_bot.paper import PaperBook
from trend_bot.strategy import RR, analyze


def _bar(t, o, h, l, c):
    return {"time": t, "open": o, "high": h, "low": l, "close": c, "volume": 1}


def _trend_bars(n, start, step, t0=1_700_000_000, dt=900):
    bars = []
    px = start
    for i in range(n):
        o = px
        c = px + step
        h = max(o, c) + abs(step) * 0.3
        l = min(o, c) - abs(step) * 0.3
        bars.append(_bar(t0 + i * dt, o, h, l, c))
        px = c
    return bars


def _walk(bars, t, start, end, steps, wick=0.05):
    px = start
    step = (end - start) / steps
    for _ in range(steps):
        o = px
        c = px + step
        bars.append(_bar(t, o, max(o, c) + wick, min(o, c) - wick, c))
        t += 900
        px = c
    return t, px


def _support_hammer_bars():
    bars = []
    t = 1_700_006_400
    t, px = _walk(bars, t, 100, 100.2, 6)
    t, px = _walk(bars, t, px, 101, 8)
    bars.append(_bar(t, px, px + 0.04, px - 0.8, px + 0.02))
    t, px = t + 900, px + 0.02
    t, px = _walk(bars, t, px, 104, 6)
    bars.append(_bar(t, px, px + 0.9, px - 0.04, px - 0.02))
    t, px = t + 900, px - 0.02
    t, px = _walk(bars, t, px, 99.5, 7)
    bars.append(_bar(t, px, px + 0.04, px - 0.7, px + 0.02))
    t, px = t + 900, px + 0.02
    t, px = _walk(bars, t, px, 107, 7)
    bars.append(_bar(t, px, px + 1.0, px - 0.04, px - 0.02))
    t, px = t + 900, px - 0.02
    t, px = _walk(bars, t, px, 99.05, 6)
    bars.append(_bar(t, 98.96, 99.04, 98.28, 99.02))
    t += 900
    bars.append(_bar(t, 99.02, 99.06, 98.98, 99.04))
    return bars


def test_chart_overlays_show_structure_and_pattern():
    from trend_bot.strategy import chart_overlays

    bars = _support_hammer_bars()
    sig = analyze("BTCUSDT", bars, 99.08)
    ov = chart_overlays(bars, sig)
    assert ov["support"] > 0
    assert ov["resistance"] > ov["support"]
    assert ov["trend"] in {"UP", "DOWN", "RANGE"}
    assert ov["pattern"] == "hammer"
    assert ov["markers"]
    assert ov["plan"]["side"] == "LONG"
    assert "ema21" not in ov
    assert "fib" not in ov
    assert "prev_high" in ov
    assert "trendline" in ov
    assert "event" in ov
    blank = chart_overlays(bars, None)
    assert blank["pattern"] == ""
    assert all(mark["text"] in {"H", "L"} for mark in blank["markers"])
    earlier = int(bars[-3]["time"])
    placed = chart_overlays(bars, sig, earlier)
    pattern_marks = [mark for mark in placed["markers"] if mark["text"] == "hammer"]
    assert pattern_marks and pattern_marks[0]["time"] == earlier


def test_ema_and_supertrend_follow_uptrend():
    closes = [100 + i * 0.4 for i in range(80)]
    e = ema(closes, 21)
    assert e[20] is not None
    assert e[-1] > e[40]
    high = [c + 0.3 for c in closes]
    low = [c - 0.3 for c in closes]
    line, direction = supertrend(high, low, closes, 10, 3.0)
    assert direction[-1] == 1
    assert line[-1] < closes[-1]


def test_wait_without_enough_candles():
    sig = analyze("BTCUSDT", _trend_bars(20, 100, 0.2))
    assert sig.side == "WAIT"


def test_rr_target_is_one():
    assert RR == 1.0


def _hour_bars(direction="up"):
    t0 = 1_700_000_000 - (1_700_000_000 % 86400)
    bars = []
    px = 80.0 if direction == "up" else 140.0
    step = 0.35 if direction == "up" else -0.35
    for i in range(60):
        o = px
        c = px + step
        bars.append({
            "time": t0 + i * 3600,
            "open": o,
            "high": max(o, c) + 0.05,
            "low": min(o, c) - 0.05,
            "close": c,
            "volume": 40,
        })
        px = c
    return bars


def _vwap_cross_bars(direction="up"):
    # Enough closed 15m bars for EMA200. Price trends, dips through VWAP, then the
    # last closed candle crosses back and tags EMA21.
    t0 = 1_700_000_000 - (1_700_000_000 % 86400)
    bars = []
    px = 100.0
    drift = 0.08 if direction == "up" else -0.08
    for i in range(230):
        o = px
        c = px + drift
        bars.append({
            "time": t0 + i * 900,
            "open": o,
            "high": max(o, c) + 0.04,
            "low": min(o, c) - 0.04,
            "close": c,
            "volume": 10,
        })
        px = c
    # The candle before the signal closes through VWAP. The signal candle crosses back.
    if direction == "up":
        bars[-3]["close"] = bars[-4]["close"] - 2.4
        bars[-3]["open"] = bars[-4]["close"]
        bars[-3]["high"] = bars[-3]["open"] + 0.02
        bars[-3]["low"] = bars[-3]["close"] - 0.02
        bars[-2]["open"] = bars[-3]["close"]
        bars[-2]["close"] = bars[-4]["close"] + 0.4
        bars[-2]["high"] = bars[-2]["close"] + 0.04
        bars[-2]["low"] = bars[-3]["close"] - 0.02
    else:
        bars[-3]["close"] = bars[-4]["close"] + 2.4
        bars[-3]["open"] = bars[-4]["close"]
        bars[-3]["high"] = bars[-3]["close"] + 0.02
        bars[-3]["low"] = bars[-3]["open"] - 0.02
        bars[-2]["open"] = bars[-3]["close"]
        bars[-2]["close"] = bars[-4]["close"] - 0.4
        bars[-2]["low"] = bars[-2]["close"] - 0.04
        bars[-2]["high"] = bars[-3]["close"] + 0.02
    bars[-1]["close"] = bars[-2]["close"]
    bars[-1]["open"] = bars[-2]["close"]
    bars[-1]["high"] = bars[-1]["close"] + 0.05
    bars[-1]["low"] = bars[-1]["close"] - 0.05
    return bars


def _analyze(direction, bars=None, price=None):
    bars = bars if bars is not None else _vwap_cross_bars(direction)
    return analyze("BTCUSDT", bars, price, _hour_bars(direction))


def test_hammer_at_support_sets_chart_stop_and_target():
    bars = _support_hammer_bars()
    sig = analyze("BTCUSDT", bars, 99.08)
    assert sig.side == "LONG", sig.reason
    assert sig.pattern == "hammer"
    assert "support" in sig.reason
    assert sig.entry_ok is True
    assert sig.stop < sig.entry < sig.take
    assert sig.rr >= 1
    assert (sig.take - sig.entry) + 1e-9 >= (sig.entry - sig.stop)
    assert "SL beyond the swing low" in sig.reason
    assert "fib" not in sig.reason
    assert sig.stop < 98.28
    assert sig.support < sig.entry < sig.resistance


def test_chart_overlays_do_not_draw_fibonacci():
    from trend_bot.strategy import chart_overlays

    bars = _support_hammer_bars()
    ov = chart_overlays(bars, analyze("BTCUSDT", bars, 99.08))
    assert "fib" not in ov
    assert ov["support"] < ov["resistance"]


def test_through_stop_still_keeps_the_target():
    bars = _support_hammer_bars()
    sig = analyze("BTCUSDT", bars, 97.4)
    assert sig.side == "WAIT"
    assert sig.entry_ok is False
    assert "Support is broken" in sig.reason
    assert "LONG stays" not in sig.reason


def test_broken_swing_is_no_longer_the_active_level():
    from trend_bot.strategy import _read

    bars = _support_hammer_bars()
    view = _read(bars)
    close = bars[-2]["close"]
    assert view["support"] <= close * 1.01
    assert view["resistance"] > close
    assert view["support"] < view["resistance"]


def test_forming_hammer_does_not_enter_before_the_candle_closes():
    bars = _support_hammer_bars()
    closed_hammer = bars[-2]
    bars[-2] = _bar(closed_hammer["time"], 99.4, 99.5, 99.3, 99.35)
    bars[-1] = closed_hammer
    sig = analyze("BTCUSDT", bars, closed_hammer["close"])
    assert sig.side == "WAIT"


def test_price_below_support_is_not_called_at_support():
    bars = _support_hammer_bars()
    sig = analyze("BTCUSDT", bars, 97.4)
    assert sig.side == "WAIT"
    assert sig.entry_ok is False
    assert "Support is broken" in sig.reason
    assert "LONG stays" not in sig.reason


def _hour_downtrend():
    hours = []
    t = 1_700_000_000
    px = 130.0

    def add(o, h, l, c):
        nonlocal t
        hours.append({"time": t, "open": o, "high": h, "low": l, "close": c, "volume": 1})
        t += 3600

    def walk(end, steps):
        nonlocal px
        step = (end - px) / steps
        for _ in range(steps):
            o = px
            c = px + step
            add(o, max(o, c) + 0.05, min(o, c) - 0.05, c)
            px = c

    walk(128, 4)
    add(px, px + 1.4, px - 0.04, px - 0.02)  # swing high
    px -= 0.02
    walk(120, 5)
    add(px, px + 0.04, px - 1.2, px + 0.02)  # swing low
    px += 0.02
    walk(124, 4)
    add(px, px + 0.8, px - 0.04, px - 0.02)  # lower high
    px -= 0.02
    walk(116, 5)
    add(px, px + 0.04, px - 1.4, px + 0.02)  # lower low
    px += 0.02
    walk(117, 3)
    add(px, px + 0.05, px - 0.05, px)  # forming
    return hours


def test_fifteen_minute_candle_is_the_trade_read():
    bars = _support_hammer_bars()
    sig = analyze("BTCUSDT", bars, 99.08)
    assert sig.side == "LONG", sig.reason
    assert "15m" in sig.reason
    assert "· 5m " not in sig.reason


def test_one_hour_downtrend_does_not_block_a_fifteen_minute_up_signal():
    from trend_bot.strategy import _read

    bars = _support_hammer_bars()
    hours = _hour_downtrend()
    assert _read(hours)["trend"] == "DOWN"
    sig = analyze("BTCUSDT", bars, 99.08, hours)
    assert sig.side == "LONG", sig.reason
    assert sig.pattern == "hammer"


def test_down_chart_does_not_open_another_short():
    bars = _support_hammer_bars()
    bars[-2] = _bar(bars[-2]["time"], 99.2, 99.3, 98.7, 98.8)
    sig = analyze("BTCUSDT", bars, 98.8)
    assert sig.side != "SHORT", sig.reason


def test_price_between_levels_is_a_confusion_zone():
    bars = _support_hammer_bars()
    bars[-2] = _bar(bars[-2]["time"], 101.4, 101.6, 101.2, 101.5)
    sig = analyze("BTCUSDT", bars, 101.5)
    assert sig.side == "WAIT"
    assert "Confusion zone" in sig.reason or "between" in sig.reason or "Looking only" in sig.reason


def test_long_waits_once_price_leaves_support():
    bars = _support_hammer_bars()
    sig = analyze("BTCUSDT", bars, 101.2)
    assert sig.side == "WAIT"
    assert sig.entry_ok is False
    assert "left support" in sig.reason
    assert "LONG stays" not in sig.reason


def test_pattern_away_from_the_level_does_not_trade():
    bars = _support_hammer_bars()
    bars[-2] = _bar(bars[-2]["time"], 106.0, 106.2, 105.6, 106.1)
    sig = analyze("BTCUSDT", bars, 106.1)
    assert sig.side == "WAIT"
    assert "level" in sig.reason or "confirmation" in sig.reason


def test_fill_rebuilds_one_r_from_the_fill():
    from trend_bot.strategy import fill_still_open, levels_from_fill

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


def test_wide_chart_stop_is_skipped():
    bars = _support_hammer_bars()
    bars[-2]["low"] = 90.0
    sig = analyze("BTCUSDT", bars, 99.08)
    assert sig.side == "WAIT"
    assert sig.entry_ok is False
    assert "1.25%" in sig.reason
    assert "LONG stays" not in sig.reason


def test_legacy_strategy_backup_still_loads():
    from trend_bot.strategy_legacy import RR as OLD_RR

    assert OLD_RR == 2.0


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


def test_long_entry_needs_the_close_back_above_support():
    from trend_bot.strategy import _tagged_support, _tagged_resistance

    held = _bar(1000, 99.2, 99.3, 98.9, 99.1)
    slipped = _bar(1000, 99.2, 99.3, 98.9, 98.95)
    assert _tagged_support(held, 99.0) is True
    assert _tagged_support(slipped, 99.0) is False
    rejected = _bar(1000, 100.8, 101.1, 100.7, 100.9)
    pushed = _bar(1000, 100.8, 101.1, 100.7, 101.05)
    assert _tagged_resistance(rejected, 101.0) is True
    assert _tagged_resistance(pushed, 101.0) is False


def test_paper_book_hits_take_profit_near_two_r(tmp_path):
    book = PaperBook(tmp_path / "paper.json", capital=300, risk_pct=0.5, leverage=3)
    opened = book.open_trade(
        {
            "symbol": "BTCUSDT",
            "side": "LONG",
            "entry": 100.0,
            "stop": 99.0,
            "take": 102.0,
            "rr": 2.0,
            "reason": "test",
        }
    )
    assert opened is not None
    closed = book.mark({"BTCUSDT": 102.0})
    assert len(closed) == 1
    assert closed[0]["why"] == "TP"
    assert closed[0]["pnl"] > 0
    stats = book.stats()
    assert stats["wins"] == 1
    assert stats["profit_factor"] > 0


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


def test_shooting_star_after_the_drop_is_not_a_short():
    from trend_bot.strategy import _turned_at_high, _turned_at_low

    dropped = [
        _bar(1000, 10.4, 10.5, 10.3, 10.35),
        _bar(1300, 10.35, 10.4, 10.1, 10.15),
        _bar(1600, 10.15, 10.2, 9.9, 9.95),
        _bar(1900, 9.95, 10.0, 9.8, 9.85),
        _bar(2200, 9.85, 9.9, 9.7, 9.75),
        _bar(2500, 9.75, 9.82, 9.68, 9.72),
        _bar(2800, 9.72, 9.8, 9.66, 9.7),
        _bar(3100, 9.7, 9.78, 9.64, 9.66),
    ]
    assert _turned_at_high(dropped) is False
    topped = [
        _bar(1000, 9.6, 9.7, 9.55, 9.65),
        _bar(1300, 9.65, 9.8, 9.6, 9.75),
        _bar(1600, 9.75, 9.9, 9.7, 9.85),
        _bar(1900, 9.85, 10.0, 9.8, 9.95),
        _bar(2200, 9.95, 10.1, 9.9, 10.05),
        _bar(2500, 10.05, 10.2, 10.0, 10.15),
        _bar(2800, 10.15, 10.35, 10.1, 10.3),
        _bar(3100, 10.3, 10.5, 10.22, 10.28),
    ]
    assert _turned_at_high(topped) is True
    assert _turned_at_low(topped) is False
    after_high = topped[:-1] + [_bar(3400, 10.28, 10.3, 10.05, 10.08)]
    assert _turned_at_high(after_high) is False
    assert _turned_at_high(after_high, 3) is True


def test_strong_candle_alone_is_not_an_entry_pattern():
    from trend_bot.strategy import _candle_read, _pattern

    bars = [
        _bar(1000, 10.2, 10.3, 9.8, 10.1),
        _bar(1300, 10.1, 10.15, 9.7, 9.9),
        _bar(1600, 9.85, 9.88, 9.3, 9.35),
    ]
    assert _pattern(bars, "SHORT") == ""
    _bull, bear = _candle_read(bars, "")
    assert bear == "strong bearish candle"


def test_close_levels_are_not_a_trade():
    from trend_bot.strategy import _range_too_close

    assert _range_too_close(42.14, 42.18, 42.16) is True
    assert _range_too_close(98.8, 104.9, 99.08) is False
    bars = _support_hammer_bars()
    sig = analyze("BTCUSDT", bars, 99.08)
    assert sig.side == "LONG"
    assert "too close" not in sig.reason


def test_bullish_candle_read_blocks_a_short_retest():
    from trend_bot.strategy import _candle_read, _hammer

    hammer = _bar(1600, 10.05, 10.06, 9.70, 10.02)
    prev = _bar(1300, 10.20, 10.22, 10.00, 10.04)
    older = _bar(1000, 10.30, 10.32, 10.18, 10.20)
    assert _hammer(hammer)
    bull, bear = _candle_read([older, prev, hammer], "")
    assert bull == "hammer"
    assert bear == ""


def test_opposite_signal_closes_now_and_wait_is_not_a_change():
    from trend_bot.engine import FLIP_WAIT_SEC, close_reason, flip_ready, should_close_move, should_leave, should_reverse

    assert FLIP_WAIT_SEC == 0
    assert should_reverse("LONG", "SHORT") is True
    assert should_reverse("SHORT", "LONG") is True
    assert should_reverse("LONG", "LONG") is False
    assert should_reverse("SHORT", "WAIT") is False
    assert should_reverse("LONG", "WAIT") is False
    assert should_leave("SHORT", "WAIT") is False
    assert should_close_move("LONG", close=98.9, support=99.0) is False
    assert should_close_move("LONG", close=98.7, support=99.0) is True
    assert should_close_move("LONG", close=99.2, support=99.0) is False
    assert should_close_move("LONG", broke_low=True) is True
    assert should_close_move("LONG", close=101.0, resistance=100.0, broke_high=True) is False
    assert should_close_move("SHORT", close=100.2, resistance=100.0) is False
    assert should_close_move("SHORT", close=100.3, resistance=100.0) is True
    assert should_close_move("SHORT", close=99.8, resistance=100.0) is False
    assert should_close_move("SHORT", broke_high=True) is True
    assert should_close_move("SHORT", close=98.0, support=99.0, broke_low=True) is False
    assert close_reason("LONG", "SHORT") == "SIGNAL"
    assert close_reason("LONG", "WAIT", close=98.7, support=99.0) == "MOVE"
    assert close_reason("LONG", "WAIT", close=98.9, support=99.0) == ""
    assert close_reason("SHORT", "WAIT", close=100.3, resistance=100.0) == "MOVE"
    assert flip_ready(1000, 1000) is True
    assert flip_ready(0, 2000) is False


def test_opposite_close_can_open_the_new_side_on_the_same_scan(tmp_path):
    from trend_bot.engine import close_reason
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
    assert close_reason("LONG", "WAIT", close=100.2, support=99.0, resistance=102.0) == ""
    assert close_reason("LONG", "SHORT", close=100.2, support=99.0, resistance=102.0) == "SIGNAL"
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


def test_open_trade_exits_only_when_trend_flips():
    from trend_bot.engine import should_exit_trend, trend_supports

    assert trend_supports("SHORT", "DOWN", "DOWN") is True
    assert trend_supports("LONG", "UP", "UP") is True
    assert should_exit_trend("SHORT", "DOWN", "DOWN") is False
    assert should_exit_trend("SHORT", "UP", "DOWN") is True
    assert should_exit_trend("LONG", "UP", "DOWN") is True
    assert should_exit_trend("SHORT", "DOWN", "DOWN", stale=True) is False
    assert should_exit_trend("SHORT", "—", "DOWN") is False


def test_open_trade_chart_keeps_the_entry_pattern():
    from trend_bot.engine import entry_candle, entry_pattern
    from trend_bot.strategy import Signal, chart_overlays

    reason = "SHORT · bias 1h RANGE · 15m RANGE · 5m DOWN · break and retest rejected the broken low · SL beyond the swing high · TP support"
    assert entry_pattern(reason) == "break and retest"
    opened = 1_798_142_706  # 02:05:06, after the 02:00 five-minute candle closed
    tf, candle = entry_candle(opened, reason)
    assert tf == "5m"
    assert candle == opened - (opened % 300) - 300

    bars = _support_hammer_bars()
    waiting = analyze("BTCUSDT", bars, 99.08)
    waiting.side = "WAIT"
    waiting.pattern = ""
    blank = chart_overlays(bars, waiting)
    assert blank["pattern"] == ""
    held = Signal(**{**waiting.__dict__, "side": "SHORT", "pattern": "break and retest"})
    shown = chart_overlays(bars, held, int(bars[-3]["time"]))
    marks = [mark for mark in shown["markers"] if mark["text"] == "break and retest"]
    assert marks and marks[0]["time"] == int(bars[-3]["time"])


def test_new_trades_require_20m_quote_volume():
    from trend_bot.live import MIN_TRADE_QUOTE_VOLUME

    assert MIN_TRADE_QUOTE_VOLUME == 20_000_000


def test_sweep_alone_is_not_an_entry():
    from trend_bot.strategy import _read

    bars = _support_hammer_bars()
    bars[-2] = _bar(bars[-2]["time"], 99.00, 99.08, 98.70, 99.04)
    view = _read(bars)
    assert view["sweep"] == "bullish liquidity sweep"
    sig = analyze("BTCUSDT", bars, 99.04)
    assert sig.pattern != "bullish liquidity sweep"
    assert sig.side != "LONG" or sig.pattern != "bullish liquidity sweep"


def test_best_rated_candle_patterns_are_read():
    from trend_bot.strategy import _pattern, _three_black_crows, _three_outside_up, _three_white_soldiers

    outside = [
        _bar(1000, 10.4, 10.45, 10.1, 10.15),
        _bar(1900, 10.12, 10.55, 10.08, 10.5),
        _bar(2800, 10.48, 10.7, 10.42, 10.66),
    ]
    assert _three_outside_up(outside[0], outside[1], outside[2])
    assert _pattern(outside, "LONG") == "three outside up"

    soldiers = [
        _bar(1000, 10.0, 10.42, 9.98, 10.4),
        _bar(1900, 10.2, 10.72, 10.18, 10.7),
        _bar(2800, 10.5, 11.02, 10.48, 11.0),
    ]
    assert _three_white_soldiers(soldiers[0], soldiers[1], soldiers[2])
    assert _pattern(soldiers, "LONG") == "three white soldiers"

    crows = [
        _bar(1000, 11.0, 11.02, 10.58, 10.6),
        _bar(1900, 10.8, 10.82, 10.28, 10.3),
        _bar(2800, 10.5, 10.52, 9.98, 10.0),
    ]
    assert _three_black_crows(crows[0], crows[1], crows[2])
    assert _pattern(crows, "SHORT") == "three black crows"


def test_double_top_waits_for_the_neckline_close():
    from trend_bot.strategy import _confirmed_double_top

    highs = [
        {"price": 10.5, "index": 10},
        {"price": 10.52, "index": 20},
    ]
    lows = [{"price": 10.1, "index": 15}]
    waiting = [
        _bar(1000, 10.4, 10.45, 10.3, 10.35),
        _bar(1900, 10.35, 10.4, 10.2, 10.25),
    ]
    assert _confirmed_double_top(waiting, highs, lows) == ("", 0.0)
    confirmed = waiting[:-1] + [_bar(1900, 10.2, 10.22, 9.95, 10.0)]
    name, extreme = _confirmed_double_top(confirmed, highs, lows)
    assert name == "double top"
    assert extreme == 10.52


def _plain_support_bars():
    bars = _support_hammer_bars()
    bars[-2] = _bar(bars[-2]["time"], 98.92, 99.18, 98.78, 99.02)
    bars[-1] = _bar(bars[-1]["time"], 99.02, 99.06, 98.98, 99.04)
    return bars


def _five_minute_hammer(support, stamp):
    bars = []
    px = support + 1.6
    for i in range(12):
        opened = px
        close = px - 0.12
        bars.append(_bar(stamp - (14 - i) * 300, opened, opened + 0.04, close - 0.03, close))
        px = close
    bars.append(_bar(stamp + 300, support + 0.22, support + 0.26, support + 0.05, support + 0.08))
    bars.append(_bar(stamp + 600, support + 0.06, support + 0.12, support - 0.40, support + 0.10))
    bars.append(_bar(stamp + 900, support + 0.10, support + 0.14, support + 0.06, support + 0.11))
    return bars


def _invert_bars(bars, mid=200):
    return [_bar(bar["time"], mid - bar["open"], mid - bar["low"], mid - bar["high"], mid - bar["close"]) for bar in bars]


def test_closed_five_minute_candle_can_confirm_a_fifteen_minute_long():
    from trend_bot.engine import close_reason
    from trend_bot.strategy import _read

    bars = _plain_support_bars()
    view = _read(bars)
    quiet = analyze("BTCUSDT", bars, 99.08)
    assert quiet.side == "WAIT", quiet.reason
    bars_5m = _five_minute_hammer(view["support"], bars[-2]["time"])
    sig = analyze("BTCUSDT", bars, 99.08, bars_5m=bars_5m)
    assert sig.side == "LONG", sig.reason
    assert sig.pattern == "hammer"
    assert sig.pattern_tf == "5m"
    assert sig.entry_ok is True
    assert "· 5m " in sig.reason
    assert sig.close_side == "WAIT"
    assert close_reason("SHORT", sig.close_side, close=99.08, support=view["support"]) == ""
    assert sig.pattern_time == bars_5m[-2]["time"]


def test_forming_five_minute_candle_does_not_open_a_trade():
    from trend_bot.strategy import _read

    bars = _plain_support_bars()
    support = _read(bars)["support"]
    bars_5m = _five_minute_hammer(support, bars[-2]["time"])
    hammer = bars_5m[-2]
    bars_5m[-2] = _bar(hammer["time"], support + 0.20, support + 0.24, support + 0.10, support + 0.18)
    bars_5m[-1] = hammer
    sig = analyze("BTCUSDT", bars, 99.08, bars_5m=bars_5m)
    assert sig.side == "WAIT", sig.reason
    assert sig.entry_ok is False


def test_five_minute_candle_away_from_the_fifteen_minute_level_does_not_trade():
    from trend_bot.strategy import _read

    bars = _plain_support_bars()
    support = _read(bars)["support"]
    bars_5m = _five_minute_hammer(support, bars[-2]["time"])
    bars_5m[-2] = _bar(bars_5m[-2]["time"], support + 1.2, support + 1.25, support + 0.85, support + 1.22)
    sig = analyze("BTCUSDT", bars, 99.08, bars_5m=bars_5m)
    assert sig.side == "WAIT", sig.reason


def test_five_minute_hammer_does_not_long_an_up_fifteen_minute_chart():
    from trend_bot.strategy import _chart_side, _read

    up = _invert_bars(_support_hammer_bars())
    resistance = _read(up)["resistance"]
    up[-2] = _bar(up[-2]["time"], resistance - 0.08, resistance + 0.01, resistance - 0.16, resistance - 0.02)
    up[-1] = _bar(up[-1]["time"], resistance - 0.02, resistance + 0.01, resistance - 0.06, resistance - 0.01)
    view = _read(up)
    assert _chart_side(view["closed"], view["trend"]) == "UP"
    bars_5m = _five_minute_hammer(view["support"], up[-2]["time"])
    sig = analyze("BTCUSDT", up, up[-2]["close"], bars_5m=bars_5m)
    assert sig.side != "LONG", sig.reason


def test_confusion_zone_blocks_a_five_minute_confirmation():
    from trend_bot.strategy import _read

    bars = _support_hammer_bars()
    bars[-2] = _bar(bars[-2]["time"], 101.4, 101.6, 101.2, 101.5)
    bars[-1] = _bar(bars[-1]["time"], 101.5, 101.55, 101.45, 101.5)
    support = _read(_support_hammer_bars())["support"]
    sig = analyze("BTCUSDT", bars, 101.5, bars_5m=_five_minute_hammer(support, bars[-2]["time"]))
    assert sig.side == "WAIT"
    assert "Confusion zone" in sig.reason


def test_fifteen_minute_confirmation_still_works_without_five_minute_bars():
    sig = analyze("BTCUSDT", _support_hammer_bars(), 99.08)
    assert sig.side == "LONG", sig.reason
    assert sig.pattern_tf == "15m"
    assert sig.close_side == "LONG"
    assert "· 5m " not in sig.reason


def test_scan_closes_from_the_fifteen_minute_side():
    from pathlib import Path

    source = Path("trend_bot/engine.py").read_text()
    scan = source.split("def _scan")[1].split("def _sync_book")[0]
    assert 'klines(symbol, "4h"' in source
    assert "close_side" not in scan
    assert "_issue_four_hour" in scan
    assert "_try_four_hour_entries" in scan


def _swing_bars(rows, t0=1_700_000_000):
    bars = []
    for i, (high, low, close) in enumerate(rows):
        bars.append(_bar(t0 + i * 300, close, high, low, close))
    return bars


def test_closed_five_minute_swing_break_closes_a_profitable_long():
    from trend_bot.engine import profit_swing_break

    # A swing low needs two candles on each side. The last bar is still forming.
    rows = [
        (100.4, 99.8, 100.2),
        (100.6, 100.0, 100.4),
        (100.5, 99.6, 99.9),
        (100.3, 99.7, 100.1),
        (100.8, 100.1, 100.6),
        (100.7, 100.2, 100.4),
        (100.5, 99.4, 99.5),
        (99.6, 99.3, 99.4),
    ]
    bars = _swing_bars(rows)
    opened = bars[0]["time"]
    assert profit_swing_break("LONG", 100.0, opened, bars) is True
    forming = bars[:-1] + [_bar(bars[-1]["time"], 100.4, 100.5, 99.2, 99.3)]
    forming[-2] = _bar(forming[-2]["time"], 100.4, 100.5, 100.1, 100.3)
    assert profit_swing_break("LONG", 100.0, opened, forming) is False
    quiet = _swing_bars([(100.2, 99.9, 100.0)] * 8)
    assert profit_swing_break("LONG", 100.0, quiet[0]["time"], quiet) is False


def test_closed_five_minute_swing_break_closes_a_profitable_short():
    from trend_bot.engine import profit_swing_break

    rows = [
        (100.2, 99.6, 99.8),
        (100.0, 99.4, 99.6),
        (100.4, 99.5, 100.1),
        (100.3, 99.7, 99.9),
        (99.9, 99.2, 99.4),
        (99.8, 99.3, 99.6),
        (100.6, 99.5, 100.5),
        (100.7, 100.4, 100.6),
    ]
    bars = _swing_bars(rows)
    assert profit_swing_break("SHORT", 100.0, bars[0]["time"], bars) is True
    assert profit_swing_break("SHORT", 100.0, bars[0]["time"], bars[:-1] + [bars[-1]]) is True


def test_long_does_not_chase_a_confirmation_close_away_from_support():
    from trend_bot.strategy import NEAR, _read

    bars = _support_hammer_bars()
    support = _read(bars)["support"]
    close = support * (1 + NEAR) + 0.08
    bars[-2] = _bar(bars[-2]["time"], support + 0.16, close + 0.02, support - 0.25, close)
    sig = analyze("BTCUSDT", bars, support + 0.05)
    assert sig.side == "WAIT", sig.reason
    assert sig.entry_ok is False
    assert "Confirmation close left support" in sig.reason
    assert "0.25% level band" in sig.reason
    assert sig.close_side == "LONG"
    assert "LONG stays" not in sig.reason


def _resistance_star_bars(close_gap):
    from trend_bot.strategy import _read

    up = _invert_bars(_support_hammer_bars())
    # The inverted close can sit on the swing high. Place the shooting star under the held resistance.
    resistance = _read(up)["resistance"] or 101.20
    close = resistance - close_gap
    up[-2] = _bar(up[-2]["time"], close + 0.10, resistance + 0.90, close - 0.15, close)
    up[-1] = _bar(up[-1]["time"], close, close + 0.04, close - 0.05, close - 0.02)
    resistance = _read(up)["resistance"]
    close = resistance - close_gap
    up[-2] = _bar(up[-2]["time"], close + 0.10, resistance + 0.90, close - 0.15, close)
    up[-1] = _bar(up[-1]["time"], close, close + 0.04, close - 0.05, close - 0.02)
    return up, _read(up)["resistance"]


def test_short_does_not_chase_a_confirmation_close_away_from_resistance():
    from trend_bot.strategy import NEAR

    bars, resistance = _resistance_star_bars(0.0)
    close = resistance * (1 - NEAR) - 0.01
    bars[-2] = _bar(bars[-2]["time"], close + 0.01, resistance + 0.08, close - 0.02, close)
    sig = analyze("BTCUSDT", bars, resistance - 0.02)
    assert sig.side == "WAIT", sig.reason
    assert sig.entry_ok is False
    assert "Confirmation close left resistance" in sig.reason
    assert "0.25% level band" in sig.reason
    assert sig.close_side == "SHORT"
    assert "SHORT stays" not in sig.reason


def test_short_confirmation_close_inside_the_level_band_can_still_enter():
    from trend_bot.strategy import NEAR

    bars, resistance = _resistance_star_bars(0.02)
    close = bars[-2]["close"]
    assert (resistance - close) / resistance <= NEAR
    sig = analyze("BTCUSDT", bars, resistance - 0.02)
    assert sig.side == "SHORT", sig.reason
    assert sig.entry_ok is True
    assert "0.25% level band" not in sig.reason


def test_confirmation_close_inside_the_level_band_can_still_enter():
    from trend_bot.strategy import NEAR, _read

    bars = _support_hammer_bars()
    support = _read(bars)["support"]
    close = bars[-2]["close"]
    assert (close - support) / support <= NEAR
    live = bars[-2]["close"]
    assert live > support
    sig = analyze("BTCUSDT", bars, live)
    assert sig.side == "LONG", sig.reason
    assert sig.entry_ok is True
    assert "0.25% level band" not in sig.reason


def test_five_minute_confirmation_close_away_from_support_does_not_chase():
    from trend_bot.strategy import NEAR, _read

    bars = _plain_support_bars()
    support = _read(bars)["support"]
    bars_5m = _five_minute_hammer(support, bars[-2]["time"])
    close = support * (1 + NEAR) + 0.08
    bars_5m[-2] = _bar(bars_5m[-2]["time"], support + 0.16, close + 0.02, support - 0.40, close)
    sig = analyze("BTCUSDT", bars, support + 0.05, bars_5m=bars_5m)
    assert sig.side == "WAIT", sig.reason
    assert sig.entry_ok is False
    assert "Confirmation close left support" in sig.reason
    assert sig.close_side == "WAIT"
    assert "LONG stays" not in sig.reason


def test_forming_candle_still_does_not_open_when_the_close_would_be_away():
    bars = _support_hammer_bars()
    closed = bars[-2]
    bars[-2] = _bar(closed["time"], 99.00, 99.04, 98.96, 99.01)
    bars[-1] = _bar(closed["time"] + 900, 99.20, 99.40, 98.55, 99.36)
    sig = analyze("BTCUSDT", bars, 99.36)
    assert sig.side == "WAIT", sig.reason
    assert sig.entry_ok is False


def test_nearby_noise_low_is_not_the_support():
    from trend_bot.strategy import _read

    bars = _support_hammer_bars()
    clear = _read(bars)["support"]
    # A small pivot just above the held swing. Later highs stay inside 0.5%.
    bars[-6] = _bar(bars[-6]["time"], 99.10, 99.16, 98.96, 99.04)
    bars[-5] = _bar(bars[-5]["time"], 99.04, 99.12, 99.00, 99.06)
    bars[-4] = _bar(bars[-4]["time"], 99.06, 99.14, 99.01, 99.08)
    bars[-3] = _bar(bars[-3]["time"], 99.08, 99.15, 99.00, 99.05)
    view = _read(bars)
    assert view["support"] == clear
    assert view["support_note"] == "swing low held"
    assert view["support"] < 98.96


def test_swing_price_never_left_is_not_a_level():
    from trend_bot.strategy import _read, _swing_held

    bars = _support_hammer_bars()
    view = _read(bars)
    quiet = {"index": len(view["closed"]) - 4, "price": view["closed"][-4]["low"]}
    # Flatten the last candles so the recent low was never left by 0.5%.
    for bar in view["closed"][-3:]:
        bar["high"] = quiet["price"] * 1.002
        bar["low"] = quiet["price"]
        bar["close"] = quiet["price"] * 1.001
    assert _swing_held(view["closed"], quiet, "low") is False


def test_unclear_level_skips_the_trade():
    bars = _support_hammer_bars()
    # Remove the held swing by closing through every prior swing low, then leave only a noise low.
    for bar in bars[:-1]:
        if bar["low"] < 98.9:
            bar["low"] = 99.4
            if bar["close"] < 99.4:
                bar["close"] = 99.5
            if bar["open"] < 99.4:
                bar["open"] = 99.5
    bars[-2] = _bar(bars[-2]["time"], 99.6, 99.7, 99.45, 99.55)
    bars[-1] = _bar(bars[-1]["time"], 99.55, 99.62, 99.5, 99.58)
    sig = analyze("BTCUSDT", bars, 99.58)
    assert sig.side == "WAIT", sig.reason
    assert "Level is unclear" in sig.reason
    assert sig.support_note == "not a clear swing"
    assert sig.entry_ok is False


def test_chart_and_signal_show_why_the_level_is_held():
    from trend_bot.strategy import chart_overlays

    bars = _support_hammer_bars()
    sig = analyze("BTCUSDT", bars, 99.04)
    assert sig.side == "LONG", sig.reason
    assert sig.support_note == "swing low held"
    assert "swing low held" in sig.reason
    ov = chart_overlays(bars, sig)
    assert ov["support_note"] == "swing low held"
    assert ov["resistance_note"] == "swing high held"


def test_swing_close_keeps_the_fifteen_minute_rules():
    from pathlib import Path

    source = Path("trend_bot/engine.py").read_text()
    scan = source.split("def _scan")[1].split("def _sync_book")[0]
    assert "profit_swing_break" not in scan
    assert 'why = "SWING"' not in scan
    assert "No swing or flip close." in scan


def _held_high_chart(close):
    """Two held swing highs. The last close is set by the caller."""
    bars = []
    t = 1_700_006_400
    px = 100.0
    for _ in range(16):
        bars.append(_bar(t, px, px + 0.15, px - 0.15, px + 0.05))
        t += 900
        px += 0.05
    # First swing high, then price leaves it by more than 0.5%.
    bars.append(_bar(t, 101.0, 102.40, 100.90, 101.10))
    t += 900
    for price in (100.6, 100.2, 99.8, 99.5, 99.3, 99.2):
        bars.append(_bar(t, price + 0.1, price + 0.2, price - 0.1, price))
        t += 900
    # Higher swing high, then price leaves it and returns.
    bars.append(_bar(t, 100.4, 103.10, 100.3, 100.5))
    t += 900
    for price in (100.1, 99.7, 99.4, 99.2, 99.0, 98.9):
        bars.append(_bar(t, price + 0.1, price + 0.2, price - 0.1, price))
        t += 900
    for price in (99.2, 99.6, 100.0, 100.4, 100.8, 101.2, 101.6, 102.0):
        bars.append(_bar(t, price - 0.1, price + 0.1, price - 0.2, price))
        t += 900
    bars.append(_bar(t, close, close + 0.08, close - 0.08, close))
    t += 900
    bars.append(_bar(t, close, close + 0.04, close - 0.04, close))
    return bars


def test_resistance_already_closed_above_uses_the_higher_held_swing():
    from trend_bot.strategy import _read

    bars = _held_high_chart(102.55)
    view = _read(bars)
    assert bars[-2]["close"] > 102.40
    assert view["resistance"] == 103.10
    assert view["resistance_note"] == "swing high held"


def test_resistance_already_closed_above_is_unclear_without_a_higher_swing():
    from trend_bot.strategy import _read

    bars = _held_high_chart(103.25)
    view = _read(bars)
    assert bars[-2]["close"] > 103.10
    assert view["resistance"] == 0.0
    assert view["resistance_note"] == "not a clear swing"


def test_support_already_closed_below_uses_the_lower_held_swing():
    from trend_bot.strategy import _read

    bars = _support_hammer_bars()
    support = _read(bars)["support"]
    # Close through the nearest support, but not through a lower held swing if one remains.
    bars[-2] = _bar(bars[-2]["time"], support - 0.02, support + 0.04, support - 0.08, support - 0.05)
    view = _read(bars)
    assert view["support"] == 0.0 or view["support"] < bars[-2]["close"]
    if view["support"]:
        assert view["support"] < support
    else:
        assert view["support_note"] == "not a clear swing"


def test_stop_inside_normal_fifteen_minute_noise_does_not_open():
    from trend_bot.strategy import _normal_15m_noise, _read

    bars = _support_hammer_bars()
    # Pull the signal low up so the chart stop stays beyond the swing but inside recent 15m noise.
    support = _read(bars)["support"]
    bars[-2] = _bar(bars[-2]["time"], 98.96, 99.04, 98.70, 99.02)
    sig = analyze("BTCUSDT", bars, 99.02)
    noise = _normal_15m_noise(bars[:-1])
    assert sig.side == "WAIT", sig.reason
    assert sig.stop < 98.70
    assert sig.stop < support or sig.stop < 98.70
    assert sig.entry_ok is False
    assert "normal 15m noise" in sig.reason
    assert "LONG stays" not in sig.reason
    assert noise > 0
    assert abs(sig.entry - sig.stop) / sig.entry < noise


def test_stop_beyond_normal_fifteen_minute_noise_can_still_open():
    bars = _support_hammer_bars()
    sig = analyze("BTCUSDT", bars, 99.08)
    assert sig.side == "LONG", sig.reason
    assert sig.entry_ok is True
    assert sig.stop < 98.28


def test_short_does_not_fill_after_price_moves_back_through_resistance():
    bars, resistance = _resistance_star_bars(0.02)
    assert bars[-2]["close"] < resistance
    sig = analyze("BTCUSDT", bars, resistance + 0.01)
    assert sig.side == "WAIT", sig.reason
    assert sig.entry_ok is False
    assert "Resistance is broken" in sig.reason
    assert "SHORT stays" not in sig.reason


def test_long_does_not_fill_after_price_moves_back_through_support():
    from trend_bot.strategy import _read

    bars = _support_hammer_bars()
    support = _read(bars)["support"]
    assert bars[-2]["close"] > support
    sig = analyze("BTCUSDT", bars, support - 0.02)
    assert sig.side == "WAIT", sig.reason
    assert sig.entry_ok is False
    assert "Support is broken" in sig.reason
    assert "LONG stays" not in sig.reason


def test_hammer_after_a_close_below_support_is_not_a_long():
    from trend_bot.strategy import _read

    bars = _plain_support_bars()
    support = _read(bars)["support"]
    bars_5m = _five_minute_hammer(support, bars[-2]["time"])
    # The hammer still has the shape, but its close finished below support.
    hammer = bars_5m[-2]
    bars_5m[-2] = _bar(hammer["time"], support - 0.02, support + 0.02, support - 0.40, support - 0.05)
    sig = analyze("BTCUSDT", bars, support - 0.04, bars_5m=bars_5m)
    assert sig.side != "LONG", sig.reason
    assert sig.entry_ok is False
    assert "LONG stays" not in sig.reason
    assert sig.pattern != "hammer"


def test_long_needs_a_close_back_at_or_above_support():
    from trend_bot.strategy import _read

    bars = _support_hammer_bars()
    support = _read(bars)["support"]
    bars[-2] = _bar(bars[-2]["time"], support - 0.04, support + 0.02, support - 0.50, support - 0.06)
    sig = analyze("BTCUSDT", bars, support - 0.03)
    assert sig.side != "LONG", sig.reason
    assert sig.entry_ok is False
    assert "LONG stays" not in sig.reason


def test_live_price_below_support_does_not_keep_a_long_setup():
    from trend_bot.strategy import _read

    bars = _plain_support_bars()
    support = _read(bars)["support"]
    bars_5m = _five_minute_hammer(support, bars[-2]["time"])
    held = analyze("BTCUSDT", bars, 99.08, bars_5m=bars_5m)
    assert held.side == "LONG", held.reason
    sig = analyze("BTCUSDT", bars, support - 0.02, bars_5m=bars_5m)
    assert sig.side != "LONG", sig.reason
    assert sig.entry_ok is False
    assert "LONG stays" not in sig.reason
    assert "Support is broken" in sig.reason or sig.side == "WAIT"


def test_shooting_star_after_a_close_above_resistance_is_not_a_short():
    bars, resistance = _resistance_star_bars(0.02)
    bars[-2] = _bar(bars[-2]["time"], resistance + 0.02, resistance + 0.40, resistance - 0.02, resistance + 0.05)
    sig = analyze("BTCUSDT", bars, resistance + 0.04)
    assert sig.side != "SHORT", sig.reason
    assert sig.entry_ok is False
    assert "SHORT stays" not in sig.reason


def test_short_needs_a_close_back_at_or_below_resistance():
    bars, resistance = _resistance_star_bars(0.02)
    sig = analyze("BTCUSDT", bars, resistance + 0.03)
    assert sig.side != "SHORT", sig.reason
    assert sig.entry_ok is False
    assert "SHORT stays" not in sig.reason


def test_candle_alone_does_not_create_a_signal():
    bars = _support_hammer_bars()
    # A hammer shape away from the held support is only a candle. The chart plan has not passed.
    bars[-2] = _bar(bars[-2]["time"], 101.4, 101.5, 100.6, 101.35)
    sig = analyze("BTCUSDT", bars, 101.35)
    assert sig.side == "WAIT", sig.reason
    assert sig.entry_ok is False
    assert sig.pattern == ""
    assert "Plan:" in sig.reason


def test_chart_plan_steps_are_shown_before_a_pattern_can_confirm():
    from trend_bot.strategy import chart_overlays

    bars = _support_hammer_bars()
    sig = analyze("BTCUSDT", bars, 99.08)
    assert sig.side == "LONG", sig.reason
    assert "plan passed" in sig.reason
    names = [step["name"] for step in sig.plan_steps]
    assert names[:7] == ["structure", "level", "level state", "rejection", "location", "stop", "target"]
    assert all(step["state"] == "pass" for step in sig.plan_steps)
    assert sig.plan_steps[-1]["name"] == "confirmation"
    ov = chart_overlays(bars, sig)
    assert ov["plan_steps"] == sig.plan_steps


def test_failed_chart_plan_waits_even_when_a_hammer_is_present():
    bars = _support_hammer_bars()
    sig = analyze("BTCUSDT", bars, 97.4)
    assert sig.side == "WAIT", sig.reason
    assert "Support is broken" in sig.reason
    assert "Plan:" in sig.reason
    assert any(step["state"] == "fail" for step in sig.plan_steps)


def test_chart_shows_the_plan_panel_and_hides_trade_lines():
    from pathlib import Path

    script = Path("trend_bot/static/app.js").read_text()
    page = Path("trend_bot/static/index.html").read_text()
    assert 'id="chartPlan"' in page
    assert 'class="chart-stage"' in page
    assert page.index('id="chart"') < page.index('id="chartPlan"')
    assert "app.js?v=88" in page
    assert "app.css?v=28" in page
    assert "renderChartPlan" in script
    css = Path("trend_bot/static/app.css").read_text()
    assert "position: absolute" not in css.split(".chart-plan")[1].split(".chart-plan .plan-title")[0]
    assert "grid-template-columns: minmax(0, 1fr) 220px" in css
    assert ".chart-stage { grid-template-columns: 1fr; }" in css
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


def test_confirm_entry_reruns_the_chart_plan_on_the_executable_price():
    from trend_bot.engine import Engine

    bars = _support_hammer_bars()
    passed = analyze("BTCUSDT", bars, 99.08)
    assert passed.side == "LONG", passed.reason

    class FakeApi:
        def __init__(self, price):
            self.price = price

        def last_price(self, symbol):
            return self.price

        def klines(self, symbol, interval, limit=250, max_age=None):
            if interval == "5m":
                return []
            if interval == "1h":
                return _hour_bars("down")
            return bars

    engine = Engine.__new__(Engine)
    engine.api = FakeApi(99.08)
    engine.last_error = ""
    checked = engine.confirm_entry({"symbol": "BTCUSDT", "side": "LONG", "quote_volume": 50_000_000})
    assert checked is not None
    assert checked["entry"] == 99.08
    assert checked["side"] == "LONG"

    engine.api = FakeApi(97.4)
    assert engine.confirm_entry({"symbol": "BTCUSDT", "side": "LONG", "quote_volume": 50_000_000}) is None


def test_entry_zone_uses_exact_support_and_body_boundaries():
    from trend_bot.strategy import entry_zone, price_in_zone, zone_expires_at

    low, high = entry_zone("LONG", 100.0, 104.0, 100.4, 100.8)
    assert low == 100.0
    assert high == 100.25
    tight_low, tight_high = entry_zone("LONG", 100.0, 104.0, 100.1, 100.2)
    assert (tight_low, tight_high) == (100.0, 100.1)
    collapsed = entry_zone("LONG", 100.0, 104.0, 99.8, 100.1)
    assert collapsed == (100.0, 100.0)
    assert price_in_zone(100.0, 100.0, 100.25) is True
    assert price_in_zone(100.25, 100.0, 100.25) is True
    assert price_in_zone(100.2501, 100.0, 100.25) is False
    assert price_in_zone(99.999, 100.0, 100.25) is False

    short = entry_zone("SHORT", 96.0, 100.0, 99.7, 99.6)
    assert short == (99.75, 100.0)
    short_tight = entry_zone("SHORT", 96.0, 100.0, 99.9, 99.8)
    assert short_tight == (99.9, 100.0)
    assert price_in_zone(99.75, 99.75, 100.0) is True
    assert price_in_zone(99.749, 99.75, 100.0) is False
    assert zone_expires_at(1_700_000_000, "5m") == 1_700_000_000 + 300 + 6 * 300
    assert zone_expires_at(1_700_000_000, "15m") == 1_700_000_000 + 900 + 6 * 300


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


def test_zone_setup_cancels_on_expiry_break_opposite_and_stale():
    from trend_bot.engine import Engine

    engine = Engine.__new__(Engine)
    setup = {
        "symbol": "BTCUSDT",
        "side": "LONG",
        "support": 100.0,
        "resistance": 104.0,
        "pattern_time": 50,
        "expires_at": 1_000,
    }
    live = {"side": "WAIT", "close_side": "WAIT", "price": 100.4, "closed_close": 100.3, "pattern_time": 50}
    assert engine._setup_cancel_reason(setup, live, 999) == ""
    assert engine._setup_cancel_reason(setup, live, 1_000) == "expired"
    assert engine._setup_cancel_reason(setup, {**live, "price": 99.7}, 900) == "level break"
    assert engine._setup_cancel_reason(setup, {**live, "closed_close": 99.7}, 900) == "level break"
    assert engine._setup_cancel_reason(setup, {**live, "close_side": "SHORT"}, 900) == "opposite closed side"
    assert engine._setup_cancel_reason(setup, {**live, "stale": True}, 900) == "stale setup"
    assert engine._setup_cancel_reason(setup, None, 900) == "stale setup"
    changed = {**live, "side": "LONG", "pattern_time": 80}
    assert engine._setup_cancel_reason(setup, changed, 900) == "changed setup"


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


def test_fresh_signal_arms_a_setup_and_waits_for_the_zone(tmp_path):
    from trend_bot.engine import Engine
    from trend_bot.live import LiveBook

    class FakeApi:
        def klines(self, symbol, interval, limit=80, max_age=None):
            return [{"time": 1_000, "open": 100.4, "high": 100.9, "low": 100.1, "close": 100.8}]

    book = LiveBook(tmp_path / "live.json")
    engine = Engine.__new__(Engine)
    engine.api = FakeApi()
    engine.book = book
    engine.last_error = ""
    signal = {
        "symbol": "BTCUSDT",
        "side": "LONG",
        "support": 100.0,
        "resistance": 104.0,
        "stop": 99.0,
        "take": 102.0,
        "rr": 1.0,
        "pattern": "hammer",
        "pattern_tf": "15m",
        "pattern_time": 1_000,
        "quote_volume": 50_000_000,
        "reason": "plan passed",
        "price": 100.4,
    }
    engine._arm_setup(signal)
    pending = book.pending_setups()["BTCUSDT"]
    assert pending["zone_low"] == 100.0
    assert pending["zone_high"] == 100.25
    assert pending["expires_at"] == 1_000 + 900 + 6 * 300
    engine._arm_setup(signal)
    assert list(book.pending_setups()) == ["BTCUSDT"]

    calls = []

    def record(order):
        calls.append(order)
        return {"symbol": order["symbol"]}

    book.open_trade = record
    engine._try_zone_entries([{**signal, "price": 100.4, "quote_volume": 50_000_000}])
    assert calls == []
    engine._try_zone_entries([{**signal, "price": 100.2, "quote_volume": 1_000_000}])
    assert calls == []
    engine._try_zone_entries([{**signal, "price": 100.2, "quote_volume": 50_000_000}])
    assert len(calls) == 1
    assert calls[0]["zone_low"] == 100.0
    assert calls[0]["zone_high"] == 100.25
    assert "BTCUSDT" not in book.pending_setups()


def test_restart_keeps_a_pending_setup_until_it_expires(tmp_path):
    from trend_bot.engine import Engine
    from trend_bot.live import LiveBook

    path = tmp_path / "live.json"
    book = LiveBook(path)
    book.save_setup({
        "symbol": "BTCUSDT",
        "side": "LONG",
        "support": 100.0,
        "resistance": 104.0,
        "pattern_time": 50,
        "zone_low": 100.0,
        "zone_high": 100.25,
        "expires_at": 4_000_000_000,
    })
    engine = Engine.__new__(Engine)
    engine.book = LiveBook(path)
    live = {
        "symbol": "BTCUSDT",
        "side": "WAIT",
        "close_side": "WAIT",
        "price": 100.4,
        "closed_close": 100.3,
        "pattern_time": 50,
        "quote_volume": 50_000_000,
    }
    engine._review_setups([live], {})
    assert "BTCUSDT" in engine.book.pending_setups()
    engine.book.state["pending_setups"]["BTCUSDT"]["expires_at"] = 1
    engine.book.save()
    engine._review_setups([live], {})
    assert engine.book.pending_setups() == {}
    assert LiveBook(path).pending_setups() == {}


def test_confirm_zone_entry_requires_the_zone_and_room_at_the_live_price():
    import time
    from trend_bot.engine import Engine
    from trend_bot.four_hour import breakout

    now = int(time.time())
    confirmed = now - (now % 14400)
    if now - confirmed < 120:
        confirmed -= 14400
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
            start = int(time.time()) - 1440 * 60
            start -= start % 60
            for i in range(1440):
                rows.append({"time": start + i * 60, "open": 100.1, "high": 100.1, "low": 100.1, "close": 100.1, "quote_volume": 20000})
            return rows

    setup = plan.as_setup(20_000_000)
    setup["confirmed"] = now - 90
    setup["confirm_close_at"] = now - 90
    setup["expires_at"] = now + 600
    engine = Engine.__new__(Engine)
    engine.last_error = ""
    engine.started_at = now - 3600
    engine._day_volume = {}
    engine._day_bars = {}
    engine._day_lock = __import__("threading").Lock()
    engine._seed_bucket = 0
    engine._seed_used = 0

    class MarkApi(FakeApi):
        def mark_price(self, symbol):
            return self.price

    engine.api = MarkApi(100.3)
    assert engine.confirm_zone_entry(setup) is None

    engine.api = MarkApi(99.9)
    assert engine.confirm_zone_entry(setup) is None

    engine.api = MarkApi(100.1)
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

    def capture(method, path, params):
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
    engine._review_setups([{"symbol": "BTCUSDT", "side": "WAIT", "close_side": "WAIT", "price": 100.2, "closed_close": 100.2}], {})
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

    def capture(method, path, params):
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


def test_wlfi_replay_fill_was_outside_the_collapsed_zone():
    from trend_bot.strategy import entry_zone, price_in_zone

    zone = entry_zone("LONG", 0.00662, 0.006658, 0.006613, 0.006640)
    assert zone == (0.00662, 0.00662)
    assert price_in_zone(0.006627, zone[0], zone[1]) is False
    assert price_in_zone(0.006624, zone[0], zone[1]) is False
    assert price_in_zone(0.00662, zone[0], zone[1]) is True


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
    assert 'id="zoneBand"' in page
    assert 'id="zoneHighLabel"' in page
    assert 'id="zoneLowLabel"' in page
    assert "Entry zone" in page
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
    assert "Zone high" in script
    assert "Zone low" in script
    assert "thin-below" in script
    assert "Confirmation  " in script
    assert "Structure" in script
    assert "Pending  " in script
    assert "WAIT  " in script
    assert "reject · " in script
    assert 'mark.text !== "H"' in script
    assert "Day high" not in script
    assert "Prev day high" not in script
    assert "trendSeries.setData(ov.trendline" not in script
    assert '"SL"' not in script
    assert '"TP"' not in script
    assert ".zone-band" in css
    assert ".zone-band.thin .zone-high" in css
    assert ".chart-stage { grid-template-columns: 1fr; }" in css
    assert "chart_pending_setup" in source
    assert '"pending": pending' in source
    chart_fn = source.split("def _chart_live")[1].split("def state")[0]
    assert "save_setup" not in chart_fn
    assert "limit_ioc" not in chart_fn
    assert "app.js?v=88" in page
    assert "app.css?v=28" in page
