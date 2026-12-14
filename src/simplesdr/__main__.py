"""Entry point: python -m simplesdr"""
from __future__ import annotations

import logging
import sys

from aiohttp import web

from .app import create_app
from .config import Config, ConfigError


def main() -> int:
    try:
        config = Config.from_env()
    except ConfigError as exc:
        print(f"simplesdr: configuration error: {exc}", file=sys.stderr)
        return 2
    logging.basicConfig(
        level=config.log_level,
        stream=sys.stdout,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    logging.getLogger(__name__).info(
        "SimpleSdr starting on port %d, receiver %s", config.port, config.owrx_url
    )
    web.run_app(create_app(config), port=config.port, print=None, handle_signals=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
