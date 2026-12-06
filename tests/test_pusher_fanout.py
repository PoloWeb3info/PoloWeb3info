"""Optional Pusher fanout — never requires network when credentials absent."""

from __future__ import annotations

from spot_ta_bot.admin.pusher_fanout import pusher_config, trigger_event
from spot_ta_bot.admin.ws_hub import live_config_for_ui


def test_pusher_config_public_hides_secret(monkeypatch) -> None:
    monkeypatch.setenv("PUSHER_APP_ID", "app123")
    monkeypatch.setenv("PUSHER_KEY", "key_public")
    monkeypatch.setenv("PUSHER_SECRET", "super-secret-value")
    monkeypatch.setenv("PUSHER_CLUSTER", "ap1")
    monkeypatch.setenv("PUSHER_CHANNEL", "spot-ta-admin")
    cfg = pusher_config(public=True)
    assert cfg["configured"] is True
    assert cfg["enabled"] is True
    assert cfg["cluster"] == "ap1"
    assert cfg["key"] == "key_public"
    assert "secret" not in cfg
    assert "super-secret-value" not in str(cfg)


def test_trigger_skipped_without_creds(monkeypatch) -> None:
    monkeypatch.delenv("PUSHER_APP_ID", raising=False)
    monkeypatch.delenv("PUSHER_KEY", raising=False)
    monkeypatch.delenv("PUSHER_SECRET", raising=False)
    out = trigger_event("admin_status", {"type": "status", "active_positions": 1})
    assert out.get("skipped") is True


def test_live_config_includes_pusher_block(monkeypatch) -> None:
    monkeypatch.setenv("PUSHER_APP_ID", "app123")
    monkeypatch.setenv("PUSHER_KEY", "key_public")
    monkeypatch.setenv("PUSHER_SECRET", "super-secret-value")
    monkeypatch.setenv("PUSHER_CLUSTER", "ap1")
    cfg = live_config_for_ui()
    assert cfg["pusher"]["configured"] is True
    assert cfg["pusher"]["primary"] == "native_ws"
    assert "super-secret-value" not in str(cfg)
