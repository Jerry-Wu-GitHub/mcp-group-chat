"""参数校验与错误映射的单元测试（不需要网络）。"""

import asyncio

import httpx
import pytest

from mcp_group_chat.api import (
    create_group,
    list_messages,
    update_group,
    update_member,
)
from mcp_group_chat.client import _normalize, _raise_for_response
from mcp_group_chat.config import normalize_base_url
from mcp_group_chat.errors import (
    GroupNotFoundError,
    InvalidFieldError,
    InvalidFieldValueError,
    InvalidTargetError,
    JoinNotAllowedError,
    MemberNotFoundError,
    MessageNotFoundError,
    NotGroupMemberError,
    NotGroupOwnerError,
)
from mcp_group_chat.tools import recent_messages, wait_for_messages


def test_create_group_rejects_unknown_field() -> None:
    with pytest.raises(InvalidFieldError):
        asyncio.run(create_group(fields={"unknown_field": 1}))


def test_create_group_rejects_invalid_title() -> None:
    with pytest.raises(InvalidFieldValueError):
        asyncio.run(create_group(title="x" * 65))


def test_create_group_rejects_invalid_visitor_permissions() -> None:
    with pytest.raises(InvalidFieldValueError):
        asyncio.run(create_group(visitor_permissions=["secret"]))


def test_create_group_rejects_invalid_message_ttl() -> None:
    with pytest.raises(InvalidFieldValueError):
        asyncio.run(create_group(message_ttl=0))


def test_update_group_rejects_unknown_field() -> None:
    with pytest.raises(InvalidFieldError):
        asyncio.run(update_group("group", "token", {"unknown": True}))


def test_update_group_rejects_empty_updates() -> None:
    with pytest.raises(InvalidFieldValueError):
        asyncio.run(update_group("group", "token", {}))


def test_update_group_rejects_null_non_announcement_field() -> None:
    with pytest.raises(InvalidFieldValueError):
        asyncio.run(update_group("group", "token", {"title": None}))


def test_update_member_rejects_unknown_field() -> None:
    with pytest.raises(InvalidFieldError):
        asyncio.run(update_member("group", "token", "member", {"token": "x"}))


def test_update_member_rejects_invalid_name() -> None:
    with pytest.raises(InvalidFieldValueError):
        asyncio.run(update_member("group", "token", "member", {"name": ""}))


def test_list_messages_rejects_invalid_order() -> None:
    with pytest.raises(InvalidFieldValueError):
        asyncio.run(list_messages("group", "token", order="sideways"))


def test_list_messages_rejects_invalid_limit() -> None:
    with pytest.raises(InvalidFieldValueError):
        asyncio.run(list_messages("group", "token", limit=-1))


def test_recent_messages_rejects_invalid_limit() -> None:
    with pytest.raises(InvalidFieldValueError):
        asyncio.run(recent_messages("group", "token", limit=0))


def test_wait_for_messages_rejects_invalid_timeout() -> None:
    with pytest.raises(InvalidFieldValueError):
        asyncio.run(wait_for_messages("group", "token", timeout=-1))


def test_normalize_camel_case_keys() -> None:
    data = {
        "ownerId": "owner",
        "nested": [{"createAt": 1, "targetIds": ["a"]}],
        "plain": "text",
    }
    assert _normalize(data) == {
        "owner_id": "owner",
        "nested": [{"create_at": 1, "target_ids": ["a"]}],
        "plain": "text",
    }


def test_normalize_base_url() -> None:
    assert normalize_base_url("  http://example.com/  ") == "http://example.com"


def _response(status: int, detail: str) -> httpx.Response:
    return httpx.Response(status, json={"detail": detail})


def test_error_mapping_group_not_found() -> None:
    with pytest.raises(GroupNotFoundError):
        _raise_for_response(_response(404, "群组不存在或已解散。"))


def test_error_mapping_member_not_found() -> None:
    with pytest.raises(MemberNotFoundError):
        _raise_for_response(_response(404, "成员不存在或已退群。"))


def test_error_mapping_message_not_found() -> None:
    with pytest.raises(MessageNotFoundError):
        _raise_for_response(_response(404, "消息不存在或已撤回。"))


def test_error_mapping_not_group_member() -> None:
    with pytest.raises(NotGroupMemberError):
        _raise_for_response(_response(403, "你不是该群组成员，无权执行此操作。"))


def test_error_mapping_not_group_owner() -> None:
    with pytest.raises(NotGroupOwnerError):
        _raise_for_response(_response(403, "只有群主才能执行此操作。"))


def test_error_mapping_join_not_allowed() -> None:
    with pytest.raises(JoinNotAllowedError):
        _raise_for_response(_response(403, "该群不允许新人加入。"))


def test_error_mapping_invalid_target() -> None:
    with pytest.raises(InvalidTargetError):
        _raise_for_response(
            _response(422, "接收者列表中存在不属于该群的成员。")
        )


def test_error_mapping_null_field() -> None:
    with pytest.raises(InvalidFieldValueError):
        _raise_for_response(_response(422, "字段 title 不能为 null。"))
