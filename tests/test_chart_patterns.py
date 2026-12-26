"""Chart patterns are analysis only and must match the round 2 replay."""

import csv
import io
import subprocess
import zipfile
from pathlib import Path

from trend_bot.chart_patterns import LOOKBACK, read_chart_pattern, research_signal
from trend_bot.four_hour import FOUR_HOURS, breakout

ROOT = Path("/cursor/stores/bc-08209f4a-e4a7-4383-87d0-87c1eba50e85/internal/selective-futures/four-hour")
REPLAY = ROOT / "patterns" / "round2" / "replay.py"


def bar(time, open_, high, low, close):
    return {"time": time, "open": open_, "high": high, "low": low, "close": close}


def series(rows, start=1_700_000_000 - (1_700_000_000 % FOUR_HOURS)):
    return [bar(start + i * FOUR_HOURS, *row) for i, row in enumerate(rows)]


def flat(n, price=100.0):
    return [(price, price + 0.4, price - 0.4, price) for _ in range(n)]


def double_bottom_rows(broken=False):
    # Flat lows are equal, so they are not swings. Only the two bottoms and the neck high qualify.
    rows = [(100, 100.4, 99.6, 100) for _ in range(21)]
    rows[8] = (99.2, 99.5, 97.0, 98.4)
    rows[12] = (99.8, 101.5, 99.7, 100.4)
    rows[16] = (99.1, 99.4, 97.02, 98.5)
    if broken:
        rows[20] = (100.2, 101.9, 100.1, 101.7)
    else:
        rows[20] = (100.0, 100.6, 99.7, 100.2)
    return rows


def test_no_pattern_on_flat_candles():
    bars = series(flat(20))
    now = bars[-1]["time"] + FOUR_HOURS
    read = read_chart_pattern(bars, now)
    assert read["state"] == "none"
    assert read["analysis_only"] is True
    assert "stop" not in read and "take" not in read and "plan" not in read


def test_forming_double_bottom_is_not_a_signal():
    bars = series(double_bottom_rows(False))
    now = bars[-1]["time"] + FOUR_HOURS + 60
    read = read_chart_pattern(bars, now)
    assert read["name"] == "Double bottom"
    assert read["state"] == "forming"
    assert research_signal(bars[-LOOKBACK:]) is None
    assert "Analysis only, no orders." in read["line"]


def test_neckline_break_waits_then_expires():
    bars = series(double_bottom_rows(True))
    confirmed = bars[-1]["time"] + FOUR_HOURS
    waiting = read_chart_pattern(bars, confirmed + 120)
    expired = read_chart_pattern(bars, confirmed + 1800)
    assert waiting["state"] == "waiting for retest"
    assert expired["state"] == "expired"
    signal = research_signal(bars[-LOOKBACK:])
    assert signal and signal["kind"] == "double" and signal["side"] == "LONG"


def test_earlier_break_is_expired_even_if_price_returns():
    rows = double_bottom_rows(True)
    rows.append((100.4, 100.8, 100.1, 100.5))
    bars = series(rows)
    now = bars[-1]["time"] + FOUR_HOURS + 60
    read = read_chart_pattern(bars, now)
    assert read["state"] == "expired"
    assert read["name"] == "Double bottom"


def test_forming_candle_is_ignored():
    bars = series(double_bottom_rows(False))
    forming = bar(bars[-1]["time"] + FOUR_HOURS, 100, 103, 99.9, 102.5)
    now = forming["time"] + 60
    read = read_chart_pattern(bars + [forming], now)
    assert read["state"] == "forming"


def test_pattern_module_cannot_touch_orders():
    source = Path("trend_bot/chart_patterns.py").read_text()
    for banned in ("live", "book", "save_setup", "limit_ioc", "pending_setups", "issued"):
        assert banned not in source
    engine = Path("trend_bot/engine.py").read_text()
    chart = engine.split("def _chart_live")[1].split("def state")[0]
    assert "read_chart_pattern" in chart
    assert "save_setup" not in chart
    assert "_issue_four_hour" not in chart


def test_inside_bar_plan_is_unchanged_by_pattern_read():
    # Mother, inside, then a close through the mother high. Pattern read must not alter the plan.
    start = 1_700_006_400
    rows = flat(16, 100)
    rows[-3] = (100, 102, 99, 101)
    rows[-2] = (100.8, 101.4, 99.6, 100.9)
    rows[-1] = (100.9, 102.4, 100.7, 102.2)
    bars = series(rows, start)
    now = bars[-1]["time"] + FOUR_HOURS
    before = breakout("TESTUSDT", bars, now)
    read_chart_pattern(bars, now)
    after = breakout("TESTUSDT", bars, now)
    assert before == after


def _minutes(path: Path):
    with zipfile.ZipFile(path) as outer:
        for name in sorted(n for n in outer.namelist() if n.startswith("klines/") and n.endswith(".zip")):
            with zipfile.ZipFile(io.BytesIO(outer.read(name))) as inner:
                text = inner.read(inner.namelist()[0]).decode()
            reader = csv.reader(io.StringIO(text))
            next(reader)
            for row in reader:
                yield {
                    "time": int(row[0]) // 1000,
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                }


def _closed_four(path: Path):
    closed = []
    current = None
    for minute in _minutes(path):
        if minute["time"] % FOUR_HOURS == 0:
            current = {"time": minute["time"], "open": minute["open"], "high": minute["high"], "low": minute["low"]}
        if current:
            current["high"] = max(current["high"], minute["high"])
            current["low"] = min(current["low"], minute["low"])
            if (minute["time"] + 60) % FOUR_HOURS == 0:
                current["close"] = minute["close"]
                closed.append(current)
                current = None
    return closed


def _research_chart_plan():
    """Run the tested chart_plan source. The replay module itself needs a repo that is not on this VM."""
    from dataclasses import dataclass

    round1 = (ROOT / "patterns" / "replay.py").read_text()
    round2 = REPLAY.read_text()
    swing_src = round1.split("def swings", 1)[1].split("\ndef ", 1)[0]
    plan_src = "def chart_plan" + round2.split("def chart_plan", 1)[1].split("\ndef ", 1)[0]

    @dataclass
    class Plan:
        symbol: str
        side: str
        confirmed: int
        candle: int
        level: float
        low: float
        high: float
        stop: float
        take: float
        rationale: str
        mode: str
        swing: int
        target_r: int

    ns = {"H": FOUR_HOURS, "WING": 2, "Plan": Plan}
    exec("def swings" + swing_src, ns)
    exec(plan_src, ns)
    return ns["chart_plan"]


class _Chart:
    def __init__(self, closed, now):
        self.closed = closed
        self.now = now


def test_detector_matches_research_on_offline_candles():
    chart_plan = _research_chart_plan()
    checked = 0
    matched = 0
    for symbol in ("ETHUSDT", "BTCUSDT", "SOLUSDT"):
        path = ROOT / f"{symbol}.zip"
        if not path.exists():
            path = ROOT / "patterns" / "round2" / "holdout" / f"{symbol}.zip"
        if not path.exists():
            continue
        closed = _closed_four(path)
        # Sample every 4H close after the lookback is full. Offline copy only.
        for end in range(LOOKBACK, len(closed)):
            window = closed[end - LOOKBACK : end]
            now = window[-1]["time"] + FOUR_HOURS
            mine = research_signal(window)
            theirs = chart_plan(symbol, _Chart(window, now), 4)
            checked += 1
            if theirs is None:
                assert mine is None
            else:
                assert mine is not None
                assert mine["kind"] == theirs.rationale
                assert mine["side"] == theirs.side
                assert abs(mine["neckline"] - theirs.level) < 1e-9
            matched += 1
    assert checked > 200
    assert matched == checked


def test_trading_files_are_unchanged_from_live():
    diff = subprocess.check_output(
        ["git", "diff", "--name-only", "abb6987", "--", "trend_bot/four_hour.py", "trend_bot/live.py", "trend_bot/binance.py"],
        text=True,
    )
    assert diff.strip() == ""
