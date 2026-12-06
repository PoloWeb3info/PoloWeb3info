from __future__ import annotations

import os

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import current_status, require_admin

router = APIRouter(prefix="/api/admin/indicators", tags=["Admin: Indicator Management"])


class IndicatorSettings(BaseModel):
    ema_fast: int | None = Field(default=None, ge=2, le=200)
    ema_slow: int | None = Field(default=None, ge=3, le=400)
    rsi_period: int | None = Field(default=None, ge=2, le=100)
    rsi_buy_below: float | None = None
    rsi_sell_above: float | None = None
    macd_fast: int | None = None
    macd_slow: int | None = None
    macd_signal: int | None = None
    bb_period: int | None = None
    bb_std: float | None = None
    atr_period: int | None = None


@router.get("/")
async def get_indicators(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    cfg = ((st.get("analysis") or {}).get("indicator_config")) or {
        "ema_fast": int(os.getenv("IND_EMA_FAST") or 9),
        "ema_slow": int(os.getenv("IND_EMA_SLOW") or 21),
        "rsi_period": int(os.getenv("IND_RSI_PERIOD") or 14),
        "macd": [
            int(os.getenv("IND_MACD_FAST") or 12),
            int(os.getenv("IND_MACD_SLOW") or 26),
            int(os.getenv("IND_MACD_SIGNAL") or 9),
        ],
        "bb_period": int(os.getenv("IND_BB_PERIOD") or 20),
        "bb_std": float(os.getenv("IND_BB_STD") or 2),
        "atr_period": int(os.getenv("IND_ATR_PERIOD") or 14),
    }
    return {
        "module": "indicators",
        "ok": True,
        "config": cfg,
        "live_values": (st.get("analysis") or {}).get("indicators"),
        "note": "Runtime env knobs: IND_EMA_FAST, IND_EMA_SLOW, IND_RSI_PERIOD, IND_MACD_*, IND_BB_*, IND_ATR_PERIOD",
    }


@router.post("/")
async def set_indicators(body: IndicatorSettings, _: None = Depends(require_admin)) -> dict:
    # Persist requested settings into a sidecar file for next process boot (compose env remains source of truth for Docker).
    from pathlib import Path
    import json

    path = Path(os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json").with_name("indicator_settings.json")
    data = {k: v for k, v in body.model_dump().items() if v is not None}
    existing = {}
    if path.is_file():
        try:
            existing = json.loads(path.read_text())
        except Exception:  # noqa: BLE001
            existing = {}
    existing.update(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    return {"module": "indicators", "ok": True, "saved": existing, "applies_on": "next_config_reload"}
