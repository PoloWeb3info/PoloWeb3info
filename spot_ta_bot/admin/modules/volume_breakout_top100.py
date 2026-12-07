"""Admin API — Volume Breakout Top 100 upgrade path (Phase 1–2)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import require_admin
from spot_ta_bot.modules.volume_breakout_top100 import (
    apply_upgrade_path_defaults,
    load_vbr_config,
    top100_status_block,
)
from spot_ta_bot.modules.volume_breakout_top100.ranking import rank_top100_candidates
from spot_ta_bot.modules import market_scanner as scanner

router = APIRouter(prefix="/api/admin/volume-breakout-top100", tags=["Admin: Volume Breakout Top 100"])


@router.get("/")
async def get_vbr_status(_: None = Depends(require_admin)) -> dict:
    cfg = load_vbr_config()
    results = scanner.load_results()
    ranked = rank_top100_candidates(results.get("rows") or [], min_score=cfg.min_route_score)
    strong = [r for r in ranked if r.get("strong_signal")]
    return {
        "module": "volume_breakout_top100",
        "ok": True,
        "section": "volume_breakout_top100_phase_1_2",
        "title": "Volume Breakout Top 100",
        **top100_status_block(),
        "ranked_candidates": ranked[:40],
        "strong_candidates": strong[:20],
        "scanner_universe_size": len(scanner.load_config().watchlist),
        "note": (
            "Paper-first upgrade path. Primary strategy = Volume Breakout + Retest. "
            "Live unlock only after Phase 4 gates + explicit user approval. "
            "No profitability promise."
        ),
    }


@router.post("/activate")
async def activate_vbr_path(_: None = Depends(require_admin)) -> dict:
    """Activate Phase 1–2 defaults: Top 100, VBR primary, $50, max 2, paper-first."""
    result = apply_upgrade_path_defaults(activate=True)
    return {
        "module": "volume_breakout_top100",
        "action": "activate",
        **result,
    }
