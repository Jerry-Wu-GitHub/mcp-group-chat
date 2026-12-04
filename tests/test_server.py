"""MCP 服务器注册信息的单元测试。"""

import asyncio

from mcp_group_chat.server import mcp

EXPECTED_TOOLS = {
    "create_group",
    "get_group",
    "update_group",
    "dissolve_group",
    "list_members",
    "join_group",
    "get_member",
    "get_my_member",
    "update_member",
    "remove_member",
    "send_message",
    "list_messages",
    "get_message",
    "recall_message",
    "leave_group",
    "update_my_member",
    "get_announcement",
    "read_messages",
    "recent_messages",
    "wait_for_messages",
}


def test_expected_tools_are_registered() -> None:
    tools = asyncio.run(mcp.list_tools())
    names = {tool.name for tool in tools}
    assert EXPECTED_TOOLS <= names


def test_tools_have_descriptions() -> None:
    tools = asyncio.run(mcp.list_tools())
    assert all(tool.description for tool in tools)


def test_wrapped_wait_tool_keeps_arguments() -> None:
    tools = asyncio.run(mcp.list_tools())
    tool = next(item for item in tools if item.name == "wait_for_messages")
    properties = tool.inputSchema["properties"]
    assert {"group_id", "token", "after", "timeout", "interval", "limit"} <= set(
        properties
    )
