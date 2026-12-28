from ai_futures_pro.futures_intel.collect import (
    FIELD_MEANINGS,
    summarize_basis,
    summarize_cvd_from_agg,
    summarize_funding,
    summarize_liquidations,
    summarize_long_short,
    summarize_oi,
    summarize_order_book,
    summarize_taker,
)
from ai_futures_pro.futures_intel.engine import FuturesIntelligenceEngine
from ai_futures_pro.storage.cache import MemoryCache


class FakeClient:
    def premium_index(self, symbol):
        return {
            "lastFundingRate": "0.0001",
            "nextFundingTime": 1,
            "markPrice": "100.5",
            "indexPrice": "100.0",
        }

    def open_interest(self, symbol):
        return {"openInterest": "1200", "symbol": symbol}

    def open_interest_hist(self, symbol, period="15m", limit=30):
        return [
            {"sumOpenInterest": "1000", "timestamp": 1},
            {"sumOpenInterest": "1200", "timestamp": 2},
        ]

    def funding_rate_hist(self, symbol, limit=20):
        return [{"fundingRate": "0.0001"}, {"fundingRate": "0.0002"}]

    def global_long_short_ratio(self, symbol, period="15m", limit=30):
        return [{"longShortRatio": "1.4", "longAccount": "0.58", "shortAccount": "0.42"}]

    def top_long_short_account_ratio(self, symbol, period="15m", limit=30):
        return [{"longShortRatio": "1.2", "longAccount": "0.55", "shortAccount": "0.45"}]

    def top_long_short_position_ratio(self, symbol, period="15m", limit=30):
        return [{"longShortRatio": "1.1", "longPosition": "0.52", "shortPosition": "0.48"}]

    def taker_long_short_ratio(self, symbol, period="15m", limit=30):
        return [{"buyVol": "10", "sellVol": "8", "buySellRatio": "1.25", "timestamp": 3}]

    def depth(self, symbol, limit=20):
        return {
            "bids": [["100.0", "2"], ["99.9", "3"]],
            "asks": [["100.1", "1"], ["100.2", "1"]],
        }

    def agg_trades(self, symbol, limit=500):
        # m=False → buyer aggressive
        return [
            {"q": "1.0", "m": False},
            {"q": "0.5", "m": True},
            {"q": "2.0", "m": False},
        ]

    def spot_price(self, symbol):
        return {"symbol": symbol, "price": "99.8"}

    def klines(self, symbol, interval="15m", limit=12):
        rows = []
        px = 100.0
        t = 1_700_000_000_000
        for i in range(limit):
            c = px + i * 0.4
            rows.append([t + i * 900_000, str(c), str(c + 0.2), str(c - 0.2), str(c), "10"])
        return rows


def test_field_meanings_cover_step_4_1():
    for k in [
        "open_interest",
        "oi_change",
        "funding_rate",
        "long_short_ratio",
        "liquidations",
        "taker_buy_sell",
        "cvd",
        "order_book",
        "basis",
    ]:
        assert k in FIELD_MEANINGS


def test_summarize_helpers():
    oi = summarize_oi({"openInterest": "1200"}, [{"sumOpenInterest": "1000"}, {"sumOpenInterest": "1200"}])
    assert oi["direction"] == "increasing"
    assert oi["new_positions"] is True
    assert oi["oi_change"] == 200

    fund = summarize_funding({"lastFundingRate": "0.001", "markPrice": "1", "indexPrice": "1"}, [])
    assert fund["imbalance"] == "longs_pay_shorts"

    ls = summarize_long_short(
        [{"longShortRatio": "1.4", "longAccount": "0.6", "shortAccount": "0.4"}],
        None,
        None,
    )
    assert ls["bias"] == "long_heavy"

    taker = summarize_taker([{"buyVol": "10", "sellVol": "5", "buySellRatio": "2"}])
    assert taker["aggressor"] == "buyers"

    cvd = summarize_cvd_from_agg([{"q": "2", "m": False}, {"q": "1", "m": True}])
    assert cvd["cvd"] == 1.0
    assert cvd["bias"] == "buy"

    book = summarize_order_book(
        {"bids": [["100", "5"]], "asks": [["101", "1"]]},
        levels=5,
    )
    assert book["side"] == "bid_heavy"

    basis = summarize_basis(101.0, 100.0, 100.0)
    assert basis["regime"] == "contango"

    liq = summarize_liquidations()
    assert liq["status"] == "waiting_force_order_prints"


def test_futures_intelligence_snapshot_collects_fields():
    eng = FuturesIntelligenceEngine(FakeClient(), MemoryCache(), ttl_sec=1)
    snap = eng.snapshot("BTCUSDT")
    assert snap["step"] == "4.4"
    assert "4.1" in snap["steps"] and "4.4" in snap["steps"]
    assert snap["engine"] == "futures_intelligence_v3"
    assert snap["special_signals"]["places_trade"] is False
    assert snap["fill_missing_with_estimates"] is False
    assert "data_quality" in snap
    assert snap["data_quality"]["cancel_signal"] is False
    for k in [
        "open_interest",
        "oi_change",
        "funding_rate",
        "long_short_ratio",
        "liquidations",
        "taker_buy_sell",
        "cvd",
        "order_book",
        "basis",
    ]:
        assert k in snap["fields"]
    assert snap["oi"]["direction"] == "increasing"
    assert snap["taker_buy_sell"]["aggressor"] == "buyers"
    assert snap["cvd"]["bias"] == "buy"
    assert snap["basis"]["spot_price"] == 99.8
    assert "open_interest" in snap["collected"]
    assert snap["rule"] == "interval_or_select_never_every_tick"
