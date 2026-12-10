from ai_futures_pro.candles.engine import CandleEngine
from ai_futures_pro.core.scheduler import SchedulePolicy
from ai_futures_pro.decision.engine import AIDecisionEngine
from ai_futures_pro.liquidity.engine import LiquidityEngine
from ai_futures_pro.order_flow.engine import OrderFlowEngine
from ai_futures_pro.risk.engine import RiskEngine
from ai_futures_pro.storage.cache import build_cache
from ai_futures_pro.storage.db import build_store


def _synth(n=80, drift=0.002):
    rows = []
    px = 100.0
    t = 1_700_000_000_000
    for i in range(n):
        o = px
        c = px * (1 + drift)
        h = max(o, c) * 1.002
        l = min(o, c) * 0.998
        v = 1000 + i
        rows.append([t + i * 900_000, str(o), str(h), str(l), str(c), str(v)])
        px = c
    return rows


def test_schedule_policy_not_zero():
    p = SchedulePolicy(scan_interval_sec=90)
    assert p.scan_interval_sec >= 30
    assert p.tf_seconds() == 900
    assert p.due(None, 90) is True
    assert p.due(10_000_000_000, 90, now=10_000_000_010) is False


def test_decision_layers_present(tmp_path):
    candle = CandleEngine()
    series = candle.parse("BTCUSDT", "15m", _synth())
    out = AIDecisionEngine(min_confirmations=3).evaluate(series)
    assert out["decision"] in {"LONG", "SHORT", "WAIT"}
    assert "technical" in out["layers"]
    assert "liquidity" in out["layers"]
    assert "order_flow" in out["layers"]


def test_liquidity_and_order_flow():
    series = CandleEngine().parse("ETHUSDT", "15m", _synth())
    liq = LiquidityEngine().detect(series)
    oflow = OrderFlowEngine().compute(series)
    assert "sweeps" in liq
    assert "cvd" in oflow


def test_risk_and_storage(tmp_path):
    risk = RiskEngine(capital=300, max_risk_per_trade_pct=1.0)
    sized = risk.size_notional(100.0, 98.0)
    assert sized["ok"] is True
    assert sized["notional"] > 0
    cache = build_cache("")
    cache.set("k", {"a": 1}, ttl_sec=30)
    assert cache.get("k")["a"] == 1
    store = build_store(tmp_path, "")
    store.write_audit("test", {"x": 1}, symbol="BTCUSDT")
    store.write_decision("BTCUSDT", "WAIT", 50.0, {"decision": "WAIT"})
    assert store.stats()["audit"] >= 1
    assert store.stats()["backend"] == "sqlite"
    store.close()
