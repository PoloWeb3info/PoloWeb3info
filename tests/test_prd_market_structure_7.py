"""PRD §7 — Automatic Market Structure Analysis (confirmed pivots)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.market.structure import (
    MarketStructureConfig,
    analyze_market_structure,
    find_confirmed_pivots,
)


def _zigzag(n: int = 120) -> list[dict[str, float]]:
    """Synthetic swings so pivots are unambiguous."""
    out = []
    price = 100.0
    for i in range(n):
        # 8-bar up, 8-bar down
        phase = (i // 8) % 2
        step = 1.2 if phase == 0 else -1.2
        price += step
        noise = 0.15
        out.append(
            {
                "ts": 1_700_000_000_000 + i * 300_000,
                "open": price - 0.1,
                "high": price + 0.8 + noise,
                "low": price - 0.8 - noise,
                "close": price,
                "volume": 10.0 + (i % 5),
            }
        )
    return out


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_confirmed_pivot_requires_right_side() -> None:
    candles = _zigzag(80)
    left, right = 3, 3
    # At as_of = left+right-1, no pivot can be confirmed yet for index `left`
    early = find_confirmed_pivots(candles, left=left, right=right, as_of_index=left + right - 1)
    assert early == []
    # After enough bars, pivots appear and confirm_index = index + right
    pivots = find_confirmed_pivots(candles, left=left, right=right, as_of_index=len(candles) - 1)
    assert pivots
    for p in pivots:
        assert p.confirm_index == p.index + right
        assert p.confirm_index < len(candles)
        # Pivot must not be knowable before confirm_index
        earlier = find_confirmed_pivots(candles, left=left, right=right, as_of_index=p.confirm_index - 1)
        assert all(not (e.index == p.index and e.kind == p.kind) for e in earlier)


def test_no_future_leakage_in_labels_and_events() -> None:
    candles = _zigzag(100)
    cfg = MarketStructureConfig(pivot_left=2, pivot_right=2)
    full = analyze_market_structure(candles, cfg)
    assert full["ready"] is True
    assert full["rules"]["confirmed_pivots_only"] is True
    assert full["rules"]["no_future_leakage"] is True
    # Truncate series before last pivot confirmation — that pivot must vanish
    if full["pivots"]:
        last = full["pivots"][-1]
        cut = last["confirm_index"]
        partial = analyze_market_structure(candles[:cut], cfg)  # last bar index cut-1
        assert all(
            not (p["index"] == last["index"] and p["kind"] == last["kind"]) for p in partial.get("pivots") or []
        )


def test_structure_features_present() -> None:
    candles = _zigzag(120)
    out = analyze_market_structure(candles, MarketStructureConfig(pivot_left=2, pivot_right=2))
    assert out["ready"] is True
    assert out["section"] == "7_automatic_market_structure_analysis"
    for feat in (
        "swing_high",
        "swing_low",
        "higher_high",
        "higher_low",
        "lower_high",
        "lower_low",
        "break_of_structure",
        "change_of_character",
        "support_zones",
        "resistance_zones",
        "breakout",
        "retest",
        "fake_breakout",
        "auto_draw_sr_zones",
        "confirmed_pivots_only",
    ):
        assert feat in out["features"]
    assert out["trend"] in {"uptrend", "downtrend", "range"}
    assert isinstance(out["swing_high"], list)
    assert isinstance(out["swing_low"], list)
    assert isinstance(out["support_zones"], list)
    assert isinstance(out["resistance_zones"], list)
    assert out["drawings"]["zones"]
    # Labels subset of HH/HL/LH/LL
    labels = {p["label"] for p in out["pivots"] if p.get("label")}
    assert labels <= {"HH", "HL", "LH", "LL"}


def test_bos_or_choch_or_breakout_fields() -> None:
    candles = _zigzag(150)
    out = analyze_market_structure(candles, MarketStructureConfig(pivot_left=2, pivot_right=2))
    assert "bos" in out and "choch" in out
    assert "breakouts" in out and "retests" in out and "fake_breakouts" in out
    # Events must reference confirmed pivots only
    for e in out.get("structure_events") or []:
        assert e["pivot_confirm_index"] <= e["index"]


def test_admin_market_structure_api(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    candles = _zigzag(120)

    class FakeClient:
        def fetch_klines(self, symbol: str, interval: str = "5m", limit: int = 200):
            return candles

    monkeypatch.setattr("spot_ta_bot.admin.modules.market_structure.get_bot", lambda: None)
    monkeypatch.setattr(
        "spot_ta_bot.admin.modules.market_structure.BinancePublicClient",
        lambda: FakeClient(),
    )
    client = TestClient(app)
    r = client.get(
        "/api/admin/market-structure/?symbol=BTC/USDT&interval=5m",
        headers={"X-Admin-Password": "change-me"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "7_automatic_market_structure_analysis"
    assert body["analysis"]["ready"] is True
    assert "confirmed_pivots_only" in body["features"]
    assert body["analysis"]["rules"]["no_signal_before_pivot_knowable"] is True

    mods = client.get("/api/admin/modules", headers={"X-Admin-Password": "change-me"}).json()
    ids = {m["id"] for m in mods["modules"]}
    assert "market_structure" in ids

    html = client.get("/").text
    assert "Market Structure Engine" in html
