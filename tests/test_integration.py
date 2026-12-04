"""针对真实 group-chat 服务的集成测试。

默认跳过。显式开启方式：

    GROUP_CHAT_RUN_INTEGRATION=1 GROUP_CHAT_BASE_URL=http://127.0.0.1:8080 pytest
"""

import asyncio
import os

import pytest

from mcp_group_chat.api import (
    create_group,
    dissolve_group,
    get_member,
    get_message,
    get_my_member,
    join_group,
    list_members,
    list_messages,
    recall_message,
    send_message,
    update_group,
    update_member,
)
from mcp_group_chat.common import close_http_client
from mcp_group_chat.config import get_config
from mcp_group_chat.errors import GroupChatError, MessageNotFoundError
from mcp_group_chat.tools import (
    get_announcement,
    leave_group,
    recent_messages,
    wait_for_messages,
)


def _integration_enabled() -> bool:
    return (
        os.getenv("GROUP_CHAT_RUN_INTEGRATION") == "1"
        and bool(get_config().base_url)
    )


pytestmark = pytest.mark.skipif(
    not _integration_enabled(),
    reason="需要设置 GROUP_CHAT_RUN_INTEGRATION=1 与 GROUP_CHAT_BASE_URL",
)


async def _run_flow() -> None:
    group = await create_group(
        title="MCP 集成测试群",
        announcement="初始公告",
    )
    group_id = group["id"]
    owner = await join_group(group_id, "群主")
    token = owner["token"]

    try:
        assert group["announcement"] == "初始公告"

        member = await join_group(group_id, "成员二")
        member_token = member["token"]

        members = await list_members(group_id, token)
        assert {item["id"] for item in members} == {owner["id"], member["id"]}
        assert {item["name"] for item in members} == {"群主", "成员二"}

        me = await get_my_member(group_id, member_token)
        assert me["id"] == member["id"]
        assert me["token"] == member_token

        public_view = await get_member(group_id, token, member["id"])
        assert public_view["id"] == member["id"]
        assert "token" not in public_view

        renamed = await update_member(
            group_id,
            member_token,
            member["id"],
            {"name": "成员二号"},
        )
        assert renamed["name"] == "成员二号"

        announcement = await get_announcement(group_id, token)
        assert announcement == "初始公告"

        message = await send_message(
            group_id,
            token,
            "你好",
            target_ids=[member["id"]],
        )
        assert message["text"] == "你好"

        message_ids = await list_messages(group_id, token)
        assert message["id"] in message_ids

        sender_view = await get_message(group_id, token, message["id"])
        assert sender_view["target_ids"] == [member["id"]]

        receiver_view = await get_message(group_id, member_token, message["id"])
        assert receiver_view["text"] == "你好"
        assert "target_ids" not in receiver_view

        recent = await recent_messages(
            group_id,
            token,
            limit=10,
            oldest_first=True,
        )
        assert any(item["id"] == message["id"] for item in recent)

        assert await wait_for_messages(group_id, token, timeout=0) == []

        await recall_message(group_id, token, message["id"])
        with pytest.raises(MessageNotFoundError):
            await get_message(group_id, token, message["id"])

        await leave_group(group_id, member_token)
        remaining = await list_members(group_id, token)
        assert [item["id"] for item in remaining] == [owner["id"]]

        updated_group = await update_group(
            group_id,
            token,
            {"title": "改名后的测试群"},
        )
        assert updated_group["title"] == "改名后的测试群"
    finally:
        try:
            await dissolve_group(group_id, token)
        except GroupChatError:
            pass
        await close_http_client()


def test_group_chat_flow() -> None:
    asyncio.run(_run_flow())
