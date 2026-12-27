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


def _mirror(rows):
    # Mirror prices around 200 so a bottom pattern becomes the matching top pattern.
    return [(200 - o, 200 - l, 200 - h, 200 - c) for o, h, l, c in rows]


def double_top_rows():
    return _mirror(double_bottom_rows(False))


def hs_top_rows():
    rows = [(100, 100.3, 99.7, 100) for _ in range(23)]
    rows[6] = (100.4, 102.0, 100.2, 100.8)
    rows[9] = (100.0, 100.2, 98.6, 99.4)
    rows[12] = (100.6, 103.4, 100.4, 101.2)
    rows[15] = (100.0, 100.2, 99.4, 99.6)
    rows[18] = (100.3, 102.05, 100.1, 100.7)
    rows[22] = (100.0, 100.4, 99.8, 100.1)
    return rows


def test_later_close_beyond_the_extreme_fails_each_pattern():
    cases = [
        (double_top_rows(), "Double top", "higher peak"),
        (double_bottom_rows(False), "Double bottom", "lower trough"),
        (hs_top_rows(), "Head and shoulders", "head"),
        (_mirror(hs_top_rows()), "Inverse head and shoulders", "head"),
    ]
    for rows, name, word in cases:
        bars = series(rows)
        now = bars[-1]["time"] + FOUR_HOURS + 60
        before = read_chart_pattern(bars, now)
        assert before["name"] == name and before["state"] == "forming", (name, before)
        failed_rows = list(rows)
        if "top" in name or name == "Head and shoulders":
            peak = max(row[1] for row in rows)
            failed_rows.append((rows[-1][3], peak + 1.2, rows[-1][3] - 0.1, peak + 0.4))
        else:
            trough = min(row[2] for row in rows)
            failed_rows.append((rows[-1][3], rows[-1][3] + 0.1, trough - 1.2, trough - 0.4))
        # Price then returns toward the neckline. The failure must stay failed.
        failed_rows.append((failed_rows[-1][3], failed_rows[-1][3] + 0.2, failed_rows[-1][3] - 0.2, rows[-1][3]))
        failed = series(failed_rows)
        read = read_chart_pattern(failed, failed[-1]["time"] + FOUR_HOURS + 60)
        assert read["state"] == "failed", (name, read)
        assert read["name"] == name
        assert word in read["line"]
        assert read["points"] == [] and read["neckline"] == 0
        assert "Analysis only, no orders." in read["line"]


def test_meusdt_double_top_is_failed_after_the_later_close():
    # Closed 4H candles already served for the live MEUSDT chart. No new server pull.
    rows = [
        (0.02857, 0.02883, 0.02836, 0.02865),
        (0.02864, 0.02878, 0.0278, 0.02838),
        (0.02837, 0.0285, 0.02792, 0.0282),
        (0.02821, 0.02833, 0.02749, 0.02775),
        (0.02774, 0.02786, 0.02732, 0.02742),
        (0.02743, 0.02766, 0.0272, 0.02735),
        (0.02735, 0.0276, 0.02698, 0.02706),
        (0.02704, 0.0275, 0.02688, 0.02726),
        (0.02726, 0.02737, 0.027, 0.02723),
        (0.02724, 0.02735, 0.0265, 0.0267),
        (0.0267, 0.0273, 0.02667, 0.02699),
        (0.027, 0.02716, 0.02656, 0.02699),
        (0.02695, 0.02706, 0.02636, 0.02693),
        (0.02694, 0.02865, 0.02688, 0.02796),
        (0.02797, 0.02802, 0.02742, 0.02754),
        (0.02756, 0.02791, 0.02752, 0.02779),
        (0.02778, 0.02825, 0.02772, 0.02785),
        (0.02787, 0.02834, 0.02756, 0.02785),
        (0.02787, 0.02813, 0.02768, 0.02783),
        (0.02783, 0.02816, 0.02771, 0.0281),
        (0.02809, 0.02891, 0.02799, 0.02872),
        (0.02871, 0.02951, 0.02855, 0.02857),
        (0.02856, 0.02893, 0.02856, 0.02877),
        (0.02875, 0.0294, 0.02874, 0.02922),
        (0.02922, 0.02934, 0.02847, 0.02851),
        (0.0285, 0.02903, 0.02841, 0.02891),
        (0.0289, 0.02897, 0.02863, 0.02869),
        (0.0287, 0.0292, 0.0286, 0.02905),
        (0.02904, 0.0296, 0.02884, 0.02926),
        (0.02927, 0.02944, 0.02871, 0.02881),
        (0.02881, 0.02894, 0.02872, 0.02886),
        (0.02883, 0.02916, 0.02868, 0.02913),
        (0.02912, 0.03379, 0.02905, 0.03147),
        (0.03147, 0.03718, 0.03121, 0.03474),
        (0.03474, 0.03576, 0.032, 0.03223),
    ]
    bars = series(rows, start=1797782400)
    read = read_chart_pattern(bars, bars[-1]["time"] + FOUR_HOURS + 60)
    assert read["state"] == "failed"
    assert read["name"] == "Double top"
    assert "higher peak" in read["line"]
    assert read["points"] == [] and read["neckline"] == 0
    # Round 2 itself still has no failure cancel. The display difference is intentional.
    assert research_signal(bars[-LOOKBACK:]) is None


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
    # Scan timing may change the public market client. The 4H rule file stays put.
    # The order file may only add the clock check and the minute commit before the IOC.
    diff = subprocess.check_output(
        ["git", "diff", "--name-only", "5eaf7ec", "--", "trend_bot/four_hour.py"],
        text=True,
    )
    assert diff.strip() == ""
    live_diff = subprocess.check_output(
        ["git", "diff", "5eaf7ec", "--", "trend_bot/live.py"],
        text=True,
    )
    added = [line[1:] for line in live_diff.splitlines() if line.startswith("+") and not line.startswith("+++")]
    removed = [line[1:] for line in live_diff.splitlines() if line.startswith("-") and not line.startswith("---")]
    assert removed == []
    assert added == [
        "            still_open = getattr(self, \"entry_still_open\", None)",
        "            if still_open and not still_open(signal):",
        "                self.last_error = f\"{symbol}: entry window closed, order not sent\"",
        "                return None",
        "            commit = getattr(self, \"entry_commit\", None)",
        "            if commit:",
        "                commit(signal)",
    ]
