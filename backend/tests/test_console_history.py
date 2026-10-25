"""D9R6：总控台历史预算、档案隔离及三路真实 runner（离线 fake client）。"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.core import config as config_core
from app.core.console import chat, prompts, session_store as store
from app.core.console.knowledge import ConsoleKnowledge, EMPTY_CONTEXT_PLACEHOLDER, SpellListing
from app.core.llm import ChatResult, FINISH_REASON_STOP, LlmStreamEvent


@pytest.fixture()
def profile(data_dir: Path) -> str:
    config_core.create_profile("历史甲")
    config_core.set_active_profile("历史甲")
    return "历史甲"


def seed(profile: str, count: int) -> list[dict[str, str]]:
    expected = []
    for index in range(count):
        store.append_messages(profile, store.build_turn(f"问题{index}", content=f"回答{index}"))
        expected.extend([{"role": "user", "content": f"问题{index}"},
                         {"role": "assistant", "content": f"回答{index}"}])
    return expected


class FakeClient:
    def __init__(self, on_classify=None):
        self.calls = []
        self.on_classify = on_classify

    async def chat(self, messages, **kwargs):
        if self.on_classify:
            self.on_classify()
        return ChatResult(content='{"intent":"fallback","spellFilter":null}',
                          finish_reason=FINISH_REASON_STOP, usage=None, model="fake")

    async def chat_stream(self, messages, **kwargs):
        self.calls.append([dict(item) for item in messages])
        yield LlmStreamEvent.token(1, "本轮回复")
        yield LlmStreamEvent.done(2, FINISH_REASON_STOP, None)


def run(profile, fake, query="本轮唯一提问"):
    events = []
    async def emit(*event):
        events.append(event)
    asyncio.run(chat.run_console_chat(query=query, profile=profile, client=fake,
                                     max_tokens=None, emit=emit))
    assert [event[0] for event in events] == ["token", "done"]


@pytest.mark.parametrize("count", [6, 7, 9])
def test_latest_six_complete_turns(profile, count):
    expected = seed(profile, count)
    assert store.load_history(profile) == expected[-12:]
    assert [item["role"] for item in store.load_history(profile)] == ["user", "assistant"] * 6


@pytest.mark.parametrize("characters,expected_turns", [(6000, 2), (6001, 1), (9000, 1)])
def test_character_budget_drops_oldest_whole_turn(profile, characters, expected_turns):
    store.append_messages(profile, store.build_turn("甲" * (characters - 4), content="乙"))
    store.append_messages(profile, store.build_turn("新问", content="答"))
    result = store.load_history(profile)
    assert len(result) == expected_turns * 2
    assert sum(len(item["content"]) for item in result) <= 6000
    assert result[-2:] == [{"role": "user", "content": "新问"}, {"role": "assistant", "content": "答"}]


def test_oversize_newest_turn_drops_all_history(profile):
    seed(profile, 1)
    store.append_messages(profile, store.build_turn("问", content="答" * 6000))
    assert store.load_history(profile) == []


def test_orphans_are_never_spliced_into_turns(profile):
    store.append_messages(profile, [store.assistant_message(content="孤立回答"),
        store.user_message("未回答"), store.user_message("有效问题"),
        store.assistant_message(content="有效答案"), store.user_message("尾部未回答")])
    assert store.load_history(profile) == [{"role": "user", "content": "有效问题"},
                                          {"role": "assistant", "content": "有效答案"}]


def test_projection_excludes_thinking_references_and_metadata(profile):
    store.append_messages(profile, store.build_turn("问", content="答", thinking="秘" * 9000,
        references=[{"docId": "ref"}], intent="fallback", finish_reason="stop"))
    assert store.load_history(profile) == [{"role": "user", "content": "问"},
                                          {"role": "assistant", "content": "答"}]


@pytest.mark.parametrize("tagged", [(0,), (1,), (0, 1)])
def test_task_id_exclusion_drops_whole_turn_before_limit(profile, tagged):
    expected = seed(profile, 6)
    current = store.build_turn("排除本任务", content="重复回复")
    for index in tagged:
        current[index]["taskId"] = "current-task"
    store.append_messages(profile, current)
    assert store.load_history(profile, exclude_task_id="current-task") == expected


@pytest.mark.parametrize("route", ["retrieval", "listing", "fallback"])
@pytest.mark.parametrize("with_history", [False, True])
def test_three_routes_share_history_and_empty_baseline(profile, monkeypatch, route, with_history):
    history = seed(profile, 7)[-12:] if with_history else []
    knowledge = ConsoleKnowledge(hits=(), global_hits=(), module_hits=())
    listing = SpellListing(context="列举上下文", total=0, shown=0, filter_text="测试", rows=())
    outcome = {"retrieval": chat.DictionaryRoute(knowledge=knowledge),
               "listing": chat.DictionaryRoute(listing=listing), "fallback": chat.FallbackRoute()}[route]
    async def resolve(*args, **kwargs):
        return outcome
    monkeypatch.setattr(chat, "resolve_route", resolve)
    timeline = []
    original_load, original_append = store.load_history, store.append_messages
    def load(*args, **kwargs):
        timeline.append("read")
        return original_load(*args, **kwargs)
    def append(*args, **kwargs):
        timeline.append("write")
        return original_append(*args, **kwargs)
    monkeypatch.setattr(store, "load_history", load)
    monkeypatch.setattr(store, "append_messages", append)
    fake = FakeClient()
    run(profile, fake)
    values = {"query": "本轮唯一提问"}
    if route != "fallback":
        values["context"] = listing.context if route == "listing" else EMPTY_CONTEXT_PLACEHOLDER
    template = prompts.TEMPLATE_CONSOLE_FALLBACK if route == "fallback" else prompts.TEMPLATE_CONSOLE_CHAT
    baseline = [{"role": "user", "content": prompts.render_template(template, **values)}]
    assert fake.calls == [history + baseline]
    assert sum(item["content"].count("本轮唯一提问") for item in fake.calls[0]) == 1
    assert timeline == ["read", "write"]
    assert store.load_messages(profile)[-2]["content"] == "本轮唯一提问"


def test_switch_profiles_has_no_cached_history(profile):
    expected = seed(profile, 1)
    config_core.create_profile("历史乙")
    config_core.set_active_profile("历史乙")
    assert store.load_history("历史乙") == []
    store.append_messages("历史乙", store.build_turn("乙的问题", content="乙的回答"))
    other = [{"role": "user", "content": "乙的问题"}, {"role": "assistant", "content": "乙的回答"}]
    assert store.load_history("历史乙") == other
    config_core.set_active_profile(profile)
    assert store.load_history(profile) == expected


def test_deleted_and_recreated_profile_has_no_old_history(profile):
    seed(profile, 2)
    config_core.delete_profile(profile)
    assert store.load_history(profile) == []
    assert not config_core.resolve_profile_path(profile).exists()
    config_core.create_profile(profile)
    assert store.load_history(profile) == []


def test_runner_uses_creation_profile_snapshot_when_active_changes(profile):
    expected = seed(profile, 1)
    config_core.create_profile("历史乙")
    store.append_messages("历史乙", store.build_turn("别的档案", content="不能串入"))
    fake = FakeClient(lambda: config_core.set_active_profile("历史乙"))
    run(profile, fake)
    assert fake.calls[0][:-1] == expected
    assert store.load_messages("历史乙")[-2]["content"] == "别的档案"


def test_next_run_includes_last_run_once(profile):
    fake = FakeClient()
    run(profile, fake, "上一轮唯一提问")
    run(profile, fake, "下一轮唯一提问")
    assert fake.calls[1][:-1] == [{"role": "user", "content": "上一轮唯一提问"},
                                {"role": "assistant", "content": "本轮回复"}]
    assert sum(item["content"].count("下一轮唯一提问") for item in fake.calls[1]) == 1


def test_no_profile_has_no_history(data_dir):
    assert store.load_history(None) == []


def test_implementation_limits_are_configurable_without_settings_change(profile):
    expected = seed(profile, 3)
    assert store.HISTORY_MAX_TURNS == 6 and store.HISTORY_MAX_CHARACTERS == 6000
    assert store.load_history(profile, max_turns=1) == expected[-2:]
    assert store.load_history(profile, max_characters=1) == []
    assert store.load_history(profile, max_turns=0) == []