"""日志配置与参数脱敏的单元测试。"""

import asyncio
import inspect
import logging
import sys

from mcp_group_chat.logging_setup import (
    _safe_value,
    _thread_stacks_report,
    _write_stall_report,
    configure_logging,
    instrument_tool,
    shutdown_logging,
)


def test_safe_value_redacts_token_and_limits_text() -> None:
    assert _safe_value("token", "secret") == "<redacted>"
    assert _safe_value("access_token", "secret") == "<redacted>"
    assert _safe_value("text", "hello") == "str(len=5)"
    assert _safe_value("message_ids", ["a", "b"]) == "list(len=2)"
    summary = _safe_value("updates", {"name": "new-name"})
    assert "new-name" not in summary
    assert "name" in summary


def test_configure_logging_writes_file(tmp_path) -> None:
    path = configure_logging(force=True, log_file=tmp_path / "test.log")
    try:
        target = logging.getLogger("mcp_group_chat.test")
        target.info("hello-from-test")
        logging.getLogger("mcp_group_chat").info("package-log")
        for handler in logging.getLogger("mcp_group_chat").handlers:
            handler.flush()
        text = path.read_text(encoding="utf-8")
        assert "logging.start" in text
        assert "hello-from-test" in text
        assert "package-log" in text
    finally:
        shutdown_logging()


def test_stderr_logging_disabled_by_default(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("GROUP_CHAT_LOG_STDERR_LEVEL", raising=False)
    configure_logging(force=True, log_file=tmp_path / "test.log")
    try:
        package_handlers = logging.getLogger("mcp_group_chat").handlers
        root_handlers = logging.getLogger().handlers
        for handler in [*package_handlers, *root_handlers]:
            assert getattr(handler, "stream", None) is not sys.stderr
    finally:
        shutdown_logging()


def test_stall_report_contains_thread_stack() -> None:
    report = _thread_stacks_report("test-stall")
    assert "test-stall" in report
    assert "MainThread" in report
    assert "test_logging.py" in report


def test_stall_report_is_written_directly(monkeypatch, tmp_path) -> None:
    path = tmp_path / "test.stalls.log"
    monkeypatch.setenv("GROUP_CHAT_LOG_STALL_FILE", str(path))
    _write_stall_report("direct-stall-report\n")
    assert "direct-stall-report" in path.read_text(encoding="utf-8")


def test_instrument_tool_preserves_metadata() -> None:
    async def dummy(group_id: str, token: str, timeout: float = 1.0):
        """Dummy tool."""
        await asyncio.sleep(0)
        return {"id": group_id}

    wrapped = instrument_tool(dummy)

    assert wrapped.__name__ == "dummy"
    assert wrapped.__doc__ == "Dummy tool."
    assert list(inspect.signature(wrapped).parameters) == [
        "group_id",
        "token",
        "timeout",
    ]
    assert asyncio.run(wrapped("group-1", "secret", timeout=2)) == {
        "id": "group-1"
    }
