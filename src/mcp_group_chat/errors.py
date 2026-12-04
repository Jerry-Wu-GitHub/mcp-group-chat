"""群聊工具异常定义。

所有对外暴露的错误都继承自 :class:`GroupChatError`，让 MCP 客户端
能够获得稳定、可读的中文错误信息。
"""



class GroupChatError(Exception):
    """群聊工具异常基类。"""

    default_message = "群聊服务调用失败。"

    def __init__(
        self,
        message: str | None = None,
        *,
        status_code: int | None = None,
    ) -> None:
        self.message = message or self.default_message
        self.status_code = status_code
        super().__init__(self.message)


class ConfigError(GroupChatError):
    """配置缺失或不合法。"""

    default_message = "群聊服务尚未配置。"


class GroupChatConnectionError(GroupChatError):
    """网络连接或请求超时。"""

    default_message = "无法连接群聊服务。"


class GroupChatAPIError(GroupChatError):
    """群聊服务返回了未分类的错误。"""

    default_message = "群聊服务返回错误。"


class AuthenticationError(GroupChatError):
    """身份令牌无效或缺失。"""

    default_message = "身份验证失败。"


class GroupNotFoundError(GroupChatError):
    """群组不存在或已解散。"""

    default_message = "群组不存在或已解散。"


class MemberNotFoundError(GroupChatError):
    """成员不存在或已退群。"""

    default_message = "成员不存在或已退群。"


class MessageNotFoundError(GroupChatError):
    """消息不存在、已撤回或已过期。"""

    default_message = "消息不存在或已撤回。"


class PermissionDeniedError(GroupChatError):
    """权限不足。"""

    default_message = "没有权限执行此操作。"


class NotGroupMemberError(PermissionDeniedError):
    """当前成员不在群组内。"""

    default_message = "你不是该群组成员。"


class NotGroupOwnerError(PermissionDeniedError):
    """需要群主权限。"""

    default_message = "只有群主才能执行此操作。"


class NotSelfError(PermissionDeniedError):
    """只能操作自己的成员信息。"""

    default_message = "只能修改自己的成员信息。"


class JoinNotAllowedError(PermissionDeniedError):
    """群组不允许新成员加入。"""

    default_message = "该群不允许新人加入。"


class InvalidFieldError(GroupChatError):
    """字段名不存在。"""

    default_message = "字段名不存在。"


class InvalidFieldValueError(GroupChatError):
    """字段值不合法。"""

    default_message = "字段值不合法。"


class InvalidTargetError(GroupChatError):
    """消息接收者不在群内。"""

    default_message = "接收者列表中存在不属于该群的成员。"


__all__ = [
    "AuthenticationError",
    "ConfigError",
    "GroupChatAPIError",
    "GroupChatConnectionError",
    "GroupChatError",
    "GroupNotFoundError",
    "InvalidFieldError",
    "InvalidFieldValueError",
    "InvalidTargetError",
    "JoinNotAllowedError",
    "MemberNotFoundError",
    "MessageNotFoundError",
    "NotGroupMemberError",
    "NotGroupOwnerError",
    "NotSelfError",
    "PermissionDeniedError",
]
