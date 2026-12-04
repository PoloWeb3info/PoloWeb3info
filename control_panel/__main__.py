"""Run: python -m control_panel"""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    host = os.getenv("CONTROL_PANEL_HOST", "0.0.0.0")
    port = int(os.getenv("CONTROL_PANEL_PORT", "8080"))
    uvicorn.run(
        "control_panel.app:app",
        host=host,
        port=port,
        log_level=os.getenv("LOG_LEVEL", "info"),
    )


if __name__ == "__main__":
    main()
