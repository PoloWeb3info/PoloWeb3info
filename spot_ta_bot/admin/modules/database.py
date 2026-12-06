"""Admin: Database (Architecture C)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.db.postgres import PostgresStore
from spot_ta_bot.db.redis_store import RedisStore

router = APIRouter(prefix="/api/admin/database", tags=["Admin: Database"])


@router.get("/")
async def database(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    pg = PostgresStore()
    redis = RedisStore()
    return {
        "module": "database",
        "ok": True,
        "runtime": st.get("database"),
        "writes": st.get("database_writes"),
        "postgres": pg.health(),
        "redis": redis.health(),
        "recent": {
            "signals": pg.recent("signals", 10),
            "orders": pg.recent("orders", 10),
            "trades": pg.recent("trades", 10),
            "audit_logs": pg.recent("audit_logs", 10),
            "strategy_config": pg.recent("strategy_config", 10),
            "candles": pg.recent("candles", 5),
        },
        "requirements": [
            "PostgreSQL",
            "Redis for temporary market data and job coordination",
            "Historical candle storage",
            "Signal history",
            "Order and trade history",
            "Strategy configuration",
            "Audit logs",
        ],
    }
