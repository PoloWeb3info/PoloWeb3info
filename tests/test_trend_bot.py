"""Kept order, list, and account checks after the signal rules were removed."""

from trend_bot.keys import KeyStore
from trend_bot.live import LiveBook, _floor_step
from trend_bot.orders import MIN_QUOTE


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
        {"symbol": "EEEUSDT", "lastPrice": "1", "priceChangePercent": "40", "quoteVolume": "5000000"},
        {"symbol": "NVDAUSDT", "lastPrice": "1", "priceChangePercent": "50", "quoteVolume": "90000000"},
    ]
    rows = api.top_movers(1)
    assert [r["symbol"] for r in rows] == ["AAAUSDT", "BBBUSDT", "DDDUSDT", "CCCUSDT"]
    assert [r["bucket"] for r in rows] == ["GAINER", "GAINER", "LOSER", "LOSER"]
    assert MIN_QUOTE == 10_000_000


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
    book = LiveBook(tmp_path / "live.json")
    assert book.max_open == 8
    assert book.margin_usdt == 3
    assert book.leverage == 10


def test_sync_marks_updates_exchange_pnl_without_closing(tmp_path):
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

    book.client.positions = lambda: []
    assert book.sync_marks() is False
    assert len(book.snapshot()["open"]) == 1


def test_floor_step_and_key_mask(tmp_path):
    assert _floor_step(1.239, "0.01") == "1.23"
    store = KeyStore(tmp_path / "keys.json")
    store.save("ABCD1234KEY", "SECRETVALUE")
    pub = store.public()
    assert pub["configured"] is True
    assert "SECRET" not in str(pub)
    assert pub["api_key_masked"].startswith("ABCD")


def test_take_profit_uses_contract_price_and_stop_stays_on_mark():
    from trend_bot.live import BinanceSigned

    client = BinanceSigned.__new__(BinanceSigned)
    sent = []

    def capture(method, path, params, protect=False):
        sent.append(params)
        return {}

    client._request = capture
    client.close_protect("WLFIUSDT", "SELL", "0.006649", "TAKE_PROFIT_MARKET")
    client.close_protect("WLFIUSDT", "SELL", "0.006608", "STOP_MARKET")
    assert sent[0]["workingType"] == "CONTRACT_PRICE"
    assert sent[1]["workingType"] == "MARK_PRICE"


def test_duplicate_close_rows_are_not_counted_twice(tmp_path):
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


def test_pending_setups_are_cleared_and_history_stays(tmp_path):
    path = tmp_path / "live.json"
    path.write_text('{"open": [], "closed": [{"id": "KEEP-1", "symbol": "BTCUSDT", "pnl": 1}], "pending_setups": {"BTCUSDT": {"side": "LONG"}}}')
    book = LiveBook(path)
    assert book.state.get("pending_setups") == {}
    assert book.state["closed"][0]["id"] == "KEEP-1"


def test_dashboard_has_no_analysis_boxes():
    from pathlib import Path

    page = Path("trend_bot/static/index.html").read_text()
    script = Path("trend_bot/static/app.js").read_text()
    assert "app.js?v=129" in page
    assert "signal-price" in Path("trend_bot/static/app.css").read_text()
    assert "fitContent" in script
    assert "signalLevels" in page
    assert "signalNote" in page
    assert "signalList" in page
    assert "setMarkers" in script
    assert "addHistogramSeries" in script
    assert "waiting for data" in script
    assert 't.r_multiple == null' in Path("trend_bot/static/app.js").read_text()
    for banned in ("chartVerdict", "chartPlan", "patternLine", "pendingPanel", "WAIT", "inside-bar", "4H signal", "2H trading"):
        assert banned not in page
        assert banned not in script
    assert "volume multiple" in page
    assert "createPriceLine" not in script
    assert "drawSignalLevels" in script
    assert "circle" not in script
    assert "drawPositionLines" not in script
    assert 'id="chart"' in page
    assert "restoreChartView" in script
