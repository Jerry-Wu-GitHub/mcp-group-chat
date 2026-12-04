"""群聊基础工具函数。

本模块中的每个异步函数都直接对应群聊服务的一个后端 API，并负责
参数校验、异常转换与响应解析。所有函数都可以被 MCP 客户端直接调用。
"""

from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

from .client import request, request_with_meta
from .common import get_api_prefix
from .constants import (
    DEFAULT_GROUP_LIFETIME,
    DEFAULT_GROUP_TITLE,
    DEFAULT_MEMBER_PAGE_SIZE,
    DEFAULT_MESSAGE_TTL,
    GROUP_CREATE_FIELDS,
    GROUP_UPDATE_FIELDS,
    MAX_GROUP_ANNOUNCEMENT_LENGTH,
    MAX_GROUP_TIMESTAMP_SECONDS,
    MAX_GROUP_TITLE_LENGTH,
    MAX_MEMBER_NAME_LENGTH,
    MAX_MEMBER_PAGE_COUNT,
    MEMBER_UPDATE_FIELDS,
    MESSAGE_ORDER_VALUES,
    MIN_MEMBER_NAME_LENGTH,
    VISITOR_PERMISSION_VALUES,
)
from .errors import (
    InvalidFieldError,
    InvalidFieldValueError,
)


def _quote(value: str) -> str:
    """对路径参数进行 URL 编码。"""
    return quote(str(value), safe="")


def _groups_path() -> str:
    """拼接群组集合的接口路径。"""
    return f"{get_api_prefix()}/groups"


def _group_path(group_id: str, suffix: str = "") -> str:
    """拼接单个群组相关的接口路径。"""
    return f"{_groups_path()}/{_quote(group_id)}{suffix}"


def _reject_unknown_fields(
    fields: Mapping[str, Any],
    allowed: frozenset[str],
) -> None:
    """拒绝不在白名单中的字段名。

    Args:
        fields: 待校验的字段映射。
        allowed: 允许出现的字段名集合。

    Raises:
        InvalidFieldError: 存在未知字段时抛出。
    """
    unknown = sorted(set(fields) - allowed)
    if unknown:
        raise InvalidFieldError(
            f"字段名不存在：{', '.join(unknown)}。"
            f"可用字段：{', '.join(sorted(allowed))}。"
        )


def _validate_number(
    value: Any,
    field_name: str,
    *,
    maximum: float | None = None,
    allow_zero: bool = False,
) -> None:
    """校验数值字段的取值范围。

    Args:
        value: 待校验的值。
        field_name: 字段名，用于错误信息。
        maximum: 允许的最大值；``None`` 表示不限制。
        allow_zero: 是否允许等于 0。

    Raises:
        InvalidFieldValueError: 值不是数字或超出范围时抛出。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidFieldValueError(f"字段 {field_name} 必须是数字。")
    if value < 0 or (value == 0 and not allow_zero):
        operator = "大于等于 0" if allow_zero else "大于 0"
        raise InvalidFieldValueError(f"字段 {field_name} 必须{operator}。")
    if maximum is not None and value > maximum:
        raise InvalidFieldValueError(
            f"字段 {field_name} 不能大于 {maximum:g}。"
        )


def _validate_member_name(name: Any) -> None:
    """校验成员昵称。

    Args:
        name: 待校验的昵称。

    Raises:
        InvalidFieldValueError: 昵称不是字符串或长度不合法时抛出。
    """
    if not isinstance(name, str):
        raise InvalidFieldValueError("字段 name 必须是字符串。")
    if not (MIN_MEMBER_NAME_LENGTH <= len(name) <= MAX_MEMBER_NAME_LENGTH):
        raise InvalidFieldValueError(
            "字段 name 的长度必须在 "
            f"{MIN_MEMBER_NAME_LENGTH} 到 {MAX_MEMBER_NAME_LENGTH} 个字符之间。"
        )


def _validate_group_fields(fields: Mapping[str, Any]) -> None:
    """校验群组字段的取值。

    Args:
        fields: 待校验的群组字段映射。

    Raises:
        InvalidFieldValueError: 任一字段值不合法时抛出。
    """
    for field_name, value in fields.items():
        if field_name == "title":
            if not isinstance(value, str):
                raise InvalidFieldValueError("字段 title 必须是字符串。")
            if len(value) > MAX_GROUP_TITLE_LENGTH:
                raise InvalidFieldValueError(
                    f"字段 title 的长度不能超过 {MAX_GROUP_TITLE_LENGTH} 个字符。"
                )
        elif field_name == "visitor_permissions":
            if not isinstance(value, (list, tuple, set)):
                raise InvalidFieldValueError(
                    "字段 visitor_permissions 必须是字符串列表。"
                )
            invalid = [
                item for item in value if item not in VISITOR_PERMISSION_VALUES
            ]
            if invalid:
                raise InvalidFieldValueError(
                    "字段 visitor_permissions 只能包含 "
                    f"{', '.join(sorted(VISITOR_PERMISSION_VALUES))}。"
                )
        elif field_name in {"allow_join", "history_visible"}:
            if not isinstance(value, bool):
                raise InvalidFieldValueError(f"字段 {field_name} 必须是布尔值。")
        elif field_name in {"message_ttl", "lifetime"}:
            _validate_number(
                value,
                field_name,
                maximum=MAX_GROUP_TIMESTAMP_SECONDS,
            )
        elif field_name == "announcement":
            if value is None:
                continue
            if not isinstance(value, str):
                raise InvalidFieldValueError("字段 announcement 必须是字符串或 null。")
            if len(value) > MAX_GROUP_ANNOUNCEMENT_LENGTH:
                raise InvalidFieldValueError(
                    "字段 announcement 的长度不能超过 "
                    f"{MAX_GROUP_ANNOUNCEMENT_LENGTH} 个字符。"
                )
        elif field_name == "owner_id":
            if not isinstance(value, str) or not value:
                raise InvalidFieldValueError("字段 owner_id 必须是非空字符串。")


def _validate_timestamp(value: Any, field_name: str) -> None:
    """校验时间戳类查询参数。

    Args:
        value: 待校验的值。
        field_name: 字段名。

    Raises:
        InvalidFieldValueError: 值不是数字时抛出。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidFieldValueError(f"参数 {field_name} 必须是数字时间戳。")


async def create_group(
    title: str = DEFAULT_GROUP_TITLE,
    visitor_permissions: list[str] | None = None,
    allow_join: bool = True,
    history_visible: bool = False,
    message_ttl: float = DEFAULT_MESSAGE_TTL,
    announcement: str | None = None,
    lifetime: float = DEFAULT_GROUP_LIFETIME,
    fields: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """创建群组。

    新群组默认没有群主，第一位加入的成员会自动成为群主。创建后通常
    应立即调用 join_group，并妥善保存返回的 token 与成员 ID。

    Args:
        title: 群名，最长 64 个字符。
        visitor_permissions: 未入群访客凭群 ID 可见的字段，可选值为
            "title" 与 "member_count"。
        allow_join: 是否允许新成员加入，默认 True。
        history_visible: 新成员是否可以查看入群前的历史消息，默认 False。
        message_ttl: 消息保留时间，单位秒，取值范围 (0, 604800]。
        announcement: 群公告，最长 1024 个字符。
        lifetime: 群组无活动自动解散时间，单位秒，取值范围 (0, 604800]。
        fields: 可选的额外群组字段字典，键名必须属于上述字段；与显式
            参数重复时以字典中的值为准。

    Returns:
        创建后的群组信息。

    Raises:
        InvalidFieldError: fields 中存在不存在的字段名。
        InvalidFieldValueError: 任一字段值不合法。
    """
    payload: dict[str, Any] = {
        "title": title,
        "visitor_permissions": list(visitor_permissions or []),
        "allow_join": allow_join,
        "history_visible": history_visible,
        "message_ttl": message_ttl,
        "announcement": announcement,
        "lifetime": lifetime,
    }
    if fields:
        payload.update(fields)

    _reject_unknown_fields(payload, GROUP_CREATE_FIELDS)
    _validate_group_fields(payload)
    return await request("POST", _groups_path(), json_body=payload)


async def get_group(
    group_id: str,
    token: str | None = None,
) -> dict[str, Any]:
    """查看群组信息。

    群成员会得到群组的全部字段；未入群或 token 无效时只能得到访客
    可见的公开字段。

    Args:
        group_id: 群组 ID。
        token: 成员身份令牌，可选。

    Returns:
        有权限查看的群组信息。

    Raises:
        GroupNotFoundError: 群组不存在或已解散。
    """
    return await request("GET", _group_path(group_id), token=token)


async def update_group(
    group_id: str,
    token: str,
    updates: Mapping[str, Any],
) -> dict[str, Any]:
    """修改群组信息。

    只有群主可以操作。只提交需要修改的字段；把 announcement 设为
    null 表示清空群公告。

    Args:
        group_id: 群组 ID。
        token: 群主身份令牌。
        updates: 字段名到新值的映射。可用字段：title、owner_id、
            visitor_permissions、allow_join、history_visible、
            message_ttl、announcement、lifetime。

    Returns:
        修改后的群组信息。

    Raises:
        GroupNotFoundError: 群组不存在。
        NotGroupOwnerError: 不是群主。
        InvalidFieldError: 字段名不存在。
        InvalidFieldValueError: 字段值不合法。
    """
    if not updates:
        raise InvalidFieldValueError("至少需要提供一个要修改的字段。")

    _reject_unknown_fields(updates, GROUP_UPDATE_FIELDS)
    _validate_group_fields(updates)
    return await request(
        "PATCH",
        _group_path(group_id),
        token=token,
        json_body=dict(updates),
    )


async def dissolve_group(group_id: str, token: str) -> None:
    """解散群组。

    只有群主可以操作，解散后群内成员与消息会一并删除。

    Args:
        group_id: 群组 ID。
        token: 群主身份令牌。

    Raises:
        GroupNotFoundError: 群组不存在。
        NotGroupOwnerError: 不是群主。
    """
    await request("DELETE", _group_path(group_id), token=token)


async def list_members(group_id: str, token: str) -> list[dict[str, Any]]:
    """查看群组内的所有成员。

    会自动翻页，返回成员 ID 与昵称的完整列表。

    Args:
        group_id: 群组 ID。
        token: 成员身份令牌。

    Returns:
        成员列表，每项包含 id 与 name。

    Raises:
        GroupNotFoundError: 群组不存在。
        NotGroupMemberError: 本人不在群内。
    """
    members: list[dict[str, Any]] = []
    page = 1

    while page <= MAX_MEMBER_PAGE_COUNT:
        data, meta = await request_with_meta(
            "GET",
            _group_path(group_id, "/members"),
            token=token,
            params={"page": page, "page_size": DEFAULT_MEMBER_PAGE_SIZE},
        )
        rows = data or []
        for row in rows:
            if isinstance(row, dict):
                member_id = row.get("id")
                name = row.get("name")
            elif isinstance(row, (list, tuple)) and len(row) >= 2:
                member_id, name = row[0], row[1]
            else:
                continue
            members.append({"id": member_id, "name": name})

        total = meta.get("total") if isinstance(meta, dict) else None
        if not rows:
            break
        if isinstance(total, int) and len(members) >= total:
            break
        if len(rows) < DEFAULT_MEMBER_PAGE_SIZE:
            break
        page += 1

    return members


async def join_group(
    group_id: str,
    name: str | None = None,
) -> dict[str, Any]:
    """加入群组。

    如果群组还没有群主，本次入群的成员会自动成为群主。返回的 token
    是该成员在群内的唯一身份凭证，后续所有需要身份的操作都要传入。

    Args:
        group_id: 群组 ID。
        name: 群内昵称，长度 1 到 16 个字符；省略时由服务端自动生成。

    Returns:
        成员信息，包含昵称、成员 ID、token、所属群组 ID 与入群时间戳。

    Raises:
        GroupNotFoundError: 群组不存在。
        JoinNotAllowedError: 该群不允许新人加入。
        InvalidFieldValueError: 昵称不合法。
    """
    if name is not None:
        _validate_member_name(name)

    payload: dict[str, Any] = {}
    if name is not None:
        payload["name"] = name
    return await request(
        "POST",
        _group_path(group_id, "/members"),
        json_body=payload,
    )


async def get_member(
    group_id: str,
    token: str,
    member_id: str,
) -> dict[str, Any]:
    """查看指定成员的信息。

    查看自己时会返回包含 token 的完整信息；查看其他成员时不包含 token。

    Args:
        group_id: 群组 ID。
        token: 本人身份令牌。
        member_id: 要查看的成员 ID。

    Returns:
        成员信息，包含昵称、成员 ID 与入群时间戳。

    Raises:
        GroupNotFoundError: 群组不存在。
        NotGroupMemberError: 本人不在群内。
        MemberNotFoundError: 目标成员不存在。
    """
    return await request(
        "GET",
        _group_path(group_id, f"/members/{_quote(member_id)}"),
        token=token,
    )


async def get_my_member(group_id: str, token: str) -> dict[str, Any]:
    """查看自己在群内的成员信息。

    Args:
        group_id: 群组 ID。
        token: 本人身份令牌。

    Returns:
        自己的成员信息，包含昵称、成员 ID、token 与入群时间戳。

    Raises:
        GroupNotFoundError: 群组不存在。
        NotGroupMemberError: 本人不在群内。
    """
    return await request(
        "GET",
        _group_path(group_id, "/members/me"),
        token=token,
    )


async def update_member(
    group_id: str,
    token: str,
    member_id: str,
    updates: Mapping[str, Any],
) -> dict[str, Any]:
    """修改群成员信息。

    目前后端仅支持修改昵称，且只有本人可以修改自己的信息。

    Args:
        group_id: 群组 ID。
        token: 本人身份令牌。
        member_id: 要修改的成员 ID。
        updates: 字段名到新值的映射，目前仅支持 {"name": "新昵称"}。

    Returns:
        修改后的成员信息。

    Raises:
        GroupNotFoundError: 群组不存在。
        NotGroupMemberError: 本人不在群内。
        NotSelfError: 试图修改其他成员。
        InvalidFieldError: 字段名不存在。
        InvalidFieldValueError: 字段值不合法。
    """
    if not updates:
        raise InvalidFieldValueError("至少需要提供一个要修改的字段。")

    _reject_unknown_fields(updates, MEMBER_UPDATE_FIELDS)
    if "name" in updates:
        _validate_member_name(updates["name"])

    return await request(
        "PATCH",
        _group_path(group_id, f"/members/{_quote(member_id)}"),
        token=token,
        json_body=dict(updates),
    )


async def remove_member(
    group_id: str,
    token: str,
    member_id: str,
) -> None:
    """将成员移出群组。

    本人可以移出自己（即退出群组）；群主可以移出其他成员。群主退群
    时群主权限会转移给剩余成员，若群内再无成员则群组自动解散。

    Args:
        group_id: 群组 ID。
        token: 本人身份令牌。
        member_id: 要移出的成员 ID。

    Raises:
        GroupNotFoundError: 群组不存在。
        MemberNotFoundError: 目标成员不在群内。
        PermissionDeniedError: 权限不足。
    """
    await request(
        "DELETE",
        _group_path(group_id, f"/members/{_quote(member_id)}"),
        token=token,
    )


async def send_message(
    group_id: str,
    token: str,
    text: str,
    target_ids: Sequence[str] | None = None,
) -> dict[str, Any]:
    """发送消息。

    Args:
        group_id: 群组 ID。
        token: 发送者身份令牌。
        text: 消息内容。
        target_ids: 接收者成员 ID 列表；省略或为 null 时所有成员可见。

    Returns:
        消息信息，包含消息 ID、发送者 ID、接收者 ID 列表、内容与发送时间。

    Raises:
        GroupNotFoundError: 群组不存在。
        AuthenticationError: 身份验证失败。
        NotGroupMemberError: 本人不在群内。
        InvalidTargetError: 接收者 ID 不在群内。
    """
    if not isinstance(text, str):
        raise InvalidFieldValueError("消息内容 text 必须是字符串。")

    payload: dict[str, Any] = {"text": text, "target_ids": None}
    if target_ids is not None:
        if isinstance(target_ids, (str, bytes)) or not isinstance(
            target_ids, Sequence
        ):
            raise InvalidFieldValueError("参数 target_ids 必须是字符串列表。")
        if any(not isinstance(item, str) or not item for item in target_ids):
            raise InvalidFieldValueError(
                "参数 target_ids 只能包含非空字符串。"
            )
        payload["target_ids"] = list(target_ids)

    return await request(
        "POST",
        _group_path(group_id, "/messages"),
        token=token,
        json_body=payload,
    )


async def list_messages(
    group_id: str,
    token: str,
    sender_id: str | None = None,
    start: float | None = None,
    end: float | None = None,
    order: str = "asc",
    descending: bool | None = None,
    limit: int | None = None,
    before: float | None = None,
    after: float | None = None,
) -> list[str]:
    """查看当前成员可见的消息 ID 列表。

    新入群的成员默认只能看到入群之后的消息，是否可见历史消息由群组
    的 history_visible 设置决定。

    Args:
        group_id: 群组 ID。
        token: 本人身份令牌。
        sender_id: 只查看指定发送者的消息。
        start: 起始时间戳（含），单位秒。
        end: 结束时间戳（含），单位秒。
        order: 排序规则，支持 asc/ascending/oldest/time 与
            desc/descending/newest/reverse。
        descending: 是否按时间倒序；提供时优先于 order。
        limit: 最多返回的消息数量，0 表示不返回。
        before: 只查看早于该时间戳的消息。
        after: 只查看晚于该时间戳的消息。

    Returns:
        消息 ID 列表。

    Raises:
        GroupNotFoundError: 群组不存在。
        AuthenticationError: 身份验证失败。
        NotGroupMemberError: 本人不在群内。
        InvalidFieldValueError: 查询参数不合法。
    """
    normalized_order = (order or "asc").strip().lower()
    if normalized_order not in MESSAGE_ORDER_VALUES:
        raise InvalidFieldValueError(
            "参数 order 不合法，可选值："
            f"{', '.join(sorted(MESSAGE_ORDER_VALUES))}。"
        )

    if descending is not None and not isinstance(descending, bool):
        raise InvalidFieldValueError("参数 descending 必须是布尔值。")

    if limit is not None and (
        isinstance(limit, bool) or not isinstance(limit, int) or limit < 0
    ):
        raise InvalidFieldValueError(
            "参数 limit 必须是大于等于 0 的整数。"
        )

    for field_name, value in {
        "start": start,
        "end": end,
        "before": before,
        "after": after,
    }.items():
        if value is not None:
            _validate_timestamp(value, field_name)

    data = await request(
        "GET",
        _group_path(group_id, "/messages"),
        token=token,
        params={
            "sender_id": sender_id,
            "start": start,
            "end": end,
            "order": normalized_order,
            "descending": descending,
            "limit": limit,
            "before": before,
            "after": after,
        },
    )
    return list(data or [])


async def get_message(
    group_id: str,
    token: str,
    message_id: str,
) -> dict[str, Any]:
    """查看单条消息内容。

    自己发出的消息会包含接收者 ID 列表；他人发出的消息只包含发送者
    ID、内容与发送时间。定向消息仅对接收者可见。

    Args:
        group_id: 群组 ID。
        token: 本人身份令牌。
        message_id: 消息 ID。

    Returns:
        消息信息。

    Raises:
        GroupNotFoundError: 群组不存在。
        AuthenticationError: 身份验证失败。
        NotGroupMemberError: 本人不在群内。
        MessageNotFoundError: 消息不存在或已被撤回/清理。
        PermissionDeniedError: 无权查看该消息。
    """
    return await request(
        "GET",
        _group_path(group_id, f"/messages/{_quote(message_id)}"),
        token=token,
    )


async def recall_message(
    group_id: str,
    token: str,
    message_id: str,
) -> None:
    """撤回消息。

    只有消息发送者本人可以撤回。

    Args:
        group_id: 群组 ID。
        token: 发送者身份令牌。
        message_id: 要撤回的消息 ID。

    Raises:
        GroupNotFoundError: 群组不存在。
        AuthenticationError: 身份验证失败。
        MessageNotFoundError: 消息不存在或已被撤回。
        PermissionDeniedError: 不是本人发出的消息。
    """
    await request(
        "DELETE",
        _group_path(group_id, f"/messages/{_quote(message_id)}"),
        token=token,
    )


__all__ = [
    "create_group",
    "dissolve_group",
    "get_group",
    "get_member",
    "get_message",
    "get_my_member",
    "join_group",
    "list_members",
    "list_messages",
    "recall_message",
    "remove_member",
    "send_message",
    "update_group",
    "update_member",
]
