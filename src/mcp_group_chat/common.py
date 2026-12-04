"""全局对象。

本模块通过 :func:`functools.lru_cache` 提供进程内唯一的配置对象与
:class:`httpx.AsyncClient` 实例，确保整个 MCP 服务共用一个连接池。
"""

import logging
import threading
import time
from functools import lru_cache

import httpx

from .config import get_config
from .errors import ConfigError

logger = logging.getLogger(__name__)

_state_lock = threading.Lock()
_closing = False


@lru_cache(maxsize=1)
def get_http_client() -> httpx.AsyncClient:
    """获取全局唯一的异步 HTTP 客户端。

    轮询工具会频繁请求同一个地址。如果复用长连接，服务端或中间网络设备
    关闭空闲连接后，客户端可能把请求发到已经失效的连接上，直到读超时才
    发现，表现为“请求没有到达服务端”。这里禁用 keep-alive，确保每个请求
    都使用新的 TCP 连接；同时为连接建立单独设置较短的超时。

    Returns:
        进程内共享的 :class:`httpx.AsyncClient` 实例。

    Raises:
        ConfigError: 尚未配置群聊服务地址时抛出。
    """
    config = get_config()
    if not config.base_url:
        raise ConfigError(
            "未配置群聊服务地址，请通过环境变量 GROUP_CHAT_BASE_URL "
            "或本地 .env 文件设置服务器 base url。"
        )
    connect_timeout = min(config.timeout, 10.0)
    client = httpx.AsyncClient(
        base_url=config.base_url,
        timeout=httpx.Timeout(config.timeout, connect=connect_timeout),
        headers={"Accept": "application/json"},
        limits=httpx.Limits(max_connections=100, max_keepalive_connections=0),
    )
    logger.info(
        "http_client.create id=%s base_url=%s timeout=%.1fs "
        "connect_timeout=%.1fs max_connections=%s max_keepalive=0",
        hex(id(client)),
        config.base_url,
        config.timeout,
        connect_timeout,
        100,
    )
    return client


async def close_http_client() -> None:
    """关闭并释放全局 HTTP 客户端。

    先清空缓存再关闭旧实例，这样并发发起的新请求会立即拿到新客户端，
    不会被正在关闭的旧实例阻塞。多个调用同时到达时只关闭一次。
    """
    global _closing

    with _state_lock:
        if _closing:
            logger.info("http_client.close.skip already_closing")
            return
        _closing = True
        client = None
        if get_http_client.cache_info().currsize:
            client = get_http_client()
            get_http_client.cache_clear()

    if client is None:
        with _state_lock:
            _closing = False
        logger.info("http_client.close.skip no_client")
        return

    logger.info("http_client.close.start id=%s", hex(id(client)))
    started = time.monotonic()
    try:
        await client.aclose()
    except RuntimeError:
        pass
    finally:
        with _state_lock:
            _closing = False
        logger.info(
            "http_client.close.done id=%s elapsed=%.3fs",
            hex(id(client)),
            time.monotonic() - started,
        )


def get_api_prefix() -> str:
    """获取群聊服务 API 前缀。

    Returns:
        形如 ``/api/v1`` 的路径前缀。
    """
    return get_config().api_prefix


__all__ = [
    "close_http_client",
    "get_api_prefix",
    "get_config",
    "get_http_client",
]
