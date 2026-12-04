"""面向 AI Agent 的便捷工具函数。

这些函数在基础 API 之上组合出更符合对话场景的操作，例如退出群组、
修改自己的昵称、读取消息内容、等待新消息等。
"""

import asyncio
import logging
import math
import threading
import time
from collections.abc import Mapping, Sequence
from typing import Any

from .api import (
    get_group,
    get_message,
    get_my_member,
    list_messages,
    remove_member,
    update_member,
)
from .config import get_config
from .constants import (
    DEFAULT_RECENT_MESSAGE_LIMIT,
    DEFAULT_WAIT_INTERVAL,
    DEFAULT_WAIT_LIMIT,
    DEFAULT_WAIT_TIMEOUT,
    MAX_WAIT_TIMEOUT,
)
from .errors import GroupChatConnectionError, InvalidFieldValueError
from .logging_setup import operation

logger = logging.getLogger(__name__)

_INITIAL_CURSOR_TIMEOUT = 10.0
_MIN_POLL_TIMEOUT = 1.0
_MAX_WAIT_CONNECTION_FAILURES = 3

_WAIT_STATE_LOCK = threading.Lock()
_wait_cursors: dict[tuple[str, str, str], float] = {}
_self_member_ids: dict[tuple[str, str, str], str] = {}


def _wait_state_key(group_id: str, token: str) -> tuple[str, str, str]:
    """生成等待状态的内存键，避免不同服务器或群组互相影响。"""
    return (get_config().base_url, group_id, token)


def _read_wait_cursor(key: tuple[str, str, str]) -> float | None:
    with _WAIT_STATE_LOCK:
        return _wait_cursors.get(key)


def _write_wait_cursor(
    key: tuple[str, str, str],
    cursor: float,
) -> None:
    with _WAIT_STATE_LOCK:
        current = _wait_cursors.get(key)
        if current is None or cursor >= current:
            _wait_cursors[key] = cursor


def _set_wait_cursor(
    key: tuple[str, str, str],
    cursor: float,
) -> None:
    with _WAIT_STATE_LOCK:
        _wait_cursors[key] = cursor


def _clear_wait_state(key: tuple[str, str, str]) -> None:
    with _WAIT_STATE_LOCK:
        _wait_cursors.pop(key, None)
        _self_member_ids.pop(key, None)


async def _self_member_id(
    key: tuple[str, str, str],
    group_id: str,
    token: str,
) -> str:
    """获取并缓存当前 token 对应的成员 ID。"""
    with _WAIT_STATE_LOCK:
        cached = _self_member_ids.get(key)
    if cached is not None:
        return cached

    me = await get_my_member(group_id, token)
    member_id = me.get("id") if isinstance(me, Mapping) else None
    if not isinstance(member_id, str) or not member_id:
        raise InvalidFieldValueError("无法获取自己的成员 ID。")
    with _WAIT_STATE_LOCK:
        _self_member_ids[key] = member_id
    return member_id


def _max_create_at(
    messages: Sequence[Mapping[str, Any]],
) -> float | None:
    values: list[float] = []
    for message in messages:
        value = message.get("create_at")
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
        ):
            values.append(float(value))
    return max(values) if values else None


async def leave_group(group_id: str, token: str) -> None:
    """退出群组。

    先查询自己的成员信息，再把自己移出群组。群主退群时群主权限会
    自动转移给剩余成员；如果群内再无成员，群组会自动解散。

    Args:
        group_id: 群组 ID。
        token: 本人身份令牌。

    Raises:
        GroupNotFoundError: 群组不存在。
        NotGroupMemberError: 本人不在群内。
    """
    me = await get_my_member(group_id, token)
    member_id = me.get("id")
    if not member_id:
        raise InvalidFieldValueError("无法获取自己的成员 ID。")
    await remove_member(group_id, token, member_id)
    _clear_wait_state(_wait_state_key(group_id, token))


async def update_my_member(
    group_id: str,
    token: str,
    updates: Mapping[str, Any],
) -> dict[str, Any]:
    """修改自己的群成员信息。

    目前仅支持修改昵称，例如传入 {"name": "新昵称"}。

    Args:
        group_id: 群组 ID。
        token: 本人身份令牌。
        updates: 字段名到新值的映射，目前仅支持 name。

    Returns:
        修改后的成员信息。

    Raises:
        GroupNotFoundError: 群组不存在。
        NotGroupMemberError: 本人不在群内。
        InvalidFieldError: 字段名不存在。
        InvalidFieldValueError: 字段值不合法。
    """
    me = await get_my_member(group_id, token)
    member_id = me.get("id")
    if not member_id:
        raise InvalidFieldValueError("无法获取自己的成员 ID。")
    return await update_member(group_id, token, member_id, updates)


async def get_announcement(group_id: str, token: str) -> str | None:
    """查看群公告。

    Args:
        group_id: 群组 ID。
        token: 本人身份令牌。

    Returns:
        群公告文本；公告为空或当前身份看不到公告时返回 None。

    Raises:
        GroupNotFoundError: 群组不存在。
    """
    group = await get_group(group_id, token)
    announcement = group.get("announcement") if isinstance(group, dict) else None
    return announcement if isinstance(announcement, str) else None


async def read_messages(
    group_id: str,
    token: str,
    message_ids: Sequence[str],
) -> list[dict[str, Any]]:
    """批量读取消息内容。

    按传入顺序返回每条消息的详细信息。若其中任意一条消息不存在或
    无权查看，则整体调用失败。

    Args:
        group_id: 群组 ID。
        token: 本人身份令牌。
        message_ids: 要读取的消息 ID 列表。

    Returns:
        消息信息列表，顺序与 message_ids 一致。

    Raises:
        GroupNotFoundError: 群组不存在。
        AuthenticationError: 身份验证失败。
        NotGroupMemberError: 本人不在群内。
        MessageNotFoundError: 消息不存在或已被撤回/清理。
        PermissionDeniedError: 无权查看某条消息。
    """
    if not message_ids:
        return []
    results = await asyncio.gather(
        *(
            get_message(group_id, token, message_id)
            for message_id in message_ids
        )
    )
    return list(results)


async def recent_messages(
    group_id: str,
    token: str,
    limit: int = DEFAULT_RECENT_MESSAGE_LIMIT,
    oldest_first: bool = False,
) -> list[dict[str, Any]]:
    """读取最近的消息内容。

    先查询最新的消息 ID 列表，再批量读取消息内容。默认按从新到旧
    返回；设置 oldest_first 后可改为按时间从旧到新返回，便于直接
    作为对话上下文。

    Args:
        group_id: 群组 ID。
        token: 本人身份令牌。
        limit: 最多读取的消息数量。
        oldest_first: 是否按时间正序返回。

    Returns:
        消息信息列表。

    Raises:
        GroupNotFoundError: 群组不存在。
        AuthenticationError: 身份验证失败。
        NotGroupMemberError: 本人不在群内。
        InvalidFieldValueError: limit 不合法。
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise InvalidFieldValueError("参数 limit 必须是大于 0 的整数。")

    message_ids = await list_messages(
        group_id,
        token,
        descending=True,
        limit=limit,
    )
    if oldest_first:
        message_ids = list(reversed(message_ids))
    return await read_messages(group_id, token, message_ids)


async def wait_for_messages(
    group_id: str,
    token: str,
    after: float | None = None,
    timeout: float = DEFAULT_WAIT_TIMEOUT,
    interval: float = DEFAULT_WAIT_INTERVAL,
    limit: int = DEFAULT_WAIT_LIMIT,
) -> list[dict[str, Any]]:
    """等待并读取新消息。

    适合多个 Agent 之间进行实时通信。调用会阻塞到出现新消息或超时：
    出现新消息时返回其内容，超时仍未出现则返回空列表。

    如果一次返回的消息达到 limit 条，可能还有更多新消息，可在下次
    调用时把 after 设为最后一条消息的 create_at 继续读取。

    Args:
        group_id: 群组 ID。
        token: 本人身份令牌。
        after: 只接收晚于该时间戳的消息。省略时优先使用该 token 上次
            ``wait_for_messages`` 推进到的内存游标；没有记录时（例如进程
            刚启动）才从当前最新消息之后开始。内存游标在服务重启后丢失。
        timeout: 最长等待秒数，范围 [0, 300]，0 表示只检查一次。
            调用方（MCP 客户端）的请求超时时间必须大于此值，否则请求
            会在客户端一侧被中止；OpenCode 默认约 60 秒，需要调大。
        interval: 轮询间隔秒数，必须大于 0。
        limit: 单次最多返回的消息数量。

    Returns:
        新消息信息列表，按时间从旧到新排列；超时无消息时为空列表。
        自己发送的消息会被过滤，不会出现在返回值中。

    Raises:
        GroupNotFoundError: 群组不存在。
        AuthenticationError: 身份验证失败。
        NotGroupMemberError: 本人不在群内。
        InvalidFieldValueError: 参数不合法。
    """
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise InvalidFieldValueError("参数 timeout 必须是数字。")
    if not math.isfinite(float(timeout)):
        raise InvalidFieldValueError("参数 timeout 必须是有限数字。")
    if timeout < 0 or timeout > MAX_WAIT_TIMEOUT:
        raise InvalidFieldValueError(
            f"参数 timeout 必须在 0 到 {MAX_WAIT_TIMEOUT:g} 秒之间。"
        )
    if isinstance(interval, bool) or not isinstance(interval, (int, float)):
        raise InvalidFieldValueError("参数 interval 必须是数字。")
    if not math.isfinite(float(interval)):
        raise InvalidFieldValueError("参数 interval 必须是有限数字。")
    if interval <= 0:
        raise InvalidFieldValueError("参数 interval 必须大于 0。")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise InvalidFieldValueError("参数 limit 必须是大于 0 的整数。")
    if after is not None and (
        isinstance(after, bool)
        or not isinstance(after, (int, float))
        or not math.isfinite(float(after))
    ):
        raise InvalidFieldValueError("参数 after 必须是有限数字时间戳。")

    started = time.monotonic()
    async with operation(
        "wait",
        group_id=group_id,
        timeout=float(timeout),
        interval=float(interval),
        after=after,
        limit=limit,
    ) as state:
        try:
            return await _wait_for_messages(
                group_id,
                token,
                float(after) if after is not None else None,
                float(timeout),
                float(interval),
                limit,
                state,
            )
        except asyncio.CancelledError:
            state["phase"] = "cancelled"
            state["result"] = "cancelled"
            logger.warning(
                "wait.cancelled group=%s elapsed=%.3fs",
                group_id,
                time.monotonic() - started,
            )
            raise


async def _wait_for_messages(
    group_id: str,
    token: str,
    after: float | None,
    timeout: float,
    interval: float,
    limit: int,
    state: dict[str, Any],
) -> list[dict[str, Any]]:
    """实现 :func:`wait_for_messages` 的轮询逻辑。"""
    key = _wait_state_key(group_id, token)
    self_id = await _self_member_id(key, group_id, token)
    cursor = after
    state["phase"] = "initial_cursor"
    if cursor is None:
        stored_cursor = _read_wait_cursor(key)
        if stored_cursor is not None:
            cursor = stored_cursor
            logger.debug(
                "wait.cursor.stored group=%s cursor=%.3f",
                group_id,
                cursor,
            )
        else:
            logger.debug(
                "wait.cursor.start group=%s timeout=%.3fs",
                group_id,
                timeout,
            )
            try:
                latest_ids = await asyncio.wait_for(
                    list_messages(
                        group_id,
                        token,
                        descending=True,
                        limit=1,
                    ),
                    timeout=_INITIAL_CURSOR_TIMEOUT,
                )
                if latest_ids:
                    latest = await asyncio.wait_for(
                        get_message(group_id, token, latest_ids[0]),
                        timeout=_INITIAL_CURSOR_TIMEOUT,
                    )
                    create_at = latest.get("create_at")
                    if (
                        isinstance(create_at, (int, float))
                        and not isinstance(create_at, bool)
                        and math.isfinite(float(create_at))
                    ):
                        cursor = float(create_at)
                if cursor is None:
                    cursor = time.time()
                _set_wait_cursor(key, cursor)
                logger.debug(
                    "wait.cursor.done group=%s latest_ids=%s cursor=%.3f",
                    group_id,
                    len(latest_ids),
                    cursor,
                )
            except asyncio.TimeoutError:
                state["result"] = "initial_cursor_timeout"
                logger.warning(
                    "wait.cursor.timeout group=%s limit=%.1fs",
                    group_id,
                    _INITIAL_CURSOR_TIMEOUT,
                )
                return []
            except GroupChatConnectionError as exc:
                state["result"] = "initial_cursor_connection_error"
                logger.warning(
                    "wait.cursor.connection_error group=%s error=%s: %s",
                    group_id,
                    type(exc).__name__,
                    exc,
                )
                return []
    else:
        _set_wait_cursor(key, cursor)
        logger.debug(
            "wait.cursor.explicit group=%s cursor=%.3f",
            group_id,
            cursor,
        )

    deadline = time.monotonic() + timeout
    first_poll = True
    polls = 0
    connection_failures = 0
    state["phase"] = "poll"
    state["polls"] = polls
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0 and not first_poll:
            state["phase"] = "deadline"
            state["result"] = "timeout"
            logger.debug(
                "wait.deadline group=%s polls=%s elapsed=%.3fs",
                group_id,
                polls,
                timeout,
            )
            return []

        poll_timeout = remaining if remaining > 0 else _MIN_POLL_TIMEOUT
        first_poll = False
        polls += 1
        state["polls"] = polls
        state["phase"] = "poll"
        poll_started = time.monotonic()
        logger.debug(
            "wait.poll.start group=%s poll=%s remaining=%.3fs "
            "poll_timeout=%.3fs cursor=%.3f",
            group_id,
            polls,
            max(remaining, 0.0),
            poll_timeout,
            cursor,
        )
        try:
            message_ids = await asyncio.wait_for(
                list_messages(
                    group_id,
                    token,
                    order="asc",
                    after=cursor,
                    limit=limit,
                ),
                timeout=poll_timeout,
            )
        except asyncio.TimeoutError:
            state["phase"] = "poll_timeout"
            state["result"] = "poll_timeout"
            logger.warning(
                "wait.poll.timeout group=%s poll=%s remaining=%.3fs "
                "poll_timeout=%.3fs elapsed=%.3fs",
                group_id,
                polls,
                max(remaining, 0.0),
                poll_timeout,
                time.monotonic() - poll_started,
            )
            return []
        except GroupChatConnectionError as exc:
            connection_failures += 1
            state["phase"] = "connection_error"
            state["connection_failures"] = connection_failures
            logger.warning(
                "wait.poll.connection_error group=%s poll=%s failures=%s "
                "elapsed=%.3fs error=%s: %s",
                group_id,
                polls,
                connection_failures,
                time.monotonic() - poll_started,
                type(exc).__name__,
                exc,
            )
            if connection_failures >= _MAX_WAIT_CONNECTION_FAILURES:
                state["result"] = "connection_failed"
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                state["result"] = "timeout"
                return []
            state["phase"] = "retry_sleep"
            await asyncio.sleep(min(interval, remaining))
            continue

        connection_failures = 0
        logger.debug(
            "wait.poll.done group=%s poll=%s ids=%s elapsed=%.3fs",
            group_id,
            polls,
            len(message_ids),
            time.monotonic() - poll_started,
        )
        if message_ids:
            state["phase"] = "read_messages"
            logger.debug(
                "wait.read.start group=%s poll=%s ids=%s",
                group_id,
                polls,
                len(message_ids),
            )
            messages = await read_messages(group_id, token, message_ids)
            previous_cursor = cursor
            consumed_cursor = _max_create_at(messages)
            if (
                consumed_cursor is not None
                and consumed_cursor > cursor
            ):
                cursor = consumed_cursor
                _write_wait_cursor(key, cursor)
            visible = [
                message
                for message in messages
                if message.get("sender_id") != self_id
            ]
            filtered_self = len(messages) - len(visible)
            state["filtered_self"] = filtered_self
            logger.debug(
                "wait.read.done group=%s poll=%s fetched=%s returned=%s "
                "filtered_self=%s cursor=%.3f",
                group_id,
                polls,
                len(messages),
                len(visible),
                filtered_self,
                cursor,
            )
            if visible:
                state["phase"] = "done"
                state["result"] = f"list(len={len(visible)})"
                return visible

            if (
                consumed_cursor is None
                or consumed_cursor <= previous_cursor
            ):
                state["phase"] = "no_progress"
                state["result"] = "no_progress"
                logger.warning(
                    "wait.read.no_progress group=%s poll=%s fetched=%s",
                    group_id,
                    polls,
                    len(messages),
                )
                return []

            logger.debug(
                "wait.read.only_self group=%s poll=%s continue_cursor=%.3f",
                group_id,
                polls,
                cursor,
            )
            continue

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            state["phase"] = "deadline"
            state["result"] = "timeout"
            logger.debug(
                "wait.deadline group=%s polls=%s elapsed=%.3fs",
                group_id,
                polls,
                timeout,
            )
            return []
        sleep_for = min(interval, remaining)
        state["phase"] = "sleep"
        state["sleep_for"] = sleep_for
        logger.debug(
            "wait.sleep group=%s poll=%s seconds=%.3fs",
            group_id,
            polls,
            sleep_for,
        )
        await asyncio.sleep(sleep_for)


__all__ = [
    "get_announcement",
    "leave_group",
    "read_messages",
    "recent_messages",
    "update_my_member",
    "wait_for_messages",
]
