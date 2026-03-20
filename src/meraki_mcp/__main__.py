from __future__ import annotations

import logging

from meraki_mcp.config import AppConfig
from meraki_mcp.server import mcp


def main() -> None:
    config = AppConfig.from_env()
    logging.basicConfig(level=getattr(logging, config.log_level, logging.INFO))
    mcp.settings.host = config.http_host
    mcp.settings.port = config.http_port
    mcp.run(transport=config.transport)


if __name__ == "__main__":
    main()
