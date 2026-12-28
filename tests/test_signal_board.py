"""Tabs read the last 24h of signals from memory. The edges are 15 minutes and 24 hours."""

from pathlib import Path
from types import SimpleNamespace

from trend_bot.signal_board import DAY_SEC, LAST_SEC, SignalBoard, merge, tab_of

NOW = 1_798_400_000.0


def event(start, side="LONG", **extra):
    return {"side": side, "start_time": int(start), "price": 10.0, "volume_multiple": 3.1, "day_change": 0.04, **extra}


def fake_engine(walk=None, live=None, tickers=None):
    return SimpleNamespace(
        spike=SimpleNamespace(
            history=SimpleNamespace(walk={k: {"events": v} for k, v in (walk or {}).items()}),
            live_events=live or {},
        ),
        api=SimpleNamespace(_ticker_cache=(NOW, tickers or [])),
        _price_tick=lambda symbol: "0.01",
    )


def test_tab_edges_are_15_minutes_and_24_hours():
    assert tab_of(event(NOW - LAST_SEC + 1), NOW) == "last"
    assert tab_of(event(NOW - LAST_SEC), NOW) == "old"
    assert tab_of(event(NOW - DAY_SEC + 1), NOW) == "old"
    assert tab_of(event(NOW - DAY_SEC), NOW) == ""


def test_the_trigger_time_decides_the_edge():
    row = event(NOW - LAST_SEC - 30, trigger_time=NOW - LAST_SEC + 5)
    assert tab_of(row, NOW) == "last"
    assert tab_of(row, NOW + 5) == "old"


def test_signals_are_newest_first_and_each_flip_is_listed(tmp_path):
    engine = fake_engine(walk={
        "AUSDT": [event(NOW - 7200, "LONG"), event(NOW - 600, "SHORT")],
        "BUSDT": [event(NOW - 3600, "LONG")],
        "OLDUSDT": [event(NOW - DAY_SEC - 1, "LONG")],
    })
    board = SignalBoard(engine, tmp_path / "board.json")
    board.collect(NOW)
    rows = board.rows(NOW)
    assert [(row["symbol"], row["side"], tab_of(row, NOW)) for row in rows] == [
        ("AUSDT", "SHORT", "last"), ("BUSDT", "LONG", "old"), ("AUSDT", "LONG", "old"),
    ]
    assert rows[0]["flip"] is True and rows[2]["flip"] is False
    assert rows[0]["tick"] == "0.01"


def test_running_and_closed_report_of_one_signal_is_one_row():
    live = [event(NOW - 600, price=10.5, trigger_time=NOW - 570)]
    walk = [event(NOW - 600, price=10.9), event(NOW - 540, price=11.0)]
    rows = merge(walk, live)
    assert len(rows) == 1
    assert rows[0]["price"] == 10.5 and rows[0]["trigger_time"] == NOW - 570
    assert len(merge([event(NOW - DAY_SEC - 600)], [event(NOW - 600)])) == 2


def test_restart_keeps_the_live_price_and_time(tmp_path):
    path = tmp_path / "board.json"
    live = {"AUSDT": [event(NOW - 600, price=10.5, trigger_time=NOW - 570)]}
    SignalBoard(fake_engine(live=live), path).collect(NOW)
    after = SignalBoard(fake_engine(walk={"AUSDT": [event(NOW - 600, price=10.9)]}), path)
    after.collect(NOW + 60)
    row = after.for_symbol("AUSDT", NOW + 60)[0]
    assert row["price"] == 10.5 and row["trigger_time"] == NOW - 570
    path.write_text("not json")
    assert SignalBoard(fake_engine(), path).rows(NOW) == []


def test_coin_that_left_the_list_stays_until_24h(tmp_path):
    tickers = [{"symbol": "GONEUSDT", "lastPrice": "11", "priceChangePercent": "1.5", "quoteVolume": "900"}]
    engine = fake_engine(walk={"GONEUSDT": [event(NOW - 3600)]}, tickers=tickers)
    board = SignalBoard(engine, tmp_path / "board.json")
    board.collect(NOW)
    state = {"coins": [{"symbol": "BTCUSDT"}], "open": [{"symbol": "HELDUSDT"}]}
    shown = board.add_to_state(state, NOW)
    assert [row["symbol"] for row in shown["coins"]] == ["BTCUSDT", "HELDUSDT", "GONEUSDT"]
    assert shown["coins"][2]["price"] == 11.0
    assert len(state["coins"]) == 1
    later = board.add_to_state(state, NOW - 3600 + DAY_SEC)
    assert [row["symbol"] for row in later["coins"]] == ["BTCUSDT", "HELDUSDT"]
    assert later["signals"] == []


def test_chart_gets_one_arrow_per_listed_signal(tmp_path):
    start = int(NOW) // 60 * 60 - 600
    engine = fake_engine(walk={"AUSDT": [event(start), event(start + 60)]})
    board = SignalBoard(engine, tmp_path / "board.json")
    board.collect(NOW)
    bars = [{"time": start + 60 * i, "close": 10} for i in range(10)]
    payload = {"symbol": "AUSDT", "interval": "1m", "bars": bars, "price": 11, "signals": [event(start), event(start + 60)], "signal": ""}
    out = board.add_to_chart(payload, NOW)
    assert [(mark["time"], mark["shape"], mark["price"]) for mark in out["marks"]] == [(start, "arrowUp", 10.0)]
    assert out["signal"] == "LONG" and "+10.00%" in out["analysis"]


def test_an_engine_without_the_fields_gives_empty_tabs(tmp_path):
    board = SignalBoard(SimpleNamespace(), tmp_path / "board.json")
    board.collect(NOW)
    assert board.add_to_state({"coins": []}, NOW)["signals"] == []


def test_page_has_the_four_tabs():
    page = Path("trend_bot/static/index.html").read_text()
    script = Path("trend_bot/static/app.js").read_text()
    for value, label in (("all", "All"), ("open", "Open"), ("last", "Last Signal"), ("old", "Old Signal")):
        assert f'data-filter="{value}">{label} <span id="count-{value}">' in page
    assert page.count("data-filter=") == 4
    assert 'data-tab="history"' in page
    assert "const LAST_SEC = 15 * 60;" in script and "const DAY_SEC = 24 * 3600;" in script
    assert 'localStorage.setItem("tb_list_tab"' in script
    for text in ("কোনো খোলা ট্রেড নেই", "গত ১৫ মিনিটে", "২৪ ঘণ্টা আগের"):
        assert text in script
