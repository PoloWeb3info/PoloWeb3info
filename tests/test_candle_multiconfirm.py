from ai_futures_pro.analysis.candle_engine import analyze_symbol
from ai_futures_pro.engine.position_plan import build_scaled_plan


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
        rows.append([t + i * 60_000, str(o), str(h), str(l), str(c), str(v), 0, 0, 0, 0, 0, 0])
        px = c
    return rows


def test_analyze_returns_report():
    rep = analyze_symbol("BTCUSDT", _synth(), min_confirmations=3)
    assert rep.symbol == "BTCUSDT"
    assert rep.decision in {"LONG", "SHORT", "WAIT"}
    assert len(rep.confirmations) >= 3


def test_scaled_plan_one_stop():
    plan = build_scaled_plan("LONG", 100.0, 1.0)
    assert len(plan.entries) == 3
    assert len(plan.take_profits) == 4
    assert plan.stop_loss < 100.0
