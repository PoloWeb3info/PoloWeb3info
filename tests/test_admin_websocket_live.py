"""Admin panel WebSocket live push — replaces full-page auto-refresh."""

from __future__ import annotations

from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.admin.ws_hub import ADMIN_WS_PATH, live_config_for_ui


def test_live_config_defaults() -> None:
    cfg = live_config_for_ui()
    assert cfg["ws_enabled"] is True
    assert cfg["ws_path"] == "/ws/admin"
    assert cfg["auto_refresh_default"] is False
    assert cfg["positions_channel"] is True


def test_admin_ws_auth_and_status_push() -> None:
    client = TestClient(app)
    with client.websocket_connect(ADMIN_WS_PATH) as ws:
        ws.send_json({"type": "auth", "password": "change-me"})
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        assert hello["ok"] is True
        assert hello["config"]["ws_enabled"] is True
        status = ws.receive_json()
        assert status["type"] == "status"
        assert "equity_usdt" in status or "trading_mode" in status
        assert "open_positions" in status
        # Initial positions frame (all open pairs) follows status.
        positions = None
        for _ in range(6):
            msg = ws.receive_json()
            if msg.get("type") == "positions":
                positions = msg
                break
            if msg.get("type") == "status":
                continue
        assert positions is not None
        assert isinstance(positions.get("open_positions"), list)
        ws.send_json({"type": "ping"})
        pong = None
        for _ in range(8):
            msg = ws.receive_json()
            if msg.get("type") == "pong":
                pong = msg
                break
        assert pong is not None and pong["type"] == "pong"


def test_admin_ws_rejects_bad_password() -> None:
    client = TestClient(app)
    with client.websocket_connect(ADMIN_WS_PATH) as ws:
        ws.send_json({"type": "auth", "password": "wrong-password"})
        msg = ws.receive_json()
        assert msg["type"] == "error"
        assert msg["detail"] == "invalid_password"


def test_panel_html_wires_ws_not_auto_poll() -> None:
    html = TestClient(app).get("/").text
    assert "ADMIN_LIVE" in html
    assert "/ws/admin" in html
    assert "Poll: off" in html
    assert "connectAdminWs" in html
    assert "reg-stage" in html
