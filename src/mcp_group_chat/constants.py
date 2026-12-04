"""群聊 MCP 服务的默认常量。

服务器地址等部署相关信息必须由使用者通过环境变量或本地 ``.env``
文件配置，本模块只存放不会随部署环境变化的默认值。
"""

from typing import Final

DEFAULT_BASE_URL: Final[str] = ""
DEFAULT_TIMEOUT: Final[float] = 30.0
DEFAULT_API_PREFIX: Final[str] = "/api/v1"

ENV_BASE_URL: Final[str] = "GROUP_CHAT_BASE_URL"
ENV_TIMEOUT: Final[str] = "GROUP_CHAT_TIMEOUT"

GROUP_CREATE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "title",
        "visitor_permissions",
        "allow_join",
        "history_visible",
        "message_ttl",
        "announcement",
        "lifetime",
    }
)

GROUP_UPDATE_FIELDS: Final[frozenset[str]] = frozenset(
    GROUP_CREATE_FIELDS | {"owner_id"}
)

MEMBER_UPDATE_FIELDS: Final[frozenset[str]] = frozenset({"name"})

VISITOR_PERMISSION_VALUES: Final[frozenset[str]] = frozenset(
    {"title", "member_count"}
)

DEFAULT_GROUP_TITLE: Final[str] = "New Group"
DEFAULT_MESSAGE_TTL: Final[float] = 3600 * 24
DEFAULT_GROUP_LIFETIME: Final[float] = 3600 * 24 * 3

MAX_GROUP_TITLE_LENGTH: Final[int] = 64
MAX_GROUP_ANNOUNCEMENT_LENGTH: Final[int] = 1024
MAX_GROUP_TIMESTAMP_SECONDS: Final[float] = 3600 * 24 * 7

MIN_MEMBER_NAME_LENGTH: Final[int] = 1
MAX_MEMBER_NAME_LENGTH: Final[int] = 16

DEFAULT_MEMBER_PAGE_SIZE: Final[int] = 100
MAX_MEMBER_PAGE_COUNT: Final[int] = 1000

DEFAULT_RECENT_MESSAGE_LIMIT: Final[int] = 20
DEFAULT_WAIT_TIMEOUT: Final[float] = 30.0
DEFAULT_WAIT_INTERVAL: Final[float] = 2.0
DEFAULT_WAIT_LIMIT: Final[int] = 20
MAX_WAIT_TIMEOUT: Final[float] = 300.0

MESSAGE_ORDER_VALUES: Final[frozenset[str]] = frozenset(
    {
        "asc",
        "ascending",
        "oldest",
        "time",
        "desc",
        "descending",
        "newest",
        "reverse",
    }
)
