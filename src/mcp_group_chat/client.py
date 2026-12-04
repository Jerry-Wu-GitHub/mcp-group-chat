"""底层 HTTP 客户端封装。

负责拼接请求、注入身份令牌、解析统一响应外壳，并把后端的 HTTP
错误映射为 :mod:`mcp_group_chat.errors` 中定义的异常类型。
"""

import asyncio
import json
import logging
import time
from collections.abc import Mapping
from typing import Any

import httpx

from .common import get_http_client
from .errors import (
    AuthenticationError,
    GroupChatAPIError,
    GroupChatConnectionError,
    GroupNotFoundError,
    InvalidFieldValueError,
    InvalidTargetError,
    JoinNotAllowedError,
    MemberNotFoundError,
    MessageNotFoundError,
    NotGroupMemberError,
    NotGroupOwnerError,
    NotSelfError,
    PermissionDeniedError,
)
from .logging_setup import operation

logger = logging.getLogger(__name__)

_CAMEL_TO_SNAKE: dict[str, str] = {
    "ownerId": "owner_id",
    "visitorPermissions": "visitor_permissions",
    "allowJoin": "allow_join",
    "historyVisible": "history_visible",
    "messageTtl": "message_ttl",
    "lastActiveAt": "last_active_at",
    "createAt": "create_at",
    "groupId": "group_id",
    "senderId": "sender_id",
    "targetIds": "target_ids",
    "pageSize": "page_size",
}


def _normalize(value: Any) -> Any:
    """递归地把响应中的驼峰字段名转换为下划线命名。

    Args:
        value: 任意 JSON 值。

    Returns:
        字段名统一为下划线命名的新值。
    """
    if isinstance(value, dict):
        return {
            _CAMEL_TO_SNAKE.get(str(key), key): _normalize(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    return value


def _detail_text(response: httpx.Response) -> str:
    """提取后端错误响应中的可读错误信息。

    Args:
        response: 失败的 HTTP 响应。

    Returns:
        适合直接展示给用户的错误文本。
    """
    try:
        payload = response.json()
    except ValueError:
        return response.text.strip()

    detail = payload.get("detail", payload) if isinstance(payload, dict) else payload
    if isinstance(detail, str):
        return detail
    if isinstance(detail, list):
        messages = []
        for item in detail:
            if isinstance(item, dict):
                location = ".".join(str(part) for part in item.get("loc", ()))
                message = str(item.get("msg", ""))
                messages.append(f"{location}: {message}" if location else message)
            else:
                messages.append(str(item))
        return "; ".join(message for message in messages if message)
    if isinstance(detail, dict):
        return json.dumps(detail, ensure_ascii=False)
    return str(detail)


def _raise_for_response(response: httpx.Response) -> None:
    """根据 HTTP 状态码和错误详情抛出对应的领域异常。

    Args:
        response: 状态码不小于 400 的 HTTP 响应。

    Raises:
        GroupChatError: 与响应含义对应的异常。
    """
    status = response.status_code
    detail = _detail_text(response)

    if status == 401:
        raise AuthenticationError(detail or "未认证或身份令牌无效。")

    if status == 403:
        if "不允许新人加入" in detail or "不允许新成员加入" in detail:
            raise JoinNotAllowedError(detail or "该群不允许新人加入。")
        if "群主" in detail:
            raise NotGroupOwnerError(detail or "只有群主才能执行此操作。")
        if "只能修改自己" in detail:
            raise NotSelfError(detail or "只能修改自己的成员信息。")
        if "不是该群组成员" in detail or "不在该群" in detail:
            raise NotGroupMemberError(detail or "你不是该群组成员。")
        raise PermissionDeniedError(detail or "没有权限执行此操作。")

    if status == 404:
        if "群组" in detail:
            raise GroupNotFoundError(detail or "群组不存在或已解散。")
        if "成员" in detail:
            raise MemberNotFoundError(detail or "成员不存在或已退群。")
        if "消息" in detail:
            raise MessageNotFoundError(detail or "消息不存在或已撤回。")
        raise GroupChatAPIError(
            detail or "请求的资源不存在。",
            status_code=status,
        )

    if status == 422:
        if "接收者" in detail:
            raise InvalidTargetError(detail or "接收者不在群内。")
        if "不能为 null" in detail or "不能为空" in detail:
            raise InvalidFieldValueError(detail or "字段值不合法。")
        raise InvalidFieldValueError(detail or "请求参数不合法。")

    if status == 429:
        raise GroupChatAPIError(
            detail or "请求过于频繁，请稍后再试。",
            status_code=status,
        )

    if status >= 500:
        raise GroupChatAPIError(
            detail or "群聊服务暂时不可用，请稍后再试。",
            status_code=status,
        )

    raise GroupChatAPIError(
        detail or f"群聊服务返回 HTTP {status}。",
        status_code=status,
    )


def _filter_params(params: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """移除值为 ``None`` 的查询参数。

    Args:
        params: 原始查询参数。

    Returns:
        仅包含有效参数的字典；全部为空时返回 ``None``。
    """
    if not params:
        return None
    filtered = {key: value for key, value in params.items() if value is not None}
    return filtered or None


def _truncate(value: str, limit: int = 300) -> str:
    """截断日志中的长文本。"""
    text = value.replace("\n", "\\n")
    return text if len(text) <= limit else f"{text[:limit]}...<len={len(text)}>"


def _params_summary(params: Mapping[str, Any] | None) -> Any:
    """生成不包含身份凭证的查询参数摘要。"""
    filtered = _filter_params(params)
    if not filtered:
        return "-"
    return {
        key: (
            value
            if isinstance(value, (int, float, bool)) or value is None
            else _truncate(str(value), 80)
        )
        for key, value in filtered.items()
    }


async def request_with_meta(
    method: str,
    path: str,
    *,
    token: str | None = None,
    params: Mapping[str, Any] | None = None,
    json_body: Mapping[str, Any] | None = None,
) -> tuple[Any, dict[str, Any]]:
    """发送请求并返回业务数据与响应元数据。

    Args:
        method: HTTP 方法。
        path: 以 ``/`` 开头且不包含 base url 的接口路径。
        token: 成员身份令牌；为 ``None`` 时不携带认证信息。
        params: 查询参数，值为 ``None`` 的参数会被忽略。
        json_body: JSON 请求体。

    Returns:
        ``(data, meta)`` 二元组；无响应体时 ``data`` 为 ``None``。

    Raises:
        GroupChatError: 网络异常或后端返回错误时抛出。
    """
    client = get_http_client()
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"bearer {token}"

    client_id = hex(id(client))
    logger.debug(
        "http.prepare method=%s path=%s params=%s body_keys=%s client=%s",
        method,
        path,
        _params_summary(params),
        sorted(json_body) if json_body else None,
        client_id,
    )

    started = time.monotonic()
    async with operation(
        "http",
        method=method,
        path=path,
        client=client_id,
        cancel_level=logging.DEBUG,
    ) as state:
        try:
            response = await client.request(
                method,
                path,
                headers=headers,
                params=_filter_params(params),
                json=json_body,
            )
        except asyncio.CancelledError:
            state["result"] = "cancelled"
            raise
        except httpx.TimeoutException as exc:
            state["result"] = f"timeout:{type(exc).__name__}"
            logger.warning(
                "http.timeout method=%s path=%s client=%s elapsed=%.3fs "
                "error=%s",
                method,
                path,
                client_id,
                time.monotonic() - started,
                exc,
            )
            raise GroupChatConnectionError(
                "访问群聊服务超时，请稍后再试。"
            ) from exc
        except (httpx.HTTPError, RuntimeError) as exc:
            state["result"] = f"error:{type(exc).__name__}"
            logger.warning(
                "http.transport_error method=%s path=%s client=%s "
                "elapsed=%.3fs error=%s: %s",
                method,
                path,
                client_id,
                time.monotonic() - started,
                type(exc).__name__,
                exc,
            )
            raise GroupChatConnectionError(
                f"无法连接群聊服务：{exc}"
            ) from exc

        elapsed = time.monotonic() - started
        state["result"] = (
            f"status={response.status_code} bytes={len(response.content)}"
        )
        logger.debug(
            "http.response method=%s path=%s client=%s status=%s "
            "bytes=%s elapsed=%.3fs",
            method,
            path,
            client_id,
            response.status_code,
            len(response.content),
            elapsed,
        )

    if response.status_code >= 400:
        logger.warning(
            "http.status_error method=%s path=%s status=%s elapsed=%.3fs "
            "detail=%s",
            method,
            path,
            response.status_code,
            time.monotonic() - started,
            _truncate(_detail_text(response)),
        )
        _raise_for_response(response)

    if response.status_code == 204 or not response.content:
        return None, {}

    try:
        payload = response.json()
    except ValueError as exc:
        raise GroupChatAPIError(
            "群聊服务返回了无法解析的响应。",
            status_code=response.status_code,
        ) from exc

    if isinstance(payload, dict) and "data" in payload:
        return _normalize(payload.get("data")), _normalize(payload.get("meta") or {})

    return _normalize(payload), {}


async def request(
    method: str,
    path: str,
    *,
    token: str | None = None,
    params: Mapping[str, Any] | None = None,
    json_body: Mapping[str, Any] | None = None,
) -> Any:
    """发送请求并只返回业务数据。

    Args:
        method: HTTP 方法。
        path: 接口路径。
        token: 成员身份令牌。
        params: 查询参数。
        json_body: JSON 请求体。

    Returns:
        响应外壳中的 ``data`` 字段，或其本身。
    """
    data, _ = await request_with_meta(
        method,
        path,
        token=token,
        params=params,
        json_body=json_body,
    )
    return data


__all__ = ["request", "request_with_meta"]
