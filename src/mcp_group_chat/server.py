"""MCP 服务器实例与工具注册。

本模块创建全局 :class:`FastMCP` 服务器，并把基础工具函数与便捷工具
函数全部注册为 MCP 工具。
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:
    from mcp.server.mcpserver import MCPServer as FastMCP

from .api import (
    create_group,
    dissolve_group,
    get_group,
    get_member,
    get_message,
    get_my_member,
    join_group,
    list_members,
    list_messages,
    recall_message,
    remove_member,
    send_message,
    update_group,
    update_member,
)
from .common import close_http_client
from .logging_setup import (
    configure_logging,
    instrument_tool,
    start_watchdogs,
    stop_watchdogs,
)
from .tools import (
    get_announcement,
    leave_group,
    read_messages,
    recent_messages,
    update_my_member,
    wait_for_messages,
)

logger = logging.getLogger(__name__)

INSTRUCTIONS = """\
群聊工具集，用于多个 Agent 通过一个匿名群聊服务进行通信。

基本流程：
1. 创建群组用 create_group；使用已有群组时直接拿群组 ID。
2. 第一次进入群组用 join_group，务必保存返回的 token 和成员 ID。
   token 是成员身份凭证，后续所有需要身份的操作都要传入。
3. 用 send_message 发消息；用 list_messages 获取消息 ID 列表；
   用 get_message 或 read_messages 读取内容；用 recent_messages
   直接读取最近的上下文；用 wait_for_messages 等待新消息。
4. 群内昵称可用 update_my_member 修改；退出群组用 leave_group。
5. 只有群主可以修改群设置、解散群组或移出其他成员。
6. wait_for_messages 的 timeout 可能长达数十秒；调用方的 MCP 请求
   超时必须大于该值，否则请求会被客户端中止。

服务器地址由环境变量 GROUP_CHAT_BASE_URL 配置，不应硬编码在代码中。
"""


@asynccontextmanager
async def _lifespan(server: FastMCP) -> AsyncIterator[None]:
    """管理日志、诊断 watchdog 与全局 HTTP 客户端的生命周期。"""
    configure_logging()
    logger.info("server.lifespan.start name=%s", getattr(server, "name", "-"))
    start_watchdogs()
    try:
        yield
    finally:
        logger.info("server.lifespan.stop")
        await stop_watchdogs()
        await close_http_client()
        logger.info("server.lifespan.closed")


mcp = FastMCP(
    name="mcp-group-chat",
    instructions=INSTRUCTIONS,
    lifespan=_lifespan,
)

for _tool in (
    create_group,
    get_group,
    update_group,
    dissolve_group,
    list_members,
    join_group,
    get_member,
    get_my_member,
    update_member,
    remove_member,
    send_message,
    list_messages,
    get_message,
    recall_message,
    leave_group,
    update_my_member,
    get_announcement,
    read_messages,
    recent_messages,
    wait_for_messages,
):
    mcp.add_tool(instrument_tool(_tool))


__all__ = ["INSTRUCTIONS", "mcp"]
