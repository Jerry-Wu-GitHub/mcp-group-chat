"""日志、操作跟踪与运行时诊断。

日志默认同时写入按进程拆分的滚动文件和 stderr。stdio 传输下 stdout
专用于 MCP 协议，因此绝不能向 stdout 输出日志。

除了普通日志之外，本模块还提供两层诊断：

- 异步 watchdog：定期记录仍在执行的操作；单个操作过慢时输出该
  asyncio 任务的调用栈。
- 线程 watchdog：监测事件循环是否停止推进；如果疑似死锁或死循环，
  输出所有 Python 线程的调用栈。
"""

from __future__ import annotations

import asyncio
import atexit
import contextvars
import functools
import importlib.metadata
import inspect
import itertools
import logging
import os
import platform
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Final

from .config import get_config
from .errors import GroupChatError

LOGGER_NAME: Final[str] = "mcp_group_chat"
ENV_LOG_LEVEL: Final[str] = "GROUP_CHAT_LOG_LEVEL"
ENV_LOG_FILE: Final[str] = "GROUP_CHAT_LOG_FILE"
ENV_LOG_STDERR_LEVEL: Final[str] = "GROUP_CHAT_LOG_STDERR_LEVEL"
ENV_HTTP_LOG_LEVEL: Final[str] = "GROUP_CHAT_HTTP_LOG_LEVEL"
ENV_LOG_WATCHDOG: Final[str] = "GROUP_CHAT_LOG_WATCHDOG"
ENV_LOG_WATCHDOG_INTERVAL: Final[str] = "GROUP_CHAT_LOG_WATCHDOG_INTERVAL"
ENV_LOG_SLOW_OP: Final[str] = "GROUP_CHAT_LOG_SLOW_OP"
ENV_LOG_STALL: Final[str] = "GROUP_CHAT_LOG_STALL"
ENV_LOG_STALL_FILE: Final[str] = "GROUP_CHAT_LOG_STALL_FILE"
ENV_LOG_MAX_BYTES: Final[str] = "GROUP_CHAT_LOG_MAX_BYTES"
ENV_LOG_BACKUPS: Final[str] = "GROUP_CHAT_LOG_BACKUPS"

DEFAULT_LOG_DIR: Final[Path] = (
    Path(tempfile.gettempdir()) / "mcp-group-chat-logs"
)
DEFAULT_MAX_BYTES: Final[int] = 10 * 1024 * 1024
DEFAULT_BACKUPS: Final[int] = 3

logger = logging.getLogger(LOGGER_NAME)
request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "mcp_group_chat_request_id",
    default="-",
)

_configure_lock = threading.Lock()
_configured = False
_log_file: Path | None = None
_handlers: list[logging.Handler] = []
_logger_state: dict[str, tuple[int, bool]] = {}

_operations: dict[str, dict[str, Any]] = {}
_operations_lock = threading.Lock()
_operation_counter = itertools.count(1)

_loop_tick = 0.0
_loop_tick_lock = threading.Lock()
_stop_event = threading.Event()
_watchdog_task: asyncio.Task[None] | None = None
_heartbeat_task: asyncio.Task[None] | None = None
_stall_thread: threading.Thread | None = None


class _RequestIdFilter(logging.Filter):
    """把当前上下文的请求 ID 注入日志记录。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


def _parse_level(name: str, default: int) -> int:
    raw = os.getenv(name)
    if not raw:
        return default
    value = getattr(logging, raw.strip().upper(), None)
    return value if isinstance(value, int) else default


def _float_env(name: str, default: float, minimum: float) -> float:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(minimum, value)


def _int_env(name: str, default: int, minimum: int) -> int:
    raw = os.getenv(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(minimum, value)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def get_log_file() -> Path:
    """返回当前进程应使用的日志文件路径。"""
    raw = os.getenv(ENV_LOG_FILE)
    if raw:
        path = Path(raw).expanduser()
        if path.is_dir():
            path = path / f"mcp-group-chat-{os.getpid()}.log"
    else:
        path = DEFAULT_LOG_DIR / f"mcp-group-chat-{os.getpid()}.log"
    return Path(str(path).replace("{pid}", str(os.getpid())))


def get_stall_file() -> Path:
    """返回事件循环卡死报告的路径。

    该文件由独立的监测线程直接写入，不经过 logging handler，因此即使
    主线程卡在某个 logging handler 里也能留下调用栈。
    """
    raw = os.getenv(ENV_LOG_STALL_FILE)
    if raw:
        path = Path(raw).expanduser()
    else:
        log_path = get_log_file()
        path = log_path.with_name(log_path.stem + ".stalls.log")
    return Path(str(path).replace("{pid}", str(os.getpid())))


def _parse_stderr_level() -> int | None:
    """解析 stderr 日志级别；默认关闭以避免 stdio 管道写满后死锁。"""
    raw = os.getenv(ENV_LOG_STDERR_LEVEL, "OFF")
    if raw.strip().upper() in {"", "OFF", "NONE", "DISABLED"}:
        return None
    return _parse_level(ENV_LOG_STDERR_LEVEL, logging.INFO)


def _dist_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _log_runtime_config() -> None:
    logger.info(
        "runtime.python version=%s executable=%s",
        platform.python_version(),
        sys.executable,
    )
    logger.info(
        "runtime.process pid=%s ppid=%s cwd=%s argv=%s",
        os.getpid(),
        getattr(os, "getppid", lambda: "-")(),
        os.getcwd(),
        sys.argv,
    )
    try:
        from . import __version__ as source_version
    except ImportError:
        source_version = "unknown"
    logger.info(
        "runtime.package version=%s source_version=%s source=%s",
        _dist_version("mcp-group-chat"),
        source_version,
        Path(__file__).resolve().parent,
    )
    logger.info(
        "runtime.dependencies mcp=%s httpx=%s httpcore=%s",
        _dist_version("mcp"),
        _dist_version("httpx"),
        _dist_version("httpcore"),
    )
    config = get_config()
    base_url = config.base_url or "<empty>"
    timeout = config.timeout
    api_prefix = config.api_prefix
    logger.info(
        "runtime.config base_url=%s timeout=%s api_prefix=%s",
        base_url,
        timeout,
        api_prefix,
    )
    for key in sorted(os.environ):
        if key.startswith("GROUP_CHAT_") and "TOKEN" not in key.upper():
            logger.info("runtime.env %s=%s", key, os.environ[key])


def configure_logging(
    *,
    force: bool = False,
    log_file: Path | str | None = None,
) -> Path:
    """配置包日志、HTTP 日志与 MCP 日志。

    Args:
        force: 是否在已配置时先拆除旧 handler 再重新配置。
        log_file: 覆盖日志文件路径，主要供测试使用。

    Returns:
        实际使用的日志文件路径；文件不可写时也会返回该路径。
    """
    global _configured, _log_file

    with _configure_lock:
        if _configured and not force:
            return _log_file or get_log_file()
        if _configured:
            _teardown_locked()

        path = (
            Path(log_file).expanduser()
            if log_file is not None
            else get_log_file()
        )
        path = Path(str(path).replace("{pid}", str(os.getpid())))

        level = _parse_level(ENV_LOG_LEVEL, logging.DEBUG)
        stderr_level = _parse_stderr_level()
        stderr_text = (
            "OFF" if stderr_level is None else logging.getLevelName(stderr_level)
        )
        http_level = _parse_level(ENV_HTTP_LOG_LEVEL, logging.DEBUG)
        max_bytes = _int_env(ENV_LOG_MAX_BYTES, DEFAULT_MAX_BYTES, 1024)
        backups = _int_env(ENV_LOG_BACKUPS, DEFAULT_BACKUPS, 1)

        formatter = logging.Formatter(
            "%(asctime)s.%(msecs)03d %(levelname)-7s "
            "pid=%(process)d tid=%(thread)d req=%(request_id)s "
            "%(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        request_filter = _RequestIdFilter()

        handlers: list[logging.Handler] = []
        file_handler: logging.Handler | None = None
        file_error: str | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                path,
                maxBytes=max_bytes,
                backupCount=backups,
                encoding="utf-8",
            )
            file_handler.setLevel(level)
            handlers.append(file_handler)
        except OSError as exc:
            file_error = f"{type(exc).__name__}: {exc}"

        if stderr_level is not None:
            stderr_handler = logging.StreamHandler(sys.stderr)
            stderr_handler.setLevel(stderr_level)
            handlers.append(stderr_handler)

        for handler in handlers:
            handler.addFilter(request_filter)
            handler.setFormatter(formatter)

        package_logger = logging.getLogger(LOGGER_NAME)
        _logger_state[LOGGER_NAME] = (
            package_logger.level,
            package_logger.propagate,
        )
        package_logger.setLevel(level)
        package_logger.propagate = False
        for handler in handlers:
            package_logger.addHandler(handler)

        for name, logger_level in (
            ("httpx", http_level),
            ("httpcore", http_level),
            ("mcp", logging.WARNING),
        ):
            target = logging.getLogger(name)
            _logger_state[name] = (target.level, target.propagate)
            target.setLevel(logger_level)
            target.propagate = False
            for handler in handlers:
                target.addHandler(handler)

        root = logging.getLogger()
        _logger_state[""] = (root.level, root.propagate)
        for root_handler in list(root.handlers):
            root.removeHandler(root_handler)
            try:
                root_handler.close()
            except (OSError, ValueError):
                pass
        root.setLevel(logging.WARNING)
        if file_handler is not None:
            root.addHandler(file_handler)

        _handlers[:] = handlers
        _log_file = path
        _configured = True

        logger.info(
            "logging.start file=%s file_ok=%s level=%s stderr_level=%s "
            "http_level=%s max_bytes=%s backups=%s stall_file=%s",
            path,
            file_error is None,
            logging.getLevelName(level),
            stderr_text,
            logging.getLevelName(http_level),
            max_bytes,
            backups,
            get_stall_file(),
        )
        if file_error is not None:
            logger.error(
                "logging.file_error path=%s error=%s",
                path,
                file_error,
            )
        _log_runtime_config()
        atexit.register(shutdown_logging)
        return path


def _teardown_locked() -> None:
    global _configured, _log_file

    for name, (level, propagate) in _logger_state.items():
        target = logging.getLogger(name)
        for handler in _handlers:
            target.removeHandler(handler)
        target.setLevel(level)
        target.propagate = propagate

    for handler in _handlers:
        try:
            handler.flush()
            handler.close()
        except (OSError, ValueError) as exc:
            logger.debug(
                "logging.handler.close_error error=%s: %s",
                type(exc).__name__,
                exc,
            )
    _handlers.clear()
    _logger_state.clear()
    _configured = False
    _log_file = None


def shutdown_logging() -> None:
    """关闭并移除所有日志 handler。"""
    with _configure_lock:
        if not _configured:
            return
        logger.info("logging.stop")
        _teardown_locked()


def _safe_value(name: str, value: Any) -> Any:
    lowered = name.lower()
    if "token" in lowered or "authorization" in lowered:
        return "<redacted>"
    if lowered in {"text", "announcement"} and isinstance(value, str):
        return f"str(len={len(value)})"
    if isinstance(value, Mapping):
        keys = list(value)[:10]
        return f"dict(len={len(value)}, keys={keys})"
    if isinstance(value, (list, tuple, set, frozenset)):
        return f"{type(value).__name__}(len={len(value)})"
    if isinstance(value, str):
        preview = value.replace("\n", "\\n")
        if len(preview) > 120:
            preview = preview[:117] + "..."
        return f"str({preview!r}, len={len(value)})"
    if isinstance(value, (int, float, bool)) or value is None:
        return repr(value)
    return f"<{type(value).__name__}>"


def _summarize_arguments(
    signature: inspect.Signature,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> dict[str, Any]:
    try:
        bound = signature.bind_partial(*args, **kwargs)
        bound.apply_defaults()
    except TypeError as exc:
        return {
            "args_error": str(exc),
            "positional_count": len(args),
            "keyword_names": sorted(kwargs),
        }
    return {
        name: _safe_value(name, value)
        for name, value in bound.arguments.items()
    }


def _summarize_result(value: Any) -> str:
    if value is None:
        return "None"
    if isinstance(value, Mapping):
        keys = list(value)[:12]
        return f"dict(len={len(value)}, keys={keys})"
    if isinstance(value, (list, tuple, set, frozenset)):
        return f"{type(value).__name__}(len={len(value)})"
    if isinstance(value, str):
        return f"str(len={len(value)})"
    return type(value).__name__


def _format_fields(fields: Mapping[str, Any]) -> str:
    return " ".join(f"{key}={value}" for key, value in fields.items())


def _format_coro_chain(coro: Any, limit: int = 30) -> str:
    parts: list[str] = []
    seen: set[int] = set()
    current = coro
    while current is not None and len(parts) < limit:
        if id(current) in seen:
            parts.append("<cycle>")
            break
        seen.add(id(current))
        frame = getattr(current, "cr_frame", None) or getattr(
            current,
            "gi_frame",
            None,
        )
        if frame is not None:
            parts.append(
                f"{Path(frame.f_code.co_filename).name}:{frame.f_lineno}:"
                f"{frame.f_code.co_name}"
            )
        else:
            parts.append(f"<{type(current).__name__}>")

        next_await = getattr(current, "cr_await", None)
        if next_await is None:
            next_await = getattr(current, "gi_yieldfrom", None)
        if isinstance(next_await, asyncio.Task):
            next_await = next_await.get_coro()
        current = next_await
    return " <- ".join(parts)


def _format_task_stack(task: asyncio.Task[Any] | None) -> str:
    if task is None:
        return "-"
    try:
        chain = _format_coro_chain(task.get_coro())
    except (AttributeError, RuntimeError, ValueError) as exc:
        return f"<stack unavailable: {type(exc).__name__}: {exc}>"
    if chain and chain != "<coroutine>":
        return chain
    return f"task={task.get_name()} done={task.done()}"


@asynccontextmanager
async def operation(
    kind: str,
    *,
    level: int = logging.DEBUG,
    cancel_level: int = logging.WARNING,
    **fields: Any,
) -> AsyncIterator[dict[str, Any]]:
    """跟踪一次异步操作的开始、结束、取消与异常。

    ``yield`` 出来的字典可以继续写入 ``result``、``phase`` 等字段，
    这些字段会出现在结束/取消日志以及 watchdog 快照中。
    """
    op_id = f"{kind}-{next(_operation_counter)}"
    task = asyncio.current_task()
    state: dict[str, Any] = {
        "op_id": op_id,
        "kind": kind,
        "started": time.monotonic(),
        "fields": fields,
        "task": task,
        "request_id": request_id_var.get(),
        "result": None,
    }
    with _operations_lock:
        _operations[op_id] = state

    log = logging.getLogger(__name__)
    log.log(
        level,
        "op.start id=%s kind=%s %s",
        op_id,
        kind,
        _format_fields(fields),
    )
    try:
        yield state
    except asyncio.CancelledError:
        elapsed = time.monotonic() - float(state["started"])
        log.log(
            cancel_level,
            "op.cancel id=%s kind=%s elapsed=%.3fs %s stack=%s",
            op_id,
            kind,
            elapsed,
            _format_fields(fields),
            _format_task_stack(task),
        )
        raise
    except GroupChatError as exc:
        elapsed = time.monotonic() - float(state["started"])
        log.warning(
            "op.error id=%s kind=%s elapsed=%.3fs error=%s message=%s %s",
            op_id,
            kind,
            elapsed,
            type(exc).__name__,
            exc,
            _format_fields(fields),
        )
        raise
    except BaseException as exc:
        elapsed = time.monotonic() - float(state["started"])
        log.exception(
            "op.crash id=%s kind=%s elapsed=%.3fs error=%s %s",
            op_id,
            kind,
            elapsed,
            type(exc).__name__,
            _format_fields(fields),
        )
        raise
    else:
        elapsed = time.monotonic() - float(state["started"])
        log.log(
            level,
            "op.end id=%s kind=%s elapsed=%.3fs result=%s %s",
            op_id,
            kind,
            elapsed,
            state.get("result") if state.get("result") is not None else "-",
            _format_fields(fields),
        )
    finally:
        with _operations_lock:
            _operations.pop(op_id, None)


def instrument_tool(func: Any) -> Any:
    """给 MCP 工具增加请求 ID、开始/结束与耗时日志。"""
    signature = inspect.signature(func)

    @functools.wraps(func)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        fields = _summarize_arguments(signature, args, kwargs)
        token = request_id_var.set(uuid.uuid4().hex[:8])
        try:
            async with operation(
                "tool",
                level=logging.INFO,
                tool=func.__name__,
                **fields,
            ) as state:
                result = await func(*args, **kwargs)
                state["result"] = _summarize_result(result)
                return result
        finally:
            request_id_var.reset(token)

    return wrapper


def _set_loop_tick(value: float) -> None:
    global _loop_tick
    with _loop_tick_lock:
        _loop_tick = value


def _get_loop_tick() -> float:
    with _loop_tick_lock:
        return _loop_tick


def log_active_operations(slow_threshold: float) -> None:
    """记录当前仍在执行的操作；慢操作附带 asyncio 任务栈。"""
    with _operations_lock:
        states = list(_operations.values())
    try:
        task_count = len(asyncio.all_tasks())
    except RuntimeError:
        task_count = -1

    if not states:
        logger.info(
            "watchdog.idle pid=%s asyncio_tasks=%s",
            os.getpid(),
            task_count,
        )
        return

    logger.info(
        "watchdog.active pid=%s operations=%s asyncio_tasks=%s",
        os.getpid(),
        len(states),
        task_count,
    )
    now = time.monotonic()
    for state in states:
        age = now - float(state["started"])
        prefix = (
            f"op={state['op_id']} kind={state['kind']} age={age:.1f}s "
            f"req={state['request_id']} "
            f"{_format_fields(state['fields'])}"
        )
        if age >= slow_threshold:
            logger.warning(
                "watchdog.slow %s stack=%s",
                prefix,
                _format_task_stack(state.get("task")),
            )
        else:
            logger.info("watchdog.op %s", prefix)


async def _watchdog_loop() -> None:
    interval = _float_env(ENV_LOG_WATCHDOG_INTERVAL, 30.0, 1.0)
    slow = _float_env(ENV_LOG_SLOW_OP, 10.0, 1.0)
    logger.info(
        "watchdog.start interval=%.1fs slow_op=%.1fs",
        interval,
        slow,
    )
    while True:
        await asyncio.sleep(interval)
        try:
            log_active_operations(slow)
        except Exception:
            logger.exception("watchdog.error")


async def _heartbeat_loop() -> None:
    while True:
        _set_loop_tick(time.monotonic())
        await asyncio.sleep(1.0)


def _thread_stacks_report(reason: str) -> str:
    names = {
        thread.ident: thread.name
        for thread in threading.enumerate()
    }
    lines = [
        f"{time.strftime('%Y-%m-%d %H:%M:%S')} {reason}",
    ]
    for thread_id, frame in sys._current_frames().items():
        lines.append(
            f"--- thread {thread_id} {names.get(thread_id, '?')} ---"
        )
        depth = 0
        while frame is not None and depth < 60:
            lines.append(
                f"{frame.f_code.co_filename}:{frame.f_lineno}:"
                f"{frame.f_code.co_name}"
            )
            frame = frame.f_back
            depth += 1
    return "\n".join(lines) + "\n"


def _write_stall_report(report: str) -> None:
    path = get_stall_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as file:
            file.write(report)
            file.flush()
    except OSError:
        pass


def _start_stall_monitor() -> None:
    global _stall_thread

    if _stall_thread is not None and _stall_thread.is_alive():
        return

    _stop_event.clear()
    threshold = _float_env(ENV_LOG_STALL, 15.0, 2.0)
    interval = max(1.0, threshold / 3.0)

    def run() -> None:
        last_log = 0.0
        while not _stop_event.wait(interval):
            tick = _get_loop_tick()
            if tick <= 0:
                continue
            age = time.monotonic() - tick
            if age < threshold:
                continue
            now = time.monotonic()
            if now - last_log < threshold:
                continue
            last_log = now
            _write_stall_report(
                _thread_stacks_report(
                    f"event_loop.stalled age={age:.1f}s "
                    f"threshold={threshold:.1f}s"
                )
            )

    _stall_thread = threading.Thread(
        target=run,
        name="mcp-group-chat-stall",
        daemon=True,
    )
    _stall_thread.start()
    logger.info(
        "stall_monitor.start threshold=%.1fs interval=%.1fs file=%s",
        threshold,
        interval,
        get_stall_file(),
    )


def start_watchdogs() -> None:
    """启动异步操作 watchdog 与事件循环卡死监测。"""
    global _watchdog_task, _heartbeat_task

    if not _env_bool(ENV_LOG_WATCHDOG, True):
        logger.info("watchdog.disabled")
        return
    if _watchdog_task is not None and not _watchdog_task.done():
        return

    _set_loop_tick(time.monotonic())
    loop = asyncio.get_running_loop()
    _watchdog_task = loop.create_task(
        _watchdog_loop(),
        name="mcp-group-chat-watchdog",
    )
    _heartbeat_task = loop.create_task(
        _heartbeat_loop(),
        name="mcp-group-chat-heartbeat",
    )
    _start_stall_monitor()


async def stop_watchdogs() -> None:
    """停止 watchdog 任务与线程。"""
    global _watchdog_task, _heartbeat_task, _stall_thread

    tasks = [
        task
        for task in (_watchdog_task, _heartbeat_task)
        if task is not None
    ]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _watchdog_task = None
    _heartbeat_task = None

    _stop_event.set()
    thread = _stall_thread
    if thread is not None and thread.is_alive():
        thread.join(timeout=2.0)
    _stall_thread = None
    _set_loop_tick(0.0)


__all__ = [
    "ENV_HTTP_LOG_LEVEL",
    "ENV_LOG_BACKUPS",
    "ENV_LOG_FILE",
    "ENV_LOG_LEVEL",
    "ENV_LOG_MAX_BYTES",
    "ENV_LOG_SLOW_OP",
    "ENV_LOG_STALL",
    "ENV_LOG_STALL_FILE",
    "ENV_LOG_STDERR_LEVEL",
    "ENV_LOG_WATCHDOG",
    "ENV_LOG_WATCHDOG_INTERVAL",
    "configure_logging",
    "get_log_file",
    "get_stall_file",
    "instrument_tool",
    "log_active_operations",
    "logger",
    "operation",
    "request_id_var",
    "shutdown_logging",
    "start_watchdogs",
    "stop_watchdogs",
]
