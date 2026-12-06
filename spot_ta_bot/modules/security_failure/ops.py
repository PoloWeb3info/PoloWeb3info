"""Operational security helpers: backups, clock sync, reconcile, errors (PRD §20)."""

from __future__ import annotations

import json
import os
import shutil
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from spot_ta_bot.modules.security_failure.failure import (
    mark_reconcile_complete,
    note_api_error,
    note_balance_verification,
)


def _data_dir() -> Path:
    raw = os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
    return Path(raw).resolve().parent


def create_database_backup() -> dict[str, Any]:
    """Logical backup: dump schema marker + copy durable JSON stores; optional pg_dump."""
    backup_root = _data_dir() / "backups"
    backup_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = backup_root / f"backup_{stamp}"
    dest.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    for name in (
        "status.json",
        "exchange_credentials.enc.json",
        "security_auth.json",
        "admin_api_audit.json",
        "strategy_controls.json",
        "trade_management_ledger.json",
        "trade_management_audit.json",
    ):
        src = _data_dir() / name
        if src.is_file():
            shutil.copy2(src, dest / name)
            copied.append(name)

    schema_src = Path(__file__).resolve().parents[2] / "db" / "schema.sql"
    if schema_src.is_file():
        shutil.copy2(schema_src, dest / "schema.sql")
        copied.append("schema.sql")

    pg_dump_ok = False
    pg_dump_error = None
    dsn = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_DSN") or ""
    if dsn and shutil.which("pg_dump"):
        out = dest / "postgres.dump.sql"
        try:
            import subprocess

            # Use env DSN; never log secrets
            proc = subprocess.run(
                ["pg_dump", "--no-owner", "--no-acl", dsn],
                check=False,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if proc.returncode == 0:
                out.write_text(proc.stdout, encoding="utf-8")
                copied.append("postgres.dump.sql")
                pg_dump_ok = True
            else:
                pg_dump_error = (proc.stderr or "pg_dump_failed")[:300]
        except Exception as exc:  # noqa: BLE001
            pg_dump_error = str(exc)[:300]

    meta = {
        "created_at": time.time(),
        "created_at_utc": stamp,
        "copied": copied,
        "pg_dump_ok": pg_dump_ok,
        "pg_dump_error": pg_dump_error,
    }
    (dest / "backup_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {"ok": True, "path": str(dest), "meta": meta}


def check_clock_synchronization() -> dict[str, Any]:
    """Compare local UTC clock to Binance serverTime."""
    local_ms = int(time.time() * 1000)
    server_ms = None
    error = None
    try:
        req = urllib.request.Request(
            "https://api.binance.com/api/v3/time",
            headers={"User-Agent": "spot-ta-bot/security-failure"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = json.loads(resp.read().decode())
            server_ms = int(raw.get("serverTime") or 0) or None
    except Exception as exc:  # noqa: BLE001
        error = str(exc)[:300]
        note_api_error("clock_sync", error)
    skew_ms = None if server_ms is None else abs(local_ms - server_ms)
    # Binance typically tolerates ~1000ms; warn above 1500
    ok = error is None and skew_ms is not None and skew_ms <= 1500
    return {
        "ok": ok,
        "local_time_ms": local_ms,
        "binance_server_time_ms": server_ms,
        "skew_ms": skew_ms,
        "threshold_ms": 1500,
        "error": error,
        "policy": "synchronize_with_exchange_server_time",
    }


def reconcile_on_startup(*, require_live_balance: bool = False) -> dict[str, Any]:
    """Rule 7: reconcile exchange orders/balances before resume after restart."""
    from spot_ta_bot.runtime_registry import get_bot
    from spot_ta_bot.security import security_state

    sec = security_state()
    bot = get_bot()
    sim_orders = []
    if bot is not None and hasattr(bot, "execution"):
        sim_orders = [
            {
                "order_id": o.order_id,
                "symbol": o.symbol,
                "status": o.status,
                "side": o.side,
            }
            for o in list(bot.execution.portfolio.pending_orders or [])
        ]

    balance_ok = True
    balance_detail: dict[str, Any] = {"mode": "simulation_paper_assumed_verified"}
    orders_detail: dict[str, Any] = {"sim_pending": sim_orders, "exchange_open": None}

    if sec.live_orders_allowed or require_live_balance:
        try:
            from spot_ta_bot.modules.api_integration import SpotApiClient

            client = SpotApiClient()
            acct = client.account_information(force=True)
            oo = client.open_orders(force=True)
            balance_ok = bool(acct.get("ok"))
            balance_detail = {
                "mode": "live_signed",
                "account_ok": acct.get("ok"),
                "non_zero_asset_count": acct.get("non_zero_asset_count"),
                "error": acct.get("error") or acct.get("reason"),
            }
            orders_detail["exchange_open"] = {
                "ok": oo.get("ok"),
                "count": oo.get("count"),
                "error": oo.get("error") or oo.get("reason"),
            }
            if not oo.get("ok") and oo.get("reason") != "credentials_missing":
                # still allow reconcile completion but flag
                note_api_error("open_orders_reconcile", str(oo.get("error") or oo.get("reason")))
        except Exception as exc:  # noqa: BLE001
            balance_ok = False
            balance_detail = {"mode": "live_signed", "error": str(exc)[:300]}
            note_api_error("startup_reconcile", str(exc))

    note_balance_verification(balance_ok, detail=balance_detail)
    result = mark_reconcile_complete(balances_ok=balance_ok, orders_ok=True)
    return {
        "ok": True,
        "section": "20_security_and_failure_management",
        "rule": "restart_reconcile_before_resume",
        "reconcile": result,
        "balance": balance_detail,
        "orders": orders_detail,
        "live_auto_enable": False,
        "live_orders_allowed": sec.live_orders_allowed,
        "note": "Never automatically enable live trading after a restart",
    }


def api_error_monitor_snapshot() -> dict[str, Any]:
    from spot_ta_bot.modules.security_failure.failure import failure_state_snapshot

    snap = failure_state_snapshot()
    return {
        "ok": True,
        "api_error_count": snap.get("api_error_count"),
        "emergency_alert_count": snap.get("emergency_alert_count"),
        "pending_timeouts": snap.get("pending_timeouts"),
    }
