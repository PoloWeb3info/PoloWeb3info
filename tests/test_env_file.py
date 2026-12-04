"""Tests for safe .env updates used by the control panel."""

from __future__ import annotations

from pathlib import Path

import pytest

from control_panel.env_file import SAFE_KEYS, read_safe_env, update_env


def test_update_env_allowlist(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text(
        "PAPER=true\nGRID_LOWER=44000\nGRID_UPPER=55000\nORDER_SIZE=0.0001\n"
        "KILL_SWITCH=false\nBINANCE_API_KEY=secret\n",
        encoding="utf-8",
    )
    out = update_env(path, {"GRID_LOWER": "45000", "KILL_SWITCH": "true"})
    assert out["GRID_LOWER"] == "45000"
    assert out["KILL_SWITCH"] == "true"
    text = path.read_text(encoding="utf-8")
    assert "BINANCE_API_KEY=secret" in text
    assert "GRID_LOWER=45000" in text


def test_refuses_unsafe_keys(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("PAPER=true\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unsafe"):
        update_env(path, {"BINANCE_API_SECRET": "x"})


def test_upper_must_exceed_lower(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("GRID_LOWER=50000\nGRID_UPPER=60000\n", encoding="utf-8")
    with pytest.raises(ValueError, match="GRID_UPPER"):
        update_env(path, {"GRID_UPPER": "40000"})


def test_read_safe_env_filters(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("PAPER=true\nBINANCE_API_KEY=x\nORDER_SIZE=0.1\n", encoding="utf-8")
    vals = read_safe_env(path)
    assert set(vals) <= SAFE_KEYS
    assert "BINANCE_API_KEY" not in vals
    assert vals["ORDER_SIZE"] == "0.1"
