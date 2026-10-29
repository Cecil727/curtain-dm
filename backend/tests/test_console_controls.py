"""会话容量与重新生成：真实 runner、原子文件、HTTP 契约，离线 fake LLM。"""
from __future__ import annotations

import asyncio
import json

import pytest

from app.core import config as config_core, tasks
from app.core.console import chat, session_store as store
from app.core.llm import ChatResult, LlmStreamEvent
import app.api.modules.console as console_api
import app.api.modules.tasks as tasks_api


@pytest.fixture()
def profile(data_dir):
    config_core.create_profile("控制测试")
    config_core.set_active_profile("控制测试")
    return "控制测试"


class FakeClient:
    def __init__(self, mode="success", before_answer=None):
        self.mode = mode
        self.before_answer = before_answer
        self.messages = []

    async def detect_reasoning(self):
        return False

    async def chat(self, messages, **kwargs):
        return ChatResult(content='{"intent":"fallback","spellFilter":null}',
                          finish_reason="stop", usage=None, model="fake")

    async def chat_stream(self, messages, **kwargs):
        self.messages = list(messages)
        if self.before_answer:
            self.before_answer()
        yield LlmStreamEvent.token(1, "新回答")
        if self.mode == "cancel":
            raise asyncio.CancelledError
        if self.mode == "error":
            yield LlmStreamEvent.error(2, "LLM_INVALID_KEY", "测试失败")
        else:
            yield LlmStreamEvent.done(2, "stop", None)


def seed(profile):
    store.append_messages(profile, store.build_turn("前一问", content="前一答"))
    store.append_messages(profile, store.build_turn("最新问题", content="旧回答"))
    return store.load_messages(profile)


def run(profile, fake, timestamp):
    events = []
    async def emit(*event):
        events.append(event)
    asyncio.run(chat.run_console_chat(query="最新问题", profile=profile, client=fake,
        max_tokens=None, emit=emit, retry_of=timestamp))
    return events


def test_retention_migrates_old_file_and_survives_reload(profile):
    path = store.session_path(profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    messages = [m for i in range(125) for m in store.build_turn(str(i), content="答")]
    path.write_text(json.dumps({"version": 1, "messages": messages, "truncatedBefore": 4}), encoding="utf-8")
    result = store.load_messages(profile)
    assert len(result) == 200
    assert result[0]["content"] == "25"
    assert [m["role"] for m in result] == ["user", "assistant"] * 100
    assert json.loads(path.read_text(encoding="utf-8"))["truncatedBefore"] == 54
    assert store.load_messages(profile) == result
    assert len(store.load_history(profile)) == 12  # 模型预算仍为 6 轮


def test_new_turn_drops_oldest_pair_not_half_a_turn(profile):
    store.append_messages(profile, [m for i in range(100) for m in store.build_turn(str(i), content="答")])
    store.append_messages(profile, store.build_turn("100", content="新答"))
    result = store.load_messages(profile)
    assert len(result) == 200
    assert result[0]["content"] == "1"
    assert result[-2]["content"] == "100"


def test_retry_replaces_only_latest_answer_and_excludes_it_from_prompt(profile):
    original = seed(profile)
    fake = FakeClient()
    events = run(profile, fake, original[-1]["timestamp"])
    result = store.load_messages(profile)
    assert [e[0] for e in events] == ["token", "done"]
    assert len(result) == 4 and result[:-1] == original[:-1]
    assert result[-1]["content"] == "新回答"
    assert result[-1]["timestamp"] != original[-1]["timestamp"]
    assert fake.messages[:2] == [{"role": "user", "content": "前一问"}, {"role": "assistant", "content": "前一答"}]
    assert all(m["content"] != "旧回答" for m in fake.messages)
    assert sum(m["content"].count("最新问题") for m in fake.messages) == 1


@pytest.mark.parametrize("mode", ["error", "cancel"])
def test_failed_or_cancelled_retry_keeps_original_file(profile, mode):
    original = seed(profile)
    path = store.session_path(profile)
    before = path.read_bytes()
    if mode == "cancel":
        with pytest.raises(asyncio.CancelledError):
            run(profile, FakeClient(mode), original[-1]["timestamp"])
    else:
        assert run(profile, FakeClient(mode), original[-1]["timestamp"])[-1][0] == "error"
    assert path.read_bytes() == before


def test_stale_retry_rejected_before_model_call(profile):
    original = seed(profile)
    store.append_messages(profile, store.build_turn("新一轮", content="其他回答"))
    fake = FakeClient()
    assert run(profile, fake, original[-1]["timestamp"])[-1][0] == "error"
    assert fake.messages == []
    assert store.load_messages(profile)[-1]["content"] == "其他回答"


def test_concurrent_append_cannot_be_overwritten_by_retry(profile):
    original = seed(profile)
    fake = FakeClient(before_answer=lambda: store.append_messages(profile,
        store.build_turn("并发问题", content="并发回答")))
    events = run(profile, fake, original[-1]["timestamp"])
    assert events[-1][0] == "error"
    assert store.load_messages(profile)[-1]["content"] == "并发回答"
    assert store.load_messages(profile)[-3] == original[-1]


def test_retry_atomic_write_failure_preserves_original(profile, monkeypatch):
    original = seed(profile)
    path = store.session_path(profile)
    before = path.read_bytes()
    def fail(*args):
        raise OSError("simulated write failure")
    monkeypatch.setattr(store, "_atomic_write_text", fail)
    with pytest.raises(OSError):
        store.replace_latest_turn(profile, original[-1]["timestamp"], store.build_turn("最新问题", content="替换"))
    assert path.read_bytes() == before
    events = run(profile, FakeClient(), original[-1]["timestamp"])
    assert events[-1][0] == "error"
    assert "已保留原回答" in events[-1][1]["message"]
    assert path.read_bytes() == before


def test_http_retry_contract_and_stale_target(client, profile, monkeypatch):
    original = seed(profile)
    fake = FakeClient()
    manager = tasks.TaskManager(chat_client_factory=lambda endpoint, page: fake)
    monkeypatch.setattr(console_api, "_manager", lambda: manager)
    monkeypatch.setattr(tasks_api, "_manager", lambda: manager)
    payload = {"query": "最新问题", "retryOf": original[-1]["timestamp"]}
    response = client.post("/api/console/chat", json=payload)
    assert response.status_code == 200
    stream = client.get(f"/api/tasks/{response.json()['taskId']}/events")
    assert "event: done" in stream.text
    result = client.get("/api/console/session").json()
    assert len(result) == 4 and result[-1]["content"] == "新回答"
    assert client.post("/api/console/chat", json=payload).status_code == 422
