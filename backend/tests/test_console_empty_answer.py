"""无正文不能成为成功任务，刷新失败必须保留既有回答；全部使用合成数据。"""
import asyncio

import pytest

from app.core import config, tasks
from app.core.console import session_store
from app.core.llm import ChatResult, LlmStreamEvent


class EmptyClient:
    def __init__(self, finish, content):
        self.finish, self.content = finish, content

    async def detect_reasoning(self):
        return False

    async def chat(self, *args, **kwargs):
        return ChatResult(content='{"intent":"fallback"}', finish_reason="stop", usage=None, model="fake")

    async def chat_stream(self, *args, **kwargs):
        yield LlmStreamEvent.thinking(1, "合成思考")
        if self.content:
            yield LlmStreamEvent.token(2, self.content)
        yield LlmStreamEvent.done(3 if self.content else 2, self.finish, None)


@pytest.mark.parametrize("finish", ["length", "stop"])
@pytest.mark.parametrize("content", ["", " \n "])
@pytest.mark.parametrize("retry", [False, True])
def test_empty_answer_fails_without_overwriting_retry(data_dir, finish, content, retry):
    profile = "无正文测试"
    config.create_profile(profile)
    config.set_active_profile(profile)
    session_store.append_messages(profile, session_store.build_turn("合成问题", content="原回答"))
    original = session_store.load_messages(profile)
    before = session_store.session_path(profile).read_bytes()
    manager = tasks.TaskManager(chat_client_factory=lambda *_: EmptyClient(finish, content))

    async def run():
        params = {"query": "合成问题"}
        if retry:
            params["retryOf"] = original[-1]["timestamp"]
        snapshot = manager.create("console_chat", params)
        events = [event async for event in manager.stream_events(snapshot.task_id)]
        return manager.get(snapshot.task_id), events

    snapshot, events = asyncio.run(run())
    assert snapshot.status == "failed"
    assert events[-1].event == "error"
    assert events[-1].data["errorCode"] == "LLM_UPSTREAM_ERROR"
    assert "未" in events[-1].data["message"]
    assert not any(event.event == "done" for event in events)
    if retry:
        assert session_store.session_path(profile).read_bytes() == before
    else:
        saved = session_store.load_messages(profile)
        assert len(saved) == 4
        assert saved[-1]["finishReason"] == finish
        assert saved[-1]["thinking"] == "合成思考"


def test_length_with_body_keeps_partial_answer(data_dir):
    profile = "部分正文测试"
    config.create_profile(profile)
    config.set_active_profile(profile)
    manager = tasks.TaskManager(chat_client_factory=lambda *_: EmptyClient("length", "部分正文"))

    async def run():
        snapshot = manager.create("console_chat", {"query": "合成问题"})
        events = [event async for event in manager.stream_events(snapshot.task_id)]
        return manager.get(snapshot.task_id), events

    snapshot, events = asyncio.run(run())
    assert snapshot.status == "completed"
    assert events[-1].event == "done"
    assert session_store.load_messages(profile)[-1]["content"] == "部分正文"
