"""Chart marks, entry zones, and verdict text must describe the same setup."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from test_two_hour import FOUR_HOURS, LONG, READY, SHORT, TOO_FAR, TWO_HOURS, series
from trend_bot.four_hour import chart_read
from trend_bot.two_hour import read_two_hour

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "trend_bot/static"
NONE = [(97, 99, 96, 98), (98, 100, 96.5, 99.5), (99.5, 101, 98, 100.6)]
CHROME = Path("/usr/local/bin/google-chrome")

CASES = {
    "ready": READY,
    "rejected": TOO_FAR,
    "active-LONG": LONG,
    "active-SHORT": SHORT,
    "none": NONE,
}


def read_for(interval: str, rows):
    step = TWO_HOURS if interval == "2h" else FOUR_HOURS
    bars = series(step, rows)
    # The page clock is real time, so keep the retest window open around now.
    now = int(__import__("time").time())
    forming = now - (now % step)
    shift = forming - int(bars[-1]["time"])
    bars = [{**bar, "time": int(bar["time"]) + shift} for bar in bars]
    if interval == "2h":
        return bars, read_two_hour("BTCUSDT", bars, now, float(bars[-1]["close"]))
    return bars, chart_read("BTCUSDT", bars, now, float(bars[-1]["close"]), None, 0)


def pending_for(interval: str, name: str, signal: dict, bars: list[dict]):
    if not name.startswith("active"):
        return None
    side = name.split("-", 1)[1]
    mother = next(bar for bar in bars if int(bar["time"]) == int(signal["mother_time"]))
    close = float(next(bar for bar in bars if int(bar["time"]) == int(signal["breakout_time"]))["close"])
    if side == "LONG":
        zone_low, zone_high = float(mother["high"]), close
    else:
        zone_low, zone_high = close, float(mother["low"])
    return {
        "symbol": "BTCUSDT",
        "side": side,
        "zone_low": zone_low,
        "zone_high": zone_high,
        "pattern_tf": interval,
        "pattern_time": int(signal["breakout_time"]),
        "expires_at": int(__import__("time").time()) + 18 * 60,
    }


class Handler(BaseHTTPRequestHandler):
    scenario = {"interval": "2h", "name": "ready"}

    def log_message(self, fmt, *args):
        return

    def _send(self, code, body, content_type):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in {"/", "/index.html"}:
            self._send(200, (STATIC / "index.html").read_bytes(), "text/html")
            return
        if path.startswith("/static/"):
            file = STATIC / path[len("/static/"):]
            if file.exists():
                mime = "application/javascript" if file.suffix == ".js" else "text/css" if file.suffix == ".css" else "application/octet-stream"
                self._send(200, file.read_bytes(), mime)
                return
        if path == "/api/state":
            self._send(200, json.dumps({
                "ok": True, "equity": 100, "open": [], "unrealized": 0, "stats": {},
                "margin_usdt": 3, "leverage": 10, "max_open": 8, "issued_today": 0,
                "issued_2h_today": 0, "two_hour_trade": True, "two_hour_limits": {"max_issued_per_day": 2},
                "signals": [{"symbol": "BTCUSDT", "price": 100, "change_pct": 1.2, "reason": "WAIT"}],
                "two_hour": {"rows": {"BTCUSDT": {"state": "inside_ready", "reason": "inside", "active": False}}, "covered": 1, "total": 1},
                "pending_setups": [], "scan_age_sec": 1, "selected": "BTCUSDT",
            }), "application/json")
            return
        if path == "/api/chart":
            interval = self.scenario["interval"]
            name = self.scenario["name"]
            bars, signal = read_for(interval, CASES[name])
            pending = pending_for(interval, name, signal, bars)
            # A 2h read turns expired after 30 minutes. This case is the open window.
            if interval == "2h" and name.startswith("active"):
                signal = {**signal, "state": "waiting"}
            self._send(200, json.dumps({
                "symbol": "BTCUSDT",
                "interval": interval,
                "bars": bars,
                "overlays": {"plan_steps": signal.get("plan_steps") or []},
                "signal": signal,
                "position": None,
                "pending": pending,
                "price": bars[-1]["close"],
                "live": True,
            }), "application/json")
            return
        if path.startswith("/api/logo/"):
            self._send(200, b"", "image/png")
            return
        self._send(404, b"missing", "text/plain")

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if self.path.split("?", 1)[0] == "/api/login":
            self._send(200, json.dumps({"ok": True, "token": "zone-test"}), "application/json")
            return
        self._send(404, b"missing", "text/plain")


@pytest.fixture(scope="module")
def preview():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


def chart_view(page):
    return page.evaluate(
        """() => ({
          marks: (lastMarks || []).map((mark) => mark.text),
          zones: (lastZones || []).map((zone) => ({
            side: zone.side, kind: zone.kind, start: zone.start_time,
            low: zone.zone_low, high: zone.zone_high
          })),
          labels: [...document.querySelectorAll(".zone-side-label")].map((node) => node.textContent),
          bands: [...document.querySelectorAll(".zone-band")].map((node) => ({
            left: node.getBoundingClientRect().left,
            right: node.getBoundingClientRect().right
          })),
          verdict: document.getElementById("chartVerdict").innerText,
          plan: document.getElementById("chartPlan").innerText,
          mother: (lastZones[0] && lastZones[0].start_time) || 0
        })"""
    )


def open_chart(page, base, interval, name):
    Handler.scenario = {"interval": interval, "name": name}
    page.goto(base, wait_until="domcontentloaded")
    if page.locator("#loginBtn").is_visible():
        page.fill("#user", "admin")
        page.fill("#pass", "preview")
        page.click("#loginBtn")
    page.click(f'#tfBox button[data-tf="{interval}"]')
    page.wait_for_function("() => document.getElementById('chartVerdict').innerText.length > 10", timeout=15000)
    page.wait_for_timeout(350)
    return chart_view(page)


def assert_same_state(name, view):
    marks = view["marks"]
    zones = view["zones"]
    verdict = view["verdict"]
    plan = view["plan"]
    labels = " | ".join(view["labels"])
    if name == "ready":
        assert "2" in marks and "3" not in marks and "3×" not in marks
        assert [zone["kind"] for zone in zones] == ["possible", "possible"]
        assert all(zone["start"] == view["mother"] for zone in zones)
        assert "Possible LONG entry" in labels and "Possible SHORT entry" in labels
        assert "ACTIVE LONG entry" not in labels and "ACTIVE SHORT entry" not in labels
        assert "forming candle is still open" in verdict
        assert "Possible Long entry zone" in verdict and "Short entry zone" in verdict
        assert "rejected" not in plan
        assert "Still open" in plan
    elif name == "rejected":
        assert "3×" in marks and "3" not in marks
        assert zones == []
        assert view["labels"] == []
        assert "No entry zone now. The breakout close did not pass." in verdict
        assert "rejected" in plan
    elif name.startswith("active"):
        side = name.split("-", 1)[1]
        assert "3" in marks and "3×" not in marks
        assert len(zones) == 1 and zones[0]["kind"] == "active" and zones[0]["side"] == side
        assert zones[0]["start"] == view["mother"]
        assert "ACTIVE " + side + " entry" in labels
        assert "Possible " + side + " entry" not in labels
        assert "Active " + side.title() + " entry zone" in verdict
    else:
        assert zones == []
        assert "3×" not in marks
        assert "No entry zone now." in verdict


@pytest.mark.skipif(not CHROME.exists(), reason="Chrome is required to render the chart")
@pytest.mark.parametrize("interval", ["2h", "4h"])
@pytest.mark.parametrize("name", list(CASES))
def test_marks_zones_and_text_describe_the_same_state(preview, interval, name):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True, executable_path=str(CHROME))
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        view = open_chart(page, preview, interval, name)
        browser.close()
    assert_same_state(name, view)
    if name == "ready":
        # The band starts at the mother bar, not at the left edge of the history.
        assert view["bands"]
        assert all(band["left"] > 40 for band in view["bands"])


def label_boxes(page):
    return page.evaluate(
        """() => {
          const chart = document.getElementById("chart").getBoundingClientRect();
          const pick = (sel) => [...document.querySelectorAll(sel)].map((node) => {
            const box = node.getBoundingClientRect();
            return { text: node.textContent, left: box.left, right: box.right, top: box.top, bottom: box.bottom };
          });
          return {
            chart: { left: chart.left, right: chart.right, top: chart.top, bottom: chart.bottom },
            labels: pick(".zone-side-label"),
            others: pick(".zone-side-label, .mother-tag, .analysis-mark"),
          };
        }"""
    )


def overlaps(a, b):
    return not (a["right"] <= b["left"] or b["right"] <= a["left"] or a["bottom"] <= b["top"] or b["bottom"] <= a["top"])


@pytest.mark.skipif(not CHROME.exists(), reason="Chrome is required to render the chart")
@pytest.mark.parametrize("name,expect", [
    ("ready", ["Possible LONG entry", "Possible SHORT entry"]),
    ("active-LONG", ["ACTIVE LONG entry"]),
])
def test_phone_zone_labels_stay_readable(preview, name, expect):
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch(headless=True, executable_path=str(CHROME))
        page = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        open_chart(page, preview, "2h", name)
        view = label_boxes(page)
        browser.close()
    texts = " | ".join(item["text"] for item in view["labels"])
    assert all(item in texts for item in expect)
    chart = view["chart"]
    logo = {"left": chart["left"], "right": chart["left"] + 130, "top": chart["bottom"] - 56, "bottom": chart["bottom"]}
    for label in view["labels"]:
        assert label["left"] >= chart["left"] - 1
        assert label["right"] <= chart["right"] + 1
        assert label["top"] >= chart["top"] - 1
        assert label["bottom"] <= chart["bottom"] + 1
        assert not overlaps(label, logo)
        assert label["text"].startswith("Possible ") or label["text"].startswith("ACTIVE ")
    items = view["others"]
    for i, left in enumerate(items):
        for right in items[i + 1:]:
            assert not overlaps(left, right), (left["text"], right["text"])


def test_ready_read_has_no_breakout_candle():
    for interval, reader in (("2h", read_two_hour), ("4h", None)):
        bars, signal = read_for(interval, READY)
        assert signal["breakout_time"] == 0
        assert [step["state"] for step in signal["plan_steps"][:3]] == ["PASS", "PASS", "WAIT"]
        rejected = read_for(interval, TOO_FAR)[1]
        assert rejected["breakout_time"]
        assert rejected["plan_steps"][2]["state"] == "FAIL"
