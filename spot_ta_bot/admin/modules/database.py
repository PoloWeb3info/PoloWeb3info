"""Admin: Database (Architecture C + PRD §18)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.db.postgres import PostgresStore
from spot_ta_bot.db.redis_store import RedisStore
from spot_ta_bot.modules.database_structure import REQUIRED_TABLES, full_catalog

router = APIRouter(prefix="/api/admin/database", tags=["Admin: Database"])


@router.get("/")
async def database(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    pg = PostgresStore()
    redis = RedisStore()
    cat = full_catalog()
    return {
        "module": "database",
        "ok": True,
        "section": "18_database_structure",
        "runtime": st.get("database"),
        "writes": st.get("database_writes"),
        "postgres": pg.health(),
        "redis": redis.health(),
        "prd18": {
            "required_tables": list(REQUIRED_TABLES),
            "table_count": len(REQUIRED_TABLES),
            "catalog": cat,
            "live": pg.prd18_table_status() if pg.enabled else {"ok": False, "skipped": True},
        },
        "recent": {
            "signals": pg.recent("signals", 10),
            "orders": pg.recent("orders", 10),
            "trades": pg.recent("trades", 10),
            "audit_logs": pg.recent("audit_logs", 10),
            "strategy_config": pg.recent("strategy_config", 10),
            "candles": pg.recent("candles", 5),
            "trading_signals": pg.recent("trading_signals", 5),
            "trade_orders": pg.recent("trade_orders", 5),
            "trade_fills": pg.recent("trade_fills", 5),
            "admin_activity_logs": pg.recent("admin_activity_logs", 5),
        },
        "requirements": [
            "PostgreSQL",
            "Redis for temporary market data and job coordination",
            "25 required durable tables (PRD §18)",
            "NUMERIC decimal precision for financial records",
            "UTC TIMESTAMPTZ timestamps",
            "source candle timestamp + indicator calc version",
            "never overwrite actual exchange execution records",
            "Historical candle storage",
            "Signal history",
            "Order and trade history",
            "Strategy configuration",
            "Audit logs",
        ],
        "related": "/api/admin/database-structure/",
    }
