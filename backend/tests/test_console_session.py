"""D4R3：总控台 session 持久化与 ``GET /api/console/session``。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.api.modules.console as console_api
import app.api.modules.tasks as tasks_api
from app.core import config as config_core
from app.core import fsatomic
from app.core import tasks as tasks_core
from app.core.console import session_store
from app.core.llm import (
    ERROR_CODE_INVALID_KEY,
    FINISH_REASON_STOP,
    ChatResult,
    LlmStreamEvent,
    TokenUsage,
)


class _FakeClient:
    """脚本化替身：分类返回 fallback，正文流按给定事件产出。"""

    def __init__(self, events: Sequence[LlmStreamEvent]) -> None:
        self._events = list(events)
        self.calls = 0

    async def detect_reasoning(self) -> bool:
        return False

    async def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        extra_payload: dict | None = None,
    ) -> ChatResult:
        return ChatResult(
            content='{"intent":"fallback","spellFilter":null}',
            finish_reason=FINISH_REASON_STOP,
            usage=None,
            model="fake",
        )

    async def chat_stream(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        extra_payload: dict | None = None,
    ) -> AsyncIterator[LlmStreamEvent]:
        self.calls += 1
        for event in self._events:
            yield event


class _HangingClient(_FakeClient):
    """先产一个 token，随后挂起等待取消。"""

    async def chat_stream(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        extra_payload: dict | None = None,
    ) -> AsyncIterator[LlmStreamEvent]:
        self.calls += 1
        yield LlmStreamEvent.token(1, "已生成的部分")
        await asyncio.sleep(60)
        yield LlmStreamEvent.done(2, FINISH_REASON_STOP, None)


class _GatedClient(_FakeClient):
    """正文流等待测试显式放行，用于制造「任务中途切档案」窗口。"""

    def __init__(self) -> None:
        super().__init__([])
        self.release = asyncio.Event()

    async def chat_stream(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        extra_payload: dict | None = None,
    ) -> AsyncIterator[LlmStreamEvent]:
        self.calls += 1
        yield LlmStreamEvent.thinking(1, "思考")
        await self.release.wait()
        yield LlmStreamEvent.token(2, "答案")
        yield LlmStreamEvent.done(3, FINISH_REASON_STOP, None)


def _activate(client: TestClient, name: str = "会话档案") -> None:
    assert client.post("/api/system/profiles", json={"name": name}).status_code == 200
    assert client.post("/api/system/profiles/active", json={"name": name}).status_code == 200


def test_session_and_chat_without_profile_return_409(client: TestClient) -> None:
    """无激活档案 → GET session / POST chat 均 409 PROFILE_REQUIRED（⛔ 不静默建档）。"""
    response = client.get("/api/console/session")
    assert response.status_code == 409
    assert response.json()["errorCode"] == "PROFILE_REQUIRED"

    chat = client.post("/api/console/chat", json={"query": "测试"})
    assert chat.status_code == 409
    assert chat.json()["errorCode"] == "PROFILE_REQUIRED"
    assert not config_core.get_save_dir().exists()


def test_session_get_missing_file_returns_empty_list(client: TestClient) -> None:
    """文件不存在 = 200 空列表（不是错误）。"""
    _activate(client)
    response = client.get("/api/console/session")
    assert response.status_code == 200
    assert response.json() == []


def test_done_turn_is_persisted_and_returned(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """done 后追加完整一轮：正文 / thinking / intent / finishReason 均可恢复。"""
    _activate(client)
    fake = _FakeClient(
        [
            LlmStreamEvent.thinking(1, "先思考"),
            LlmStreamEvent.token(2, "回答正文"),
            LlmStreamEvent.done(3, FINISH_REASON_STOP, TokenUsage(3, 4)),
        ]
    )
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: fake)
    monkeypatch.setattr(console_api, "_manager", lambda: manager)
    monkeypatch.setattr(tasks_api, "_manager", lambda: manager)

    created = client.post("/api/console/chat", json={"query": "问题"})
    assert created.status_code == 200
    stream = client.get(f"/api/tasks/{created.json()['taskId']}/events")
    assert "event: done" in stream.text

    messages = client.get("/api/console/session").json()
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "问题"
    assert messages[1]["content"] == "回答正文"
    assert messages[1]["thinking"] == "先思考"
    assert messages[1]["intent"] == "fallback"
    assert messages[1]["finishReason"] == "stop"
    assert messages[1]["aborted"] is False

    raw = session_store.session_path("会话档案").read_text(encoding="utf-8")
    assert '"version": 1' in raw
    assert "问题" in raw and "回答正文" in raw


def test_aborted_turn_persists_partial_text(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """取消：已生成部分落盘并标 aborted（中途崩溃丢当轮为第一期可接受口径）。"""
    _activate(client)
    fake = _HangingClient([])
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: fake)

    async def _scenario() -> None:
        snapshot = manager.create("console_chat", {"query": "取消问题"})
        stream = manager.stream_events(snapshot.task_id)
        first = await anext(stream)
        assert first.event == "token"
        await stream.aclose()
        await manager.cancel(snapshot.task_id)

    asyncio.run(_scenario())

    messages = client.get("/api/console/session").json()
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assistant = messages[1]
    assert assistant["content"] == "已生成的部分"
    assert assistant["finishReason"] == "aborted"
    assert assistant["aborted"] is True


def test_error_turn_is_not_persisted(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """error 终局不追加（失败轮次不污染历史）。"""
    _activate(client)
    fake = _FakeClient(
        [
            LlmStreamEvent.thinking(1, "思考"),
            LlmStreamEvent.error(2, ERROR_CODE_INVALID_KEY, "Key 无效"),
        ]
    )
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: fake)
    monkeypatch.setattr(console_api, "_manager", lambda: manager)
    monkeypatch.setattr(tasks_api, "_manager", lambda: manager)

    created = client.post("/api/console/chat", json={"query": "失败问题"})
    client.get(f"/api/tasks/{created.json()['taskId']}/events")
    assert client.get("/api/console/session").json() == []


def test_profile_snapshot_prevents_cross_profile_write(data_dir: Path) -> None:
    """任务中途切档案：记录仍写创建时快照档案 A，⛔ 不写当前 B。"""
    config_core.create_profile("档案A")
    config_core.create_profile("档案B")
    config_core.set_active_profile("档案A")
    fake = _GatedClient()
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: fake)

    async def _scenario() -> None:
        snapshot = manager.create("console_chat", {"query": "防串台"})
        for _ in range(5):
            await asyncio.sleep(0)
            if fake.calls:
                break
        assert manager.require(snapshot.task_id).params.profile == "档案A"
        config_core.set_active_profile("档案B")
        fake.release.set()
        async for _event in manager.stream_events(snapshot.task_id):
            pass

    asyncio.run(_scenario())

    assert [item["role"] for item in session_store.load_messages("档案A")] == [
        "user",
        "assistant",
    ]
    assert session_store.load_messages("档案B") == []


def test_atomic_write_failure_keeps_old_file(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """原子写失败：旧 session 原样保留，且不残留临时文件。"""
    config_core.create_profile("原子档案")
    session_store.append_messages("原子档案", session_store.build_turn("旧问题", content="旧回答", finish_reason="stop"))
    path = session_store.session_path("原子档案")
    before = path.read_text(encoding="utf-8")

    def _boom(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("simulated replace failure")

    monkeypatch.setattr(fsatomic.os, "replace", _boom)
    with pytest.raises(OSError):
        session_store.append_messages(
            "原子档案", session_store.build_turn("新问题", content="新回答", finish_reason="stop")
        )

    assert path.read_text(encoding="utf-8") == before
    assert [item.name for item in path.parent.iterdir()] == ["session.json"]
