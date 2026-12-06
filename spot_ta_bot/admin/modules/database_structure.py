"""PRD §18 — Database Structure admin module."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import require_admin
from spot_ta_bot.db.postgres import PostgresStore
from spot_ta_bot.modules.database_structure import (
    DatabaseStructureEngine,
    REQUIRED_TABLES,
    full_catalog,
)
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/database-structure", tags=["Admin: Database Structure §18"])


def _engine() -> DatabaseStructureEngine:
    bot = get_bot()
    if bot is not None and hasattr(bot, "backend") and hasattr(bot.backend, "database_structure"):
        return bot.backend.database_structure
    return DatabaseStructureEngine()


@router.get("/")
async def database_structure_overview(_: None = Depends(require_admin)) -> dict:
    return _engine().admin_overview()


@router.get("/catalog")
async def database_structure_catalog(_: None = Depends(require_admin)) -> dict:
    return full_catalog()


@router.get("/coverage")
async def database_structure_coverage(_: None = Depends(require_admin)) -> dict:
    eng = _engine()
    return {
        "ok": True,
        "module": "database_structure",
        "section": "18_database_structure",
        "required_tables": list(REQUIRED_TABLES),
        "evaluate": eng.evaluate(),
    }


@router.post("/migrate")
async def database_structure_migrate(_: None = Depends(require_admin)) -> dict:
    pg = PostgresStore()
    result = pg.migrate()
    return {
        "ok": bool(result.get("ok")),
        "module": "database_structure",
        "section": "18_database_structure",
        "migrate": result,
        "tables": pg.prd18_table_status() if result.get("ok") else None,
    }


class RecentQuery(BaseModel):
    table: str = Field(default="trade_fills")
    limit: int = Field(default=10, ge=1, le=100)


@router.get("/recent/{table}")
async def database_structure_recent(table: str, limit: int = 10, _: None = Depends(require_admin)) -> dict:
    if table not in REQUIRED_TABLES:
        raise HTTPException(status_code=400, detail="unknown_or_not_required_table")
    pg = PostgresStore()
    return {
        "ok": True,
        "module": "database_structure",
        "section": "18_database_structure",
        "table": table,
        "rows": pg.recent(table, limit=min(max(limit, 1), 100)),
    }
