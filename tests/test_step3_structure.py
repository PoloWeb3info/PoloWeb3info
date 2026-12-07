"""Step 3 acceptance: pivots, HH/HL/LH/LL, BOS/CHoCH, MTF summary."""

from __future__ import annotations

import json
from pathlib import Path

from futures_ai_bot.structure import (
    analyze_structure,
    find_confirmed_pivots,
    label_swings,
    summarize_mtf_structure,
)
from futures_ai_bot.structure.types import Candle

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _candles(rows: list[dict]) -> list[Candle]:
    return [Candle.from_dict(r) for r in rows]


def test_pivots_require_right_bars_no_lookahead() -> None:
    rows = [
        {"open_time": i, "open": 1, "high": h, "low": lo, "close": 1, "volume": 1}
        for i, (h, lo) in enumerate(
            [(1, 0.5), (1.1, 0.6), (3.0, 0.7), (1.2, 0.6), (1.0, 0.5)], start=1
        )
    ]
    pivots = find_confirmed_pivots(_candles(rows), n=2)
    assert len(pivots) == 1
    assert pivots[0].kind == "high"
    assert pivots[0].index == 2
    assert find_confirmed_pivots(_candles(rows[:4]), n=2) == []


def test_hh_hl_labels_on_bullish_fixture() -> None:
    data = _load("structure_bullish_bos.json")
    swings = label_swings(find_confirmed_pivots(_candles(data["candles"]), n=data["pivot_n"]))
    labels = [s.label for s in swings if s.label]
    assert "HH" in labels
    assert "HL" in labels


def test_bullish_bos_close_mode_ignores_wick_only() -> None:
    data = _load("structure_bullish_bos.json")
    snap = analyze_structure(data["candles"], pivot_n=data["pivot_n"], break_mode="close")
    bos = [e for e in snap.events if e.event_type == "BOS" and e.direction == "bullish"]
    assert bos, f"expected bullish BOS, events={snap.events}"

    wick_i = int(data["expect"]["wick_bar_index"])
    wick_bar = data["candles"][wick_i]
    assert float(wick_bar["high"]) >= 13.0
    assert float(wick_bar["close"]) < 12.0
    assert not any(e.index == wick_i and e.event_type == "BOS" for e in snap.events)

    wick_mode = analyze_structure(data["candles"], pivot_n=data["pivot_n"], break_mode="wick")
    assert any(e.index == wick_i and e.event_type == "BOS" for e in wick_mode.events)


def test_bearish_choch_after_hl_break() -> None:
    data = _load("structure_bearish_choch.json")
    snap = analyze_structure(data["candles"], pivot_n=data["pivot_n"], break_mode="close")
    choch = [e for e in snap.events if e.event_type == "CHoCH" and e.direction == "bearish"]
    assert choch, f"expected bearish CHoCH, character={snap.character}, events={snap.events}"
    assert any(abs(e.level - float(data["expect"]["choch_level"])) < 1e-9 for e in choch)
    assert snap.character in {"bearish", "chop"}


def test_mtf_aligned_and_conflict() -> None:
    bull = _load("structure_bullish_bos.json")["candles"]
    bear = _load("structure_bearish_choch.json")["candles"]

    aligned = summarize_mtf_structure(
        direction_candles=bull,
        confirmation_candles=bull,
        pivot_n=2,
        break_mode="close",
    )
    assert aligned.direction.character == aligned.confirmation.character
    if aligned.direction.character in {"bullish", "bearish"}:
        assert aligned.agreed is True
        assert aligned.reason == "mtf_structure_aligned"

    conflict = summarize_mtf_structure(
        direction_candles=bull,
        confirmation_candles=bear,
        pivot_n=2,
        break_mode="close",
    )
    if (
        conflict.direction.character in {"bullish", "bearish"}
        and conflict.confirmation.character in {"bullish", "bearish"}
        and conflict.direction.character != conflict.confirmation.character
    ):
        assert conflict.agreed is False
        assert conflict.reason == "tf_not_aligned"


def test_snapshot_dump_serializable() -> None:
    data = _load("structure_bullish_bos.json")
    snap = analyze_structure(data["candles"], pivot_n=2, break_mode="close")
    dumped = snap.as_dict()
    assert dumped["break_mode"] == "close"
    assert "wick_not_enough_for_break" in dumped["notes"]
    assert isinstance(dumped["swings"], list)
    assert isinstance(dumped["events"], list)
