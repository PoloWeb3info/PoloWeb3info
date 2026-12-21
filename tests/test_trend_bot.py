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
    sig = analyze("BTCUSDT", _trend_bars(20, 100, 0.2), _trend_bars(20, 100, 0.4, dt=3600))
    assert sig.side == "WAIT"


def test_rr_target_is_two():
    assert RR == 2.0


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

    api = BinancePublic.__new__(BinancePublic)
    api.crypto_perps = lambda: {"AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT", "EEEUSDT"}
    api._get = lambda path: [
        {"symbol": "AAAUSDT", "lastPrice": "1", "priceChangePercent": "12", "quoteVolume": "5000000"},
        {"symbol": "BBBUSDT", "lastPrice": "1", "priceChangePercent": "8", "quoteVolume": "5000000"},
        {"symbol": "CCCUSDT", "lastPrice": "1", "priceChangePercent": "-3", "quoteVolume": "5000000"},
        {"symbol": "DDDUSDT", "lastPrice": "1", "priceChangePercent": "-9", "quoteVolume": "5000000"},
        {"symbol": "EEEUSDT", "lastPrice": "1", "priceChangePercent": "40", "quoteVolume": "100"},
        {"symbol": "NVDAUSDT", "lastPrice": "1", "priceChangePercent": "50", "quoteVolume": "9000000"},
    ]
    rows = api.top_movers(1, hot=1)
    assert [r["symbol"] for r in rows] == ["AAAUSDT", "DDDUSDT", "BBBUSDT"]
    assert [r["bucket"] for r in rows] == ["GAINER", "LOSER", "HOT"]


def test_logo_asset_names_and_fallback(tmp_path):
    from trend_bot.logos import LogoStore, base_asset

    assert base_asset("HOMEUSDT") == "HOME"
    assert base_asset("1000PEPEUSDT") == "1000PEPE"
    store = LogoStore(tmp_path / "logos")
    store._download = lambda asset: (None, "", "")
    data, mime = store.get("NOLOGOCOINUSDT")
    assert mime == "image/svg+xml"
    assert b"NOLO" in data


def test_hot_dollar_exits_are_fixed_pnl():
    from trend_bot.live import dollar_exits

    stop, take = dollar_exits(438.88, 0.06, "SHORT")
    assert round(stop, 4) == round(438.88 + 0.05 / 0.06, 4)
    assert round(take, 4) == round(438.88 - 0.12 / 0.06, 4)
    stop, take = dollar_exits(100.0, 0.3, "LONG")
    assert round((100.0 - stop) * 0.3, 4) == 0.05
    assert round((take - 100.0) * 0.3, 4) == 0.12


def test_floor_step_and_key_mask(tmp_path):
    assert _floor_step(1.239, "0.01") == "1.23"
    store = KeyStore(tmp_path / "keys.json")
    store.save("ABCD1234KEY", "SECRETVALUE")
    pub = store.public()
    assert pub["configured"] is True
    assert "SECRET" not in str(pub)
    assert pub["api_key_masked"].startswith("ABCD")
