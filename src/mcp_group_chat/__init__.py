"""群聊 MCP 工具集。

本包把 group-chat 服务封装为供 AI Agent 调用的 MCP 工具。基础工具
函数位于 :mod:`mcp_group_chat.api`，便捷工具函数位于
:mod:`mcp_group_chat.tools`，MCP 服务器实例位于
:mod:`mcp_group_chat.server`。
"""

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
from .config import Config, get_config
from .errors import (
    AuthenticationError,
    ConfigError,
    GroupChatAPIError,
    GroupChatConnectionError,
    GroupChatError,
    GroupNotFoundError,
    InvalidFieldError,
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
from .tools import (
    get_announcement,
    leave_group,
    read_messages,
    recent_messages,
    update_my_member,
    wait_for_messages,
)

__version__ = "0.2.2"

__all__ = [
    "AuthenticationError",
    "Config",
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
    "create_group",
    "dissolve_group",
    "get_announcement",
    "get_config",
    "get_group",
    "get_member",
    "get_message",
    "get_my_member",
    "join_group",
    "leave_group",
    "list_members",
    "list_messages",
    "read_messages",
    "recall_message",
    "recent_messages",
    "remove_member",
    "send_message",
    "update_group",
    "update_member",
    "update_my_member",
    "wait_for_messages",
]
