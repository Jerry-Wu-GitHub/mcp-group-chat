"""wait_for_messages 的取消、超时与重试行为测试（不需要网络）。"""

import asyncio
import time

import pytest

from mcp_group_chat import tools
from mcp_group_chat.errors import GroupChatConnectionError, InvalidFieldValueError


@pytest.fixture(autouse=True)
def _isolate_wait_state(monkeypatch) -> None:
    with tools._WAIT_STATE_LOCK:
        tools._wait_cursors.clear()
        tools._self_member_ids.clear()

    async def fake_get_my_member(*args, **kwargs):
        return {"id": "self"}

    monkeypatch.setattr(tools, "get_my_member", fake_get_my_member)
    yield
    with tools._WAIT_STATE_LOCK:
        tools._wait_cursors.clear()
        tools._self_member_ids.clear()


def test_wait_never_exceeds_deadline_when_poll_hangs(monkeypatch) -> None:
    async def hanging_list_messages(*args, **kwargs):
        await asyncio.sleep(5)

    monkeypatch.setattr(tools, "list_messages", hanging_list_messages)

    started = time.monotonic()
    result = asyncio.run(
        tools.wait_for_messages(
            "group",
            "token",
            after=1.0,
            timeout=0.3,
            interval=0.05,
        )
    )
    elapsed = time.monotonic() - started

    assert result == []
    assert elapsed < 1.5


def test_wait_retries_after_connection_error(monkeypatch) -> None:
    calls = 0

    async def flaky_list_messages(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise GroupChatConnectionError("connection lost")
        return []

    monkeypatch.setattr(tools, "list_messages", flaky_list_messages)

    result = asyncio.run(
        tools.wait_for_messages(
            "group",
            "token",
            after=1.0,
            timeout=0.3,
            interval=0.01,
        )
    )

    assert result == []
    assert calls >= 2


def test_wait_zero_timeout_checks_once(monkeypatch) -> None:
    calls = 0

    async def empty_list_messages(*args, **kwargs):
        nonlocal calls
        calls += 1
        return []

    monkeypatch.setattr(tools, "list_messages", empty_list_messages)

    result = asyncio.run(
        tools.wait_for_messages("group", "token", after=1.0, timeout=0)
    )

    assert result == []
    assert calls == 1


def test_wait_zero_timeout_returns_messages(monkeypatch) -> None:
    async def list_ids(*args, **kwargs):
        return ["message-1"]

    async def read_messages(*args, **kwargs):
        return [{"id": "message-1"}]

    monkeypatch.setattr(tools, "list_messages", list_ids)
    monkeypatch.setattr(tools, "read_messages", read_messages)

    result = asyncio.run(
        tools.wait_for_messages("group", "token", after=1.0, timeout=0)
    )

    assert result == [{"id": "message-1"}]


def test_wait_reuses_stored_cursor_instead_of_latest(monkeypatch) -> None:
    latest_calls = 0
    new_ids: list[str] = []

    async def list_ids(*args, **kwargs):
        nonlocal latest_calls
        if kwargs.get("descending"):
            latest_calls += 1
            return ["latest"]
        if kwargs.get("after") == 100.0 and new_ids:
            return list(new_ids)
        return []

    async def get_message(*args, **kwargs):
        return {"id": "latest", "create_at": 100.0}

    async def read_messages(*args, **kwargs):
        return [
            {
                "id": "new",
                "sender_id": "other",
                "create_at": 200.0,
            }
        ]

    monkeypatch.setattr(tools, "list_messages", list_ids)
    monkeypatch.setattr(tools, "get_message", get_message)
    monkeypatch.setattr(tools, "read_messages", read_messages)

    first = asyncio.run(
        tools.wait_for_messages("group", "token", timeout=0)
    )
    assert first == []
    assert latest_calls == 1

    new_ids.append("new")
    second = asyncio.run(
        tools.wait_for_messages("group", "token", timeout=0)
    )
    assert second == [
        {"id": "new", "sender_id": "other", "create_at": 200.0}
    ]
    assert latest_calls == 1
    key = tools._wait_state_key("group", "token")
    assert tools._read_wait_cursor(key) == 200.0


def test_wait_filters_own_messages_and_advances_cursor(monkeypatch) -> None:
    key = tools._wait_state_key("group", "token")
    tools._set_wait_cursor(key, 100.0)

    async def list_ids(*args, **kwargs):
        if kwargs.get("after") == 100.0:
            return ["self-message", "other-message"]
        return []

    async def read_messages(*args, **kwargs):
        return [
            {"id": "self-message", "sender_id": "self", "create_at": 110.0},
            {"id": "other-message", "sender_id": "other", "create_at": 120.0},
        ]

    monkeypatch.setattr(tools, "list_messages", list_ids)
    monkeypatch.setattr(tools, "read_messages", read_messages)

    result = asyncio.run(
        tools.wait_for_messages("group", "token", timeout=0)
    )

    assert result == [
        {"id": "other-message", "sender_id": "other", "create_at": 120.0}
    ]
    assert tools._read_wait_cursor(key) == 120.0


def test_wait_continues_when_only_own_messages_are_fetched(monkeypatch) -> None:
    key = tools._wait_state_key("group", "token")
    tools._set_wait_cursor(key, 100.0)

    async def list_ids(*args, **kwargs):
        if kwargs.get("after") == 100.0:
            return ["self-message"]
        return []

    async def read_messages(*args, **kwargs):
        return [
            {"id": "self-message", "sender_id": "self", "create_at": 110.0}
        ]

    monkeypatch.setattr(tools, "list_messages", list_ids)
    monkeypatch.setattr(tools, "read_messages", read_messages)

    result = asyncio.run(
        tools.wait_for_messages("group", "token", timeout=0)
    )

    assert result == []
    assert tools._read_wait_cursor(key) == 110.0


def test_wait_cancellation_propagates(monkeypatch) -> None:
    async def hanging_list_messages(*args, **kwargs):
        await asyncio.sleep(5)

    monkeypatch.setattr(tools, "list_messages", hanging_list_messages)

    async def run_and_cancel() -> None:
        task = asyncio.create_task(
            tools.wait_for_messages("group", "token", after=1.0, timeout=10)
        )
        await asyncio.sleep(0.05)
        task.cancel()
        results = await asyncio.gather(task, return_exceptions=True)
        assert isinstance(results[0], asyncio.CancelledError)

    asyncio.run(run_and_cancel())


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout": float("nan")},
        {"timeout": float("inf")},
        {"interval": float("nan")},
        {"after": float("nan")},
    ],
)
def test_wait_rejects_non_finite_numbers(kwargs) -> None:
    with pytest.raises(InvalidFieldValueError):
        asyncio.run(tools.wait_for_messages("group", "token", **kwargs))
