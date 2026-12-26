"""Step 4 acceptance: deterministic scoring + hard BUY/SELL gates."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from futures_ai_bot.analysis import SoftContext, compute_regression_trend, decide_trade, score_structure_side
from futures_ai_bot.analysis.scoring import score_regression_side
from futures_ai_bot.config.settings import FuturesSettings
from futures_ai_bot.structure import summarize_mtf_structure

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _bull_rows():
    return _load("structure_bullish_bos.json")["candles"]


def _bull_mtf():
    rows = _bull_rows()
    return summarize_mtf_structure(
        direction_candles=rows,
        confirmation_candles=rows,
        pivot_n=2,
        break_mode="close",
    )


def _bull_reg():
    """Bullish structure fixture + Reg-down close break so channel signal is BUY."""
    rows = [dict(c) for c in _bull_rows()]
    prev = dict(rows[-2])
    last = dict(rows[-1])
    px = float(prev.get("close") or last.get("close") or 0.0) or 1.0
    prev["close"] = px
    last["open"] = px
    last["high"] = px
    last["low"] = px * 0.55
    last["close"] = px * 0.60  # close-through below lower band
    rows[-2] = prev
    rows[-1] = last
    return compute_regression_trend(rows, lookback=40, min_pearson_abs=0.1, hit_lookback=5)


def _unit_settings(**kwargs) -> FuturesSettings:
    """Unit path: single-TF regression unless a test opts into MTF/Stoch."""
    base = dict(
        require_htf_align=False,
        require_structure_align=False,
        require_triple_align=False,
        require_stochastic_confirm=False,
        require_regression_mtf_agree=False,
    )
    base.update(kwargs)
    return replace(FuturesSettings(), **base)


def _conflict_mtf():
    bull = _load("structure_bullish_bos.json")["candles"]
    bear = _load("structure_bearish_choch.json")["candles"]
    return summarize_mtf_structure(
        direction_candles=bull,
        confirmation_candles=bear,
        pivot_n=2,
        break_mode="close",
    )


def test_aligned_bullish_clears_score_floor() -> None:
    reg = _bull_reg()
    scored = score_regression_side(
        side="BUY", regression=reg, soft=SoftContext(rsi=55, ema_trend="bullish")
    )
    assert scored.total >= 80.0, scored.as_dict()

    decision = decide_trade(
        None,
        settings=_unit_settings(),
        soft=SoftContext(rsi=55, ema_trend="bullish"),
        regression=reg,
    )
    assert decision.ok is True
    assert decision.side == "BUY"
    assert decision.score >= 80.0
    assert decision.tier in {"eligible", "strong"}
    assert decision.reason == "regression_signal_ok"


def test_structure_score_helper_still_works() -> None:
    mtf = _bull_mtf()
    assert mtf.agreed is True
    scored = score_structure_side(side="BUY", mtf=mtf)
    assert scored.total >= 80.0, scored.as_dict()


def test_tf_conflict_hard_reject_when_structure_required() -> None:
    mtf = _conflict_mtf()
    decision = decide_trade(
        mtf,
        settings=_unit_settings(require_structure_align=True),
        regression=_bull_reg(),
    )
    assert decision.ok is False
    assert decision.reason == "tf_not_aligned"
    assert "tf_not_aligned" in decision.rejects


def test_score_below_floor_reject() -> None:
    reg = _bull_reg()
    settings = _unit_settings(min_signal_score=100.01, preferred_strong_score=100.01)
    settings.validate()
    decision = decide_trade(None, settings=settings, soft=SoftContext(), regression=reg)
    assert decision.ok is False
    assert decision.reason == "score_below_floor"
    assert any(r.startswith("score_below_floor") for r in decision.rejects)


def test_side_disabled_reject() -> None:
    settings = _unit_settings(allow_long=False, allow_short=True)
    decision = decide_trade(None, settings=settings, regression=_bull_reg())
    assert decision.ok is False
    assert decision.reason == "side_disabled"


def test_signal_stale_reject() -> None:
    decision = decide_trade(
        None, settings=_unit_settings(), signal_age_sec=61, regression=_bull_reg()
    )
    assert decision.ok is False
    assert decision.reason == "signal_stale"


def test_require_volume_spike_hard_gate() -> None:
    settings = _unit_settings(require_volume_spike=True, min_volume_ratio=1.5)
    decision = decide_trade(
        None, settings=settings, soft=SoftContext(volume_ratio=1.1), regression=_bull_reg()
    )
    assert decision.ok is False
    assert decision.reason == "volume_ratio_below"

    ok = decide_trade(
        None,
        settings=settings,
        soft=SoftContext(volume_ratio=1.6, rsi=50, ema_trend="bullish"),
        regression=_bull_reg(),
    )
    assert ok.ok is True


def test_no_llm_markers_in_decision_payload() -> None:
    decision = decide_trade(None, settings=_unit_settings(), regression=_bull_reg())
    blob = json.dumps(decision.as_dict()).lower()
    assert "llm" not in blob
    assert "openai" not in blob
    assert "prompt" not in blob
