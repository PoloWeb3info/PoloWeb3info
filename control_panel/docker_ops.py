"""Shell helpers for docker compose control of the grid-bot service."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CmdResult:
    ok: bool
    stdout: str
    stderr: str
    returncode: int


def bot_dir() -> Path:
    return Path(os.getenv("BOT_DIR", "/opt/binance-spot-grid")).resolve()


def status_path() -> Path:
    override = os.getenv("STATUS_PATH")
    if override:
        return Path(override)
    return bot_dir() / "data" / "status.json"


def trades_path() -> Path:
    override = os.getenv("TRADES_PATH")
    if override:
        return Path(override)
    return bot_dir() / "data" / "trades.json"


def env_path() -> Path:
    override = os.getenv("BOT_ENV_PATH")
    if override:
        return Path(override)
    return bot_dir() / ".env"


def compose_cmd(*args: str, timeout: float = 120.0) -> CmdResult:
    """Run docker compose in BOT_DIR. Requires docker CLI + socket mount."""
    cwd = bot_dir()
    cmd = ["docker", "compose", *args]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return CmdResult(
            ok=proc.returncode == 0,
            stdout=(proc.stdout or "").strip(),
            stderr=(proc.stderr or "").strip(),
            returncode=proc.returncode,
        )
    except FileNotFoundError:
        return CmdResult(
            ok=False,
            stdout="",
            stderr="docker CLI not found in control-panel container",
            returncode=127,
        )
    except subprocess.TimeoutExpired:
        return CmdResult(
            ok=False,
            stdout="",
            stderr=f"command timed out after {timeout}s: {' '.join(cmd)}",
            returncode=124,
        )


def container_running(service: str = "grid-bot") -> bool | None:
    """Return True/False if known, None if docker unavailable."""
    result = compose_cmd("ps", "--status", "running", "--services", timeout=30.0)
    if not result.ok and result.returncode == 127:
        return None
    if not result.ok:
        # Fallback: try plain ps
        result = compose_cmd("ps", "--services", "--filter", "status=running", timeout=30.0)
        if not result.ok:
            return None
    services = {line.strip() for line in result.stdout.splitlines() if line.strip()}
    return service in services


def start_bot() -> CmdResult:
    # --no-build: image already on host; avoids needing full build context in-panel
    return compose_cmd("up", "-d", "--no-build", "grid-bot")


def stop_bot() -> CmdResult:
    return compose_cmd("stop", "grid-bot")


def restart_bot() -> CmdResult:
    # Recreate so refreshed .env is applied; do not rebuild from inside the panel.
    return compose_cmd("up", "-d", "--no-build", "--force-recreate", "grid-bot")

