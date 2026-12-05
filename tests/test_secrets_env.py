"""API key masking / env secret helpers."""

from __future__ import annotations

from pathlib import Path

from control_panel.env_file import (
    clear_api_keys,
    mask_secret,
    secrets_status,
    update_env,
)


def test_mask_secret() -> None:
    assert mask_secret("") == ""
    assert "…" in mask_secret("abcdefghijklmnop")
    assert mask_secret("short") == "••••••••"


def test_save_and_status_masks(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("PAPER=true\n", encoding="utf-8")
    update_env(
        path,
        {
            "BINANCE_API_KEY": "ABCDEFGHIJKLMNOPQRST",
            "BINANCE_API_SECRET": "secretsecretsecret12",
        },
    )
    st = secrets_status(path)
    assert st["keys_ready"] is True
    assert st["api_key_hint"].startswith("ABCD")
    assert "secretsecret" not in st["api_key_hint"]
    assert st["api_secret_hint"] == "••••••••"
    # raw file still has values for docker
    text = path.read_text(encoding="utf-8")
    assert "BINANCE_API_KEY=ABCDEFGHIJKLMNOPQRST" in text


def test_clear_keys(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text(
        "PAPER=false\nBINANCE_API_KEY=ABCDEFGHIJKLMNOP\nBINANCE_API_SECRET=zzzzzzzzzzzzzzzz\n",
        encoding="utf-8",
    )
    st = clear_api_keys(path)
    assert st["keys_ready"] is False
    text = path.read_text(encoding="utf-8")
    assert "BINANCE_API_KEY=\n" in text or "BINANCE_API_KEY=\r\n" in text or text.count("BINANCE_API_KEY=") == 1
