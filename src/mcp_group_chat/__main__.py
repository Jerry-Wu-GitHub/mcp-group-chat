"""MCP 服务器命令行入口。"""

import argparse
import logging
import os
import sys

from .logging_setup import configure_logging
from .server import mcp

logger = logging.getLogger(__name__)


def main() -> None:
    """解析命令行参数并启动 MCP 服务器。"""
    log_path = configure_logging()
    logger.info(
        "cli.start pid=%s log_file=%s argv=%s",
        os.getpid(),
        log_path,
        sys.argv,
    )
    parser = argparse.ArgumentParser(
        prog="mcp-group-chat",
        description="群聊 MCP 服务器（默认使用 stdio 传输）。",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "sse", "streamable-http"),
        default="stdio",
        help="MCP 传输方式，默认 stdio。",
    )
    args = parser.parse_args()
    logger.info("cli.run transport=%s", args.transport)
    try:
        mcp.run(transport=args.transport)
    except BaseException:
        logger.exception("cli.crash")
        raise
    finally:
        logger.info("cli.exit")


if __name__ == "__main__":
    main()
