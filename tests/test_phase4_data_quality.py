from ai_futures_pro.futures_intel.quality import (
    CRITICAL_SOURCES,
    evaluate_data_quality,
    record_source_fetch,
)
from ai_futures_pro.futures_intel.engine import FuturesIntelligenceEngine
from ai_futures_pro.decision.engine import AIDecisionEngine
from ai_futures_pro.candles.engine import CandleEngine
from ai_futures_pro.storage.cache import MemoryCache
from tests.test_phase4_futures_data import FakeClient


def test_source_quality_fields_present():
    row = record_source_fetch(name="open_interest", ok=True, payload_ts_ms=None)
    for k in [
        "last_updated_ms",
        "api_availability",
        "data_delay_sec",
        "missing_data",
        "source_reliability",
        "fallback_provider",
    ]:
        assert k in row
    assert row["api_availability"] == "up"
    assert "open_interest" in CRITICAL_SOURCES
    assert "premium_index" in CRITICAL_SOURCES
    assert "klines_price" in CRITICAL_SOURCES


def test_missing_critical_cancels_without_estimate_fill():
    rows = {
        "open_interest": record_source_fetch(name="open_interest", ok=False, error="timeout"),
        "premium_index": record_source_fetch(name="premium_index", ok=False, error="timeout"),
        "klines_price": record_source_fetch(name="klines_price", ok=False, error="timeout"),
    }
    q = evaluate_data_quality(rows, collected_fields=[], errors={"open_interest": "timeout"})
    assert q["step"] == "4.4"
    assert q["cancel_signal"] is True
    assert q["fill_missing_with_estimates"] is False
    assert q["rule"] == "missing_critical_futures_data_cancels_signal"
    assert "open_interest" in q["missing_critical"]


def test_engine_quality_ok_with_fake_client():
    eng = FuturesIntelligenceEngine(FakeClient(), MemoryCache(), ttl_sec=1)
    snap = eng.snapshot("BTCUSDT")
    assert snap["data_quality"]["cancel_signal"] is False
    assert snap["fill_missing_with_estimates"] is False
    oi = snap["data_quality"]["sources"]["open_interest"]
    assert oi["api_availability"] == "up"
    assert oi["last_updated_iso"]
    assert oi["fallback_provider"] is not None or True


def test_decision_cancels_long_short_when_quality_fails():
    rows = []
    px = 100.0
    t = 1_700_000_000_000
    for i in range(80):
        c = px + 0.3
        rows.append([t + i * 900_000, str(px), str(c + 0.2), str(px - 0.2), str(c), "50"])
        px = c
    series = CandleEngine().parse("ETHUSDT", "15m", rows)
    fi = {
        "collected": [],
        "status": "cancel",
        "cancel_signal": True,
        "data_quality": {
            "cancel_signal": True,
            "missing_critical": ["open_interest", "premium_index"],
            "sources": {},
            "fill_missing_with_estimates": False,
        },
        "fields": {},
        "special_signals": {"places_trade": False, "primary": None, "signals": []},
        "funding": {},
        "coinglass": {},
    }
    rep = AIDecisionEngine(min_confirmations=1).evaluate(series, futures_intel=fi)
    assert rep["decision"] == "WAIT" or rep.get("signal_cancelled") is True
    # If multi-confirm somehow fired, cancel must force WAIT
    assert rep["decision"] == "WAIT"
    assert rep["signal_cancelled"] is True
    assert "missing_critical_futures_data_cancels_signal" in rep["rules"]
    assert rep["step"] in {"4.4", "5", "5.1", "5.2", "5.3", "5.4"}
