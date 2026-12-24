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


def test_chart_overlays_include_ema_and_supertrend():
    from trend_bot.strategy import chart_overlays

    bars = _vwap_cross_bars("up")
    ov = chart_overlays(bars)
    assert ov["vwap"]
    assert ov["ema21"]
    assert ov["ema50"]
    assert ov["ema200"]
    assert ov["supertrend"]
    assert "stoch_k" not in ov
    assert ov["ema21"][-1]["time"] == bars[-1]["time"]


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


def test_vwap_cross_sets_one_r_target():
    long_sig = _analyze("up")
    assert long_sig.side == "LONG"
    assert "VWAP" in long_sig.reason
    assert long_sig.rr == 1.0
    assert abs((long_sig.take - long_sig.entry) - (long_sig.entry - long_sig.stop)) < 1e-9

    short_sig = _analyze("down")
    assert short_sig.side == "SHORT"
    assert short_sig.rr == 1.0
    assert abs((short_sig.entry - short_sig.take) - (short_sig.stop - short_sig.entry)) < 1e-9


def test_tiny_vwap_cross_is_ignored():
    bars = _vwap_cross_bars("up")
    # A close only a hair above VWAP is not enough for the 0.10% rule.
    bars[-2]["close"] = bars[-2]["open"] + 0.02
    bars[-2]["high"] = bars[-2]["close"] + 0.01
    bars[-2]["low"] = bars[-2]["open"] - 0.01
    bars[-1]["open"] = bars[-2]["close"]
    bars[-1]["close"] = bars[-2]["close"]
    bars[-1]["high"] = bars[-1]["close"] + 0.01
    bars[-1]["low"] = bars[-1]["close"] - 0.01
    sig = _analyze("up", bars)
    assert sig.side == "WAIT"


def test_live_price_can_confirm_vwap_before_the_candle_closes():
    from trend_bot.strategy import session_vwap

    bars = _vwap_cross_bars("up")
    vwap = session_vwap(bars)[-1]
    waiting = _analyze("up", bars, vwap)
    assert waiting.side == "WAIT"
    assert "VWAP" in waiting.reason
    touched = _analyze("up", bars, vwap * 1.004)
    assert touched.side == "LONG", touched.reason
    assert "VWAP confirm" in touched.reason


def test_closed_cross_does_not_enter_after_price_reverses():
    from trend_bot.strategy import session_vwap

    bars = _vwap_cross_bars("up")
    # Last closed candle crossed up. Price then slips back next to VWAP.
    # The old long must not stay active, and a sub-0.10% dip is not a short.
    vwap = session_vwap(bars)[-1]
    bars[-1]["close"] = vwap * 0.9995
    bars[-1]["low"] = bars[-1]["close"] - 0.01
    bars[-1]["high"] = bars[-2]["close"]
    sig = _analyze("up", bars)
    assert sig.side == "WAIT"


def test_closed_cross_still_enters_while_price_holds():
    bars = _vwap_cross_bars("up")
    bars[-1]["close"] = bars[-2]["close"] + 0.2
    bars[-1]["high"] = bars[-1]["close"] + 0.05
    sig = _analyze("up", bars)
    assert sig.side == "LONG"
    assert "EMA signal" in sig.reason
    assert "VWAP confirm" in sig.reason


def test_vwap_cross_waits_when_ema_analysis_disagrees():
    bars = _vwap_cross_bars("up")
    sig = analyze("BTCUSDT", bars, None, _hour_bars("down"))
    assert sig.side == "WAIT"
    assert "EMA" in sig.reason


def test_15m_close_skips_if_price_already_reversed():
    from trend_bot.strategy import session_vwap

    bars = _vwap_cross_bars("up")
    vwap = session_vwap(bars)[-1]
    sig = analyze("BTCUSDT", bars, vwap * 0.9995, _hour_bars("up"))
    assert sig.side == "WAIT"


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


def test_wide_vwap_stop_is_skipped():
    bars = _vwap_cross_bars("up")
    for bar in bars:
        bar["high"] = bar["close"] + 8
        bar["low"] = bar["close"] - 8
    sig = _analyze("up", bars)
    assert sig.side == "WAIT"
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


def test_reverse_only_when_signal_is_opposite():
    from trend_bot.engine import should_reverse

    assert should_reverse("LONG", "SHORT") is True
    assert should_reverse("SHORT", "LONG") is True
    assert should_reverse("LONG", "LONG") is False
    assert should_reverse("SHORT", "WAIT") is False
    assert should_reverse(None, "SHORT") is False


def test_new_analysis_does_not_auto_close_open_trades():
    from pathlib import Path

    source = Path("trend_bot/engine.py").read_text()
    assert "reverse_trade" not in source
    assert "close_symbol" not in source
    assert "should_exit_trend" in source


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
