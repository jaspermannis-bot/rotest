#!/usr/bin/env python3
"""Start the RoTest testing bot."""

from __future__ import annotations

import logging
import sys

from rotest.bot import create_bot
from rotest.config import config_warnings, load_config


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    cfg = load_config()
    if not cfg.token:
        sys.exit(
            "DISCORD_TOKEN is not set. Copy .env.example to .env and add your bot token."
        )
    for warning in config_warnings(cfg):
        logging.warning("Config: %s", warning)
    bot = create_bot(cfg)
    bot.run(cfg.token, log_handler=None)


if __name__ == "__main__":
    main()
