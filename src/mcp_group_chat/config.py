"""全局配置模块。

配置项通过环境变量覆盖，环境变量未设置时回退到
:mod:`mcp_group_chat.constants` 中的默认值。模块首次导入时会尝试
加载当前工作目录下的 ``.env`` 文件，方便本地开发。
"""

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import TypeVar

from dotenv import load_dotenv

from .constants import (
    DEFAULT_API_PREFIX,
    DEFAULT_BASE_URL,
    DEFAULT_TIMEOUT,
    ENV_BASE_URL,
    ENV_TIMEOUT,
)

load_dotenv()

EnvValue = TypeVar("EnvValue")


def getenv(
    name: str,
    default: EnvValue,
    convert: Callable[[str], EnvValue] | None = None,
) -> EnvValue:
    """读取环境变量并按需转换类型。

    Args:
        name: 环境变量名。
        default: 环境变量为空或转换失败时的回退值。
        convert: 将字符串转换为目标类型的函数。

    Returns:
        转换后的环境变量值，或回退值。
    """
    value = os.getenv(name)
    if not value:
        return default
    if convert is None:
        return value  # type: ignore[return-value]
    try:
        return convert(value)
    except (TypeError, ValueError):
        return default


def normalize_base_url(value: str) -> str:
    """去除服务器地址首尾空白与末尾斜杠。

    Args:
        value: 原始服务器地址。

    Returns:
        规范化后的服务器地址。
    """
    return value.strip().rstrip("/")


@dataclass(frozen=True)
class Config:
    """群聊 MCP 服务的全局配置对象（不可变）。"""

    base_url: str = field(
        default=getenv(ENV_BASE_URL, DEFAULT_BASE_URL, normalize_base_url),
        metadata={"description": "群聊服务的基础地址，不包含 /api/v1 前缀"},
    )

    timeout: float = field(
        default=getenv(ENV_TIMEOUT, DEFAULT_TIMEOUT, float),
        metadata={"description": "访问群聊服务的 HTTP 超时时间，单位：秒"},
    )

    api_prefix: str = field(
        default=DEFAULT_API_PREFIX,
        metadata={"description": "群聊服务 API 前缀"},
    )


@lru_cache(maxsize=1)
def get_config() -> Config:
    """获取全局唯一的配置对象。

    Returns:
        进程内共享的 :class:`Config` 实例。
    """
    return Config()
