"""Entry: python -m spot_ta_bot"""

from __future__ import annotations

import logging
import os
import sys
import threading

from spot_ta_bot.app import SpotTABot
from spot_ta_bot.config import load_config


def main() -> int:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    cfg = load_config()
    bot = SpotTABot(cfg)
    from spot_ta_bot.runtime_registry import register_bot

    register_bot(bot)

    if cfg.admin_enabled:
        def _serve() -> None:
            import uvicorn
            from spot_ta_bot.admin.panel import app

            uvicorn.run(app, host=cfg.admin_host, port=cfg.admin_port, log_level="info")

        threading.Thread(target=_serve, name="admin-panel", daemon=True).start()

    # One-shot mode for CI / deploy smoke
    if "--once" in sys.argv:
        bot.db_startup = bot.db.startup()
        bot.ensure_security_startup()
        status = bot.tick()
        print(
            f"prd_ok mode={status['trading_mode']} market={status['market_type']} "
            f"equity={status['capital']['equity_usdt']} signal={status['signal']['action']} "
            f"pg={(status.get('database') or {}).get('postgres', {}).get('ok')} "
            f"redis={(status.get('database') or {}).get('redis', {}).get('ok')} "
            f"reconcile={(status.get('startup_reconcile') or {}).get('ok')} "
            f"live_auto_enable=false"
        )
        return 0

    bot.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
