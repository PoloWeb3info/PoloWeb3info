from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, Depends, Query

from spot_ta_bot.admin.deps import STATUS_PATH, current_status, require_admin

router = APIRouter(prefix="/api/admin/logs", tags=["Admin: System Logs"])


@router.get("/")
async def logs(limit: int = Query(default=100, ge=10, le=500), _: None = Depends(require_admin)) -> dict:
    st = current_status()
    # Prefer mounted bot log if present; else synthesize from status cycles
    candidates = [
        Path(STATUS_PATH).with_name("bot.log"),
        Path("/opt/spot-ta-bot/data/spot_ta/bot.log"),
        Path(os.getenv("BOT_LOG_PATH") or "/var/log/spot-ta-bot.log"),
    ]
    lines: list[str] = []
    source = None
    for p in candidates:
        if p.is_file():
            try:
                raw = p.read_text(encoding="utf-8", errors="replace").splitlines()
                lines = raw[-limit:]
                source = str(p)
                break
            except OSError:
                continue
    if not lines:
        source = "status_snapshot"
        lines = [
            f"cycle={st.get('cycle')} mode={st.get('trading_mode')} signal={(st.get('signal') or {}).get('action')} "
            f"equity={(st.get('capital') or {}).get('equity_usdt')} api_ok={(st.get('api_monitor') or {}).get('ok')} "
            f"error={st.get('error')}"
        ]
    return {"module": "logs", "ok": True, "source": source, "lines": lines}
