"""Admin panel generic module UI (no raw-JSON-only tabs)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app


def test_home_includes_generic_module_renderer() -> None:
    html = TestClient(app).get("/").text
    assert "renderGenericModule" in html
    assert 'id="gen-metrics"' in html
    assert 'id="gen-rows"' in html
    assert 'id="gen-lists"' in html
    assert "Raw API response" in html
    # Exchange raw dump is collapsed, not the main surface
    assert "Connection / API details" in html
