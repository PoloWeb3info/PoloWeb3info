"""Volume Breakout + Retest — Top 100 AI Scanner (Phase 1–2 foundation).

Deterministic rules only. Strategy never submits exchange orders.
Paper-first upgrade path until acceptance gates pass.
"""

from __future__ import annotations

from spot_ta_bot.modules.volume_breakout_top100.config import (
    VolumeBreakoutTop100Config,
    apply_upgrade_path_defaults,
    load_vbr_config,
    save_vbr_config,
)
from spot_ta_bot.modules.volume_breakout_top100.ranking import (
    rank_top100_candidates,
    score_breakout_readiness,
)
from spot_ta_bot.modules.volume_breakout_top100.rejects import evaluate_entry_rejects
from spot_ta_bot.modules.volume_breakout_top100.universe import (
    select_top100_usdt_universe,
    top100_status_block,
)

__all__ = [
    "VolumeBreakoutTop100Config",
    "apply_upgrade_path_defaults",
    "load_vbr_config",
    "save_vbr_config",
    "rank_top100_candidates",
    "score_breakout_readiness",
    "evaluate_entry_rejects",
    "select_top100_usdt_universe",
    "top100_status_block",
]
