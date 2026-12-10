"""Live wiring — private client smoke (unsigned), top-100 settings, pusher snapshot."""

from ai_futures_pro import __version__
from ai_futures_pro.config.settings import load_settings
from ai_futures_pro.market_data.binance_private import BinancePrivateClient
from ai_futures_pro.realtime.pusher_bridge import PusherBridge


def test_version_086():
    parts = [int(x) for x in __version__.split(".")[:3]]
    assert parts >= [0, 8, 6]


def test_watchlist_allows_100(monkeypatch):
    monkeypatch.setenv("WATCHLIST_SIZE", "100")
    monkeypatch.setenv("SCAN_UNIVERSE_SIZE", "150")
    monkeypatch.setenv("BOT_SESSION_SECRET", "test-secret")
    s = load_settings()
    assert s.watchlist_size == 100
    assert s.scan_universe_size == 150
    # Cap still enforces max 100 watchlist
    monkeypatch.setenv("WATCHLIST_SIZE", "200")
    s2 = load_settings()
    assert s2.watchlist_size == 100


def test_private_client_missing_keys():
    c = BinancePrivateClient("", "")
    assert c.configured is False
    out = c.connectivity_test()
    assert out["ok"] is False
    assert out["orders_placed"] is False


def test_pusher_snapshot_without_config(monkeypatch):
    monkeypatch.delenv("app_id", raising=False)
    monkeypatch.delenv("key", raising=False)
    monkeypatch.delenv("secret", raising=False)
    monkeypatch.delenv("PUSHER_APP_ID", raising=False)
    monkeypatch.delenv("PUSHER_KEY", raising=False)
    monkeypatch.delenv("PUSHER_SECRET", raising=False)
    p = PusherBridge(app_id="", key="", secret="")
    assert p.configured is False
    assert p.trigger("ch", "ev", {"a": 1}).get("skipped") is True
