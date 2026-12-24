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
    bars.append(_bar(t, 98.96, 99.12, 98.55, 99.06))
    t += 900
    bars.append(_bar(t, 99.06, 99.10, 99.00, 99.08))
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
    assert "prev_high" in ov
    assert "trendline" in ov
    assert "event" in ov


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
    assert "fib" in sig.reason


def test_fib_stop_uses_786_until_price_is_past_it():
    from trend_bot.strategy import fib_stop, fibonacci

    fib = fibonacci([{"price": 110.0, "index": 20}], [{"price": 100.0, "index": 10}])
    stop, name = fib_stop("LONG", 104.0, fib, 103.6)
    assert name == "0.786"
    assert stop < 102.14
    stop, name = fib_stop("LONG", 101.2, fib, 100.8)
    assert name == "swing low"
    assert stop < 100.0


def test_fib_target_is_the_swing_high_then_the_extension():
    from trend_bot.strategy import fib_take, fibonacci

    fib = fibonacci([{"price": 110.0, "index": 20}], [{"price": 100.0, "index": 10}])
    take, name = fib_take("LONG", 104.0, 102.0, fib)
    assert name == "swing high"
    assert take == 110.0
    take, name = fib_take("LONG", 109.6, 108.8, fib)
    assert name == "1.272"
    assert take > 110.0
    take, name = fib_take("SHORT", 106.0, 108.0, fib)
    assert name == "swing low"
    assert take == 100.0
    take, name = fib_take("LONG", 111.4, 110.6, fib)
    assert name in {"1.272", "1.618", "2.0", "2.618"}
    assert take > 111.4


def test_fib_stop_follows_the_swing_that_matches_the_trade():
    from trend_bot.strategy import fib_stop, fibonacci

    down = fibonacci([{"price": 110.0, "index": 10}], [{"price": 100.0, "index": 20}])
    stop, name = fib_stop("LONG", 101.2, down, 100.8)
    assert name == "swing low"
    assert stop < 100.0
    stop, name = fib_stop("LONG", 108.4, down, 108.0)
    assert name == "0.786"
    assert stop < 107.86
    up = fibonacci([{"price": 110.0, "index": 20}], [{"price": 100.0, "index": 10}])
    stop, name = fib_stop("SHORT", 108.8, up, 109.2)
    assert name == "swing high"
    assert stop > 110.0
    stop, name = fib_stop("SHORT", 101.6, up, 102.0)
    assert name == "0.786"
    assert stop > 102.14
    prices = [level["price"] for level in down["levels"] if level["ratio"] == 1.272]
    assert 112.72 in prices
    assert 97.28 in prices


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
    assert sig.side == "LONG"
    assert sig.entry_ok is False
    assert "through the long stop" in sig.reason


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


def test_fifteen_minute_downtrend_blocks_a_five_minute_long():
    bars = _support_hammer_bars()
    down = _hour_downtrend()
    sig = analyze("BTCUSDT", bars, 99.08, None, down)
    assert sig.side == "WAIT"
    assert "15m" in sig.reason


def test_one_hour_downtrend_blocks_a_long():
    from trend_bot.strategy import _read

    bars = _support_hammer_bars()
    hours = _hour_downtrend()
    assert _read(hours)["trend"] == "DOWN"
    sig = analyze("BTCUSDT", bars, 99.08, hours)
    assert sig.side == "WAIT"
    assert "1h" in sig.reason


def test_long_waits_once_price_leaves_support():
    bars = _support_hammer_bars()
    sig = analyze("BTCUSDT", bars, 101.2)
    assert sig.side == "LONG"
    assert sig.entry_ok is False
    assert "left support" in sig.reason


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
    assert sig.side == "LONG"
    assert sig.entry_ok is False
    assert "1.25%" in sig.reason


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

        def market_order(self, *args, **kwargs):
            return {"avgPrice": "100.2"}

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


def test_live_book_allows_ten_open_trades(tmp_path):
    from trend_bot.live import LiveBook

    book = LiveBook(tmp_path / "live.json")
    assert book.max_open == 10
    assert book.margin_usdt == 3
    assert book.leverage == 10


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


def test_opposite_5m_reversal_after_entry_closes_the_short():
    from trend_bot.strategy import opposite_reversal

    bars = [
        _bar(1000, 10.2, 10.3, 10.0, 10.1),
        _bar(1300, 10.1, 10.15, 9.9, 9.95),
        _bar(1600, 9.94, 10.25, 9.93, 10.22),
        _bar(1900, 10.22, 10.24, 10.18, 10.2),
    ]
    assert opposite_reversal("SHORT", bars, 1600) == "bullish engulfing"
    assert opposite_reversal("SHORT", bars, 1900) == ""
    assert opposite_reversal("LONG", bars, 1600) == ""
    weak = [
        _bar(1000, 10.0, 10.1, 9.9, 10.05),
        _bar(1300, 10.05, 10.08, 10.0, 10.02),
        _bar(1600, 10.04, 10.12, 10.03, 10.08),
        _bar(1900, 10.18, 10.2, 10.16, 10.19),
    ]
    assert opposite_reversal("SHORT", weak, 1600) == ""


def test_reverse_only_when_signal_is_opposite():
    from trend_bot.engine import should_reverse

    assert should_reverse("LONG", "SHORT") is True
    assert should_reverse("SHORT", "LONG") is True
    assert should_reverse("LONG", "LONG") is False
    assert should_reverse("SHORT", "WAIT") is False
    assert should_reverse(None, "SHORT") is False


def test_trade_closes_when_the_signal_leaves_its_side():
    from pathlib import Path

    source = Path("trend_bot/engine.py").read_text()
    assert "should_leave" in source
    assert 'close_symbol(s["symbol"], "SIGNAL")' not in source
    assert "seen >= 2" not in source


def test_opposite_signal_closes_the_open_trade_and_follows():
    from pathlib import Path

    source = Path("trend_bot/engine.py").read_text()
    assert "reverse_trade" in source
    assert "should_reverse" in source
    assert "entry_ok" in source
    assert 'close_symbol(s["symbol"], "REVERSE")' in source


def test_fibonacci_retracement_sits_inside_the_last_swing():
    from trend_bot.strategy import fibonacci

    fib = fibonacci(
        [{"price": 110.0, "index": 20}],
        [{"price": 100.0, "index": 10}],
    )
    assert fib["direction"] == "up"
    prices = {level["ratio"]: level["price"] for level in fib["levels"]}
    assert prices[0.0] == 110.0
    assert prices[1.0] == 100.0
    assert prices[0.5] == 105.0
    assert prices[0.618] == 103.82


def test_open_trade_exits_only_when_trend_flips():
    from trend_bot.engine import should_exit_trend, trend_supports

    assert trend_supports("SHORT", "DOWN", "DOWN") is True
    assert trend_supports("LONG", "UP", "UP") is True
    assert should_exit_trend("SHORT", "DOWN", "DOWN") is False
    assert should_exit_trend("SHORT", "UP", "DOWN") is True
    assert should_exit_trend("LONG", "UP", "DOWN") is True
    assert should_exit_trend("SHORT", "DOWN", "DOWN", stale=True) is False
    assert should_exit_trend("SHORT", "—", "DOWN") is False


def test_new_trades_require_20m_quote_volume():
    from trend_bot.live import MIN_TRADE_QUOTE_VOLUME

    assert MIN_TRADE_QUOTE_VOLUME == 20_000_000


def test_floor_step_and_key_mask(tmp_path):
    assert _floor_step(1.239, "0.01") == "1.23"
    store = KeyStore(tmp_path / "keys.json")
    store.save("ABCD1234KEY", "SECRETVALUE")
    pub = store.public()
    assert pub["configured"] is True
    assert "SECRET" not in str(pub)
    assert pub["api_key_masked"].startswith("ABCD")
