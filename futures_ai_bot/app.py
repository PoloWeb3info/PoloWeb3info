"""Step 1 entrypoint — prints locked config + arming state (no trading)."""

from __future__ import annotations

import json

from futures_ai_bot import __product__, __version__
from futures_ai_bot.config import load_settings
from futures_ai_bot.risk import plan_position_size
from futures_ai_bot.security import evaluate_arming


def main() -> None:
    settings = load_settings()
    size = plan_position_size(settings)
    arming = evaluate_arming(settings)
    payload = {
        "product": __product__,
        "version": __version__,
        "step": 6,
        "settings": settings.as_dict(),
        "sizing": size.as_dict(),
        "arming": arming.as_dict(),
        "honesty": settings.honesty_note,
        "modules_ready": [
            "config",
            "risk.sizing",
            "risk.gates",
            "security.arming",
            "market_data",
            "universe",
            "structure",
            "analysis",
            "execution.paper",
            "journal",
        ],
        "deploy": "not_in_step_6",
    }
    print(json.dumps(payload, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
