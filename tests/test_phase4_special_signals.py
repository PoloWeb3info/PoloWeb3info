from ai_futures_pro.futures_intel.signals import (
    SIGNAL_TABLE,
    detect_special_signals,
    price_direction_from_closes,
)
from ai_futures_pro.futures_intel.engine import FuturesIntelligenceEngine
from ai_futures_pro.storage.cache import MemoryCache
from tests.test_phase4_futures_data import FakeClient


def test_signal_table_covers_user_combos():
    ids = {r["id"] for r in SIGNAL_TABLE}
    assert {
        "price_up_oi_up",
        "price_up_oi_down",
        "price_down_oi_up",
        "price_down_oi_down",
        "funding_very_positive",
        "funding_very_negative",
    } <= ids


def test_price_oi_combinations():
    cases = [
        ("up", "increasing", "price_up_oi_up"),
        ("up", "decreasing", "price_up_oi_down"),
        ("down", "increasing", "price_down_oi_up"),
        ("down", "decreasing", "price_down_oi_down"),
    ]
    for price_dir, oi_dir, expected in cases:
        out = detect_special_signals(
            price_dir=price_dir, oi_dir=oi_dir, funding_rate=0.0
        )
        assert out["places_trade"] is False
        assert out["rule"] == "special_signals_are_context_not_entry"
        assert out["primary"]["id"] == expected
        assert out["primary"]["places_trade"] is False


def test_funding_crowding_risks():
    long_crowd = detect_special_signals(
        price_dir="flat", oi_dir="flat", funding_rate=0.0015
    )
    assert "long_crowding" in long_crowd["crowding_risks"]
    assert long_crowd["primary"]["id"] == "funding_very_positive"

    short_crowd = detect_special_signals(
        price_dir="flat", oi_dir="flat", funding_rate=-0.0015
    )
    assert "short_crowding" in short_crowd["crowding_risks"]
    assert short_crowd["primary"]["id"] == "funding_very_negative"


def test_price_direction_helper():
    assert price_direction_from_closes([100, 100.2, 100.5, 101.0]) == "up"
    assert price_direction_from_closes([100, 99.8, 99.5, 99.0]) == "down"


def test_engine_attaches_special_signals(monkeypatch=None):
    class Client(FakeClient):
        def klines(self, symbol, interval="15m", limit=12):
            # rising closes
            rows = []
            px = 100.0
            t = 1_700_000_000_000
            for i in range(limit):
                c = px + i * 0.5
                rows.append([t + i * 900_000, str(c), str(c + 0.2), str(c - 0.2), str(c), "10"])
            return rows

    eng = FuturesIntelligenceEngine(Client(), MemoryCache(), ttl_sec=1)
    snap = eng.snapshot("BTCUSDT")
    assert "4.2" in snap["steps"]
    assert snap["special_signals"]["places_trade"] is False
    # OI increasing in FakeClient + price up → trend support
    assert snap["special_signals"]["primary"]["id"] == "price_up_oi_up"
    assert snap["signal_rule"] == "special_signals_are_context_not_entry"
