"""CLI entry: python -m binance_spot_grid."""

from __future__ import annotations

import argparse
import logging

from .bot import GridBot
from .config import load_config
from .logging_setup import setup_logging

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Binance Spot Grid Bot")
    parser.add_argument(
        "--config",
        default=None,
        help="Path to config.yaml (default: CONFIG_PATH or ./config.yaml)",
    )
    parser.add_argument(
        "--max-cycles",
        type=int,
        default=None,
        help="Stop after N poll cycles (useful for smoke tests)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Bootstrap + single cycle then exit",
    )
    args = parser.parse_args(argv)

    cfg = load_config(config_path=args.config)
    setup_logging(cfg.log_path)
    bot = GridBot(cfg)

    if args.once:
        bot._running = True
        bot.bootstrap()
        bot.run_once()
        bot._running = False
        return 0

    bot.run(max_cycles=args.max_cycles)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
