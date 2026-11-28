"""D6R1：逐角色记忆点切片、确认与契约的 hermetic 回归。"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any, get_args

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.modules import prepare as prepare_api, tasks as tasks_api
from app.core import prepare_source
from app.core import candidates, config as config_core, memory_points, tasks as tasks_core
from app.core.llm import ChatResult, LlmClient, LlmError

PROFILE = "记忆点测试档案"
MODULE = "记忆点测试模组"
SOURCE = "村长藏着村庄地图。学者知道山洞入口。"


@pytest.fixture()
def profile(data_dir: Path) -> str:
    config_core.create_profile(PROFILE)
    config_core.set_active_profile(PROFILE)
    config_core.resolve_profile_path(PROFILE, "modules", MODULE).mkdir(parents=True)
    return PROFILE


def confirmed_candidates(profile: str) -> dict[str, Any]:
    state = candidates.new_state(MODULE, "mod-test", "fake-model", False, [
        {"name": "村长", "summary": "守护村庄"},
        {"name": "学者", "summary": "研究山洞"},
        {"name": "路人", "summary": "不选择"},
    ])
    state["selectedIds"] = [row["id"] for row in state["items"][1:3]]
    state["confirmed"] = True
    candidates.write_state(profile, state)
    return state


def saved_memory(profile: str) -> dict[str, Any]:
    state = memory_points.new_state(MODULE, "mod-test", "fake-model", False, [
        {"characterId": "char-a", "characterName": "村长", "points": [
            {"id": "point-a", "text": "持有地图", "sourceQuote": "村长藏着村庄地图。"},
            {"id": "point-b", "text": "住在村庄", "sourceQuote": "村庄"},
        ]},
        {"characterId": "char-b", "characterName": "学者", "points": [
            {"id": "point-c", "text": "知道入口", "sourceQuote": "学者知道山洞入口。"},
        ]},
    ], [])
    memory_points.write_state(profile, state)
    return state


class FakeClient:
    def __init__(self, outputs: list[str | LlmError | ChatResult]) -> None:
        self.outputs = outputs
        self.prompts: list[str] = []
        self.max_tokens: list[int | None] = []
        self.timeouts: list[float | None] = []
        self.extras: list[dict | None] = []
        self.detect_calls = 0
        self.detected: bool | LlmError = False

    async def detect_reasoning(self) -> bool:
        self.detect_calls += 1
        if isinstance(self.detected, LlmError):
            raise self.detected
        return self.detected

    async def chat(self, messages: Any, *, max_tokens: int | None = None,
                   total_timeout_seconds: float | None = None,
                   extra_payload: dict | None = None) -> ChatResult:
        prompt = messages[0]["content"]
        if prompt.startswith("请独立核验角色记忆点"):
            claims = json.loads(prompt.split("待核验 JSON\n", 1)[1])
            return ChatResult(json.dumps([claim["id"] for claim in claims]), "stop", None, "fake-model")
        self.prompts.append(messages[0]["content"])
        self.max_tokens.append(max_tokens)
        self.timeouts.append(total_timeout_seconds)
        self.extras.append(extra_payload)
        value = self.outputs[min(len(self.prompts) - 1, len(self.outputs) - 1)]
        if isinstance(value, LlmError):
            raise value
        if isinstance(value, ChatResult):
            return value
        return ChatResult(content=value, finish_reason="stop", usage=None, model="fake-model")


async def run(manager: tasks_core.TaskManager) -> tuple[list[tasks_core.TaskEvent], str]:
    snapshot = manager.create("npc_memory_points", {"moduleName": MODULE})
    events = [event async for event in manager.stream_events(snapshot.task_id)]
    return events, snapshot.task_id


def test_template_placeholder_set_and_single_pass() -> None:
    template = memory_points._TEMPLATE_PATH.read_text(encoding="utf-8")
    expected = {"module_name", "character_name", "character_summary", "module_text"}
    assert set(memory_points.TEMPLATE_PLACEHOLDERS) == expected
    assert set(re.findall(r"\{([a-z_]+)\}", template)) == expected
    prompt = memory_points.render_prompt(MODULE, "村长", "摘要", "资料 {character_name}")
    assert MODULE in prompt and "村长" in prompt and "摘要" in prompt
    assert "资料 {character_name}" in prompt


@pytest.mark.parametrize("fenced", [False, True])
def test_parser_fence_valid_and_invalid_rows(fenced: bool) -> None:
    raw = json.dumps([
        {"text": " 持有地图 ", "sourceQuote": "村庄地图"},
        {"text": "", "sourceQuote": "村庄"},
        {"text": "事实", "sourceQuote": " "},
        {"text": 7, "sourceQuote": "村庄"},
        {"text": "事实", "sourceQuote": None},
        "not-row", {"text": "事实"},
        {"text": "捏造", "sourceQuote": "未出现在原文"},
    ], ensure_ascii=False)
    if fenced:
        fence = chr(96) * 3
        raw = fence + "json\n" + raw + "\n" + fence
    points, discarded = memory_points.parse_memory_points(raw, SOURCE)
    assert discarded == 7 and len(points) == 1
    assert points[0]["text"] == "持有地图" and points[0]["sourceQuote"] in SOURCE
    assert re.fullmatch(r"[0-9a-f]{32}", points[0]["id"])
    assert memory_points.parse_memory_points(raw, SOURCE)[0][0]["id"] != points[0]["id"]


@pytest.mark.parametrize("raw", ["broken", "{}", "null", "42"])
def test_parser_rejects_invalid_json_root(raw: str) -> None:
    with pytest.raises(memory_points.MemoryPointParseError):
        memory_points.parse_memory_points(raw)


def test_parser_preserves_verbatim_whitespace_and_empty_list() -> None:
    quote = " A\n B "
    points, discarded = memory_points.parse_memory_points(json.dumps([{"text": "fact", "sourceQuote": quote}]), quote)
    assert points[0]["sourceQuote"] == quote and discarded == 0
    assert memory_points.parse_memory_points("[]") == ([], 0)


def test_structured_parser_accepts_single_fenced_json_and_keeps_quote_verbatim() -> None:
    raw = '\ufeff结果如下。\r\n```json\r\n{"points":[{"text":"持有地图","sourceQuote":"村庄地图"}]}\r\n```'
    points, discarded = memory_points.parse_memory_points(raw, SOURCE)
    assert discarded == 0 and [point["sourceQuote"] for point in points] == ["村庄地图"]
    with pytest.raises(memory_points.MemoryPointParseError, match="唯一"):
        memory_points.parse_memory_points(raw + "\n```json\n{\"points\":[]}\n```", SOURCE)
    assert memory_points.reviewed_points('{"acceptedIds":[1]}', points) == points
    with pytest.raises(memory_points.MemoryPointParseError, match="编号"):
        memory_points.reviewed_points('{"acceptedIds":[true]}', points)


@pytest.mark.parametrize("raw", ["", " \n\t "])
def test_parser_rejects_empty_content(raw: str) -> None:
    with pytest.raises(memory_points.MemoryPointParseError, match="LLM 返回空内容"):
        memory_points.parse_memory_points(raw)


def test_state_atomic_roundtrip_and_failure_preserves_previous(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    original = memory_points.atomic_write_text
    def recording(path: Path, text: str) -> None:
        calls.append(path)
        original(path, text)
    monkeypatch.setattr(memory_points, "atomic_write_text", recording)
    assert memory_points.read_state(profile) is None
    state = saved_memory(profile)
    assert calls == [memory_points.state_path(profile)]
    assert memory_points.read_state(profile) == state
    assert memory_points.state_path(profile).name == "npc_memory_points.json"
    assert memory_points.state_path(profile).read_bytes().startswith(b"{")
    def fail(*_: Any) -> None:
        raise OSError("write failed")
    monkeypatch.setattr(memory_points, "atomic_write_text", fail)
    with pytest.raises(OSError):
        memory_points.update_state(profile, ["point-a"], True)
    assert memory_points.read_state(profile) == state


@pytest.mark.parametrize("removed", [["missing"], ["point-a", "point-a"]])
def test_update_rejects_invalid_point_ids(profile: str, removed: list[str]) -> None:
    before = saved_memory(profile)
    with pytest.raises(memory_points.MemoryPointsInvalidError):
        memory_points.update_state(profile, removed, True)
    assert memory_points.read_state(profile) == before


def test_update_delete_draft_confirm_idempotent(profile: str) -> None:
    saved_memory(profile)
    draft = memory_points.update_state(profile, ["point-b"], False)
    assert not draft["confirmed"] and draft["confirmedAt"] is None
    assert [point["id"] for point in draft["items"][0]["points"]] == ["point-a"]
    assert draft["items"][1]["points"][0]["id"] == "point-c"
    final = memory_points.update_state(profile, [], True)
    assert final["confirmed"] and final["confirmedAt"]
    assert memory_points.update_state(profile, [], True)["confirmedAt"] == final["confirmedAt"]
    assert memory_points.update_state(profile, [], False)["confirmedAt"] is None


@pytest.mark.parametrize("branch", ["missing", "unconfirmed", "empty", "other-module"])
def test_candidates_confirmation_gate(profile: str, branch: str) -> None:
    if branch != "missing":
        state = confirmed_candidates(profile)
        if branch == "unconfirmed":
            state["confirmed"] = False
        elif branch == "empty":
            state["selectedIds"] = []
        else:
            state["moduleName"] = "other"
        candidates.write_state(profile, state)
    with pytest.raises(memory_points.CandidatesNotConfirmedError):
        memory_points.selected_characters(profile, MODULE)


def test_selection_order_zero_skip_and_only_selected(profile: str) -> None:
    state = confirmed_candidates(profile)
    first, second = state["selectedIds"]
    state["selectedIds"] = [second, "npc-zero", first]
    candidates.write_state(profile, state)
    assert [row["id"] for row in memory_points.selected_characters(profile, MODULE)] == [second, first]


def test_task_kind_registry_and_params() -> None:
    assert "npc_memory_points" in get_args(tasks_core.TaskKind)
    assert "npc_memory_points" in tasks_core.TASK_KINDS
    assert "npc_memory_points" in get_args(tasks_api.CreateTaskRequest.model_fields["kind"].annotation)
    params = tasks_core.validate_task_params("npc_memory_points", {"moduleName": " 模组 "})
    assert isinstance(params, tasks_core.NpcMemoryPointsParams) and params.module_name == "模组"
    for body in ({}, {"moduleName": " "}, {"moduleName": []}, {"moduleName": MODULE, "profile": "foreign"}):
        with pytest.raises(tasks_core.TaskInvalidError):
            tasks_core.validate_task_params("npc_memory_points", body)


def test_runner_two_characters_isolated_quotes_truncated_and_config(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    before = confirmed_candidates(profile)
    calls = []
    def source_snapshot(locked: str, module_id: str) -> prepare_source.Snapshot:
        calls.append((locked, module_id))
        return prepare_source.Snapshot(None, (
            prepare_source.Passage("S1", SOURCE, "正文.txt", 1),
            prepare_source.Passage("S2", "村长" + "长" * 110, "正文.txt", 2),
        ))
    monkeypatch.setattr(prepare_source, "read_snapshot", source_snapshot)
    monkeypatch.setattr(prepare_source, "CHARACTER_CHARS", 100)
    fake = FakeClient([
        '[{"text":"村长独有记忆","sourceQuote":"村长藏着村庄地图。"}]',
        '[{"text":"学者独有记忆","sourceQuote":"学者知道山洞入口。"}]',
    ])
    pages = []
    def factory(endpoint: Any, page: str) -> FakeClient:
        pages.append(page)
        return fake
    manager = tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=factory)
    events, task_id = asyncio.run(run(manager))
    state = memory_points.read_state(profile)
    assert state is not None
    assert state["items"][0]["points"][0]["text"] == "村长独有记忆"
    assert state["items"][1]["points"][0]["text"] == "学者独有记忆"
    assert all(point["text"] != "村长独有记忆" for point in state["items"][1]["points"])
    assert all(point["text"] != "学者独有记忆" for point in state["items"][0]["points"])
    assert all(point["sourceQuote"].strip() and point["sourceQuote"] in SOURCE
               for item in state["items"] for point in item["points"])
    assert len(fake.prompts) == 2 and "目标角色：村长" in fake.prompts[0] and "目标角色：学者" in fake.prompts[1]
    assert "村长藏着村庄地图。" in fake.prompts[0] and "村长藏着村庄地图。" not in fake.prompts[1]
    assert "学者知道山洞入口。" in fake.prompts[1] and "学者知道山洞入口。" not in fake.prompts[0]
    assert state["items"][0]["points"][0]["source"] == {"file": "正文.txt", "paragraph": 1}
    assert pages == ["prepare"] and fake.max_tokens == [config_core.load_config().generation.npc_max_tokens] * 2
    assert calls == [(profile, candidates.validate_module(profile, MODULE))]
    assert state["truncated"] and not state["confirmed"] and state["confirmedAt"] is None
    result = events[-1].data["result"]
    assert result == {"itemCount": 2, "characterCount": 2, "failedCount": 0, "truncated": True, "discardedCount": 0}
    progress = [event.data["percent"] for event in events if event.event == "progress"]
    assert progress == sorted(progress) and progress[0] == 5 and progress[-1] == 95
    assert any("角色 1/2" in event.data.get("stage", "") for event in events)
    assert any("角色 2/2" in event.data.get("stage", "") for event in events)
    assert manager.get(task_id).status == "completed"
    assert candidates.read_state(profile) == before


def test_runner_skips_zero_preserves_selected_order(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    state = confirmed_candidates(profile)
    first, second = state["selectedIds"]
    state["selectedIds"] = [second, "npc-zero", first]
    candidates.write_state(profile, state)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    fake = FakeClient(["[]"])
    events, _ = asyncio.run(run(tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)))
    assert len(fake.prompts) == 2 and "目标角色：学者" in fake.prompts[0]
    assert [row["characterId"] for row in memory_points.read_state(profile)["items"]] == [second, first]
    assert events[-1].data["result"]["characterCount"] == 2


@pytest.mark.parametrize("failure", ["parse", "llm"])
def test_runner_failed_character_retries_once_and_finishes_done(profile: str, monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    confirmed_candidates(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    bad = "broken" if failure == "parse" else LlmError("LLM_NETWORK_ERROR", "network failed")
    fake = FakeClient([bad, bad, '[{"text":"知道入口","sourceQuote":"山洞入口"}]'])
    manager = tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)
    events, task_id = asyncio.run(run(manager))
    state = memory_points.read_state(profile)
    assert len(fake.prompts) == 3 and fake.prompts[2] != fake.prompts[1]
    assert (fake.prompts[0] != fake.prompts[1]) == (failure == "parse")
    assert state["failedCharacters"][0]["characterName"] == "村长" and state["failedCharacters"][0]["reason"]
    assert state["items"][0]["characterName"] == "学者"
    assert events[-1].event == "done" and events[-1].data["result"]["failedCount"] == 1
    assert events[-1].data["result"]["characterCount"] == 2 and manager.get(task_id).status == "completed"


def test_runner_retry_recovers_and_counts_discarded(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    confirmed_candidates(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    fake = FakeClient(["broken", '[{"text":"地图","sourceQuote":"村庄地图"}, {"text":"","sourceQuote":"村庄"}]', "[]"])
    events, _ = asyncio.run(run(tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)))
    assert len(fake.prompts) == 3 and events[-1].data["result"]["discardedCount"] == 1
    assert memory_points.read_state(profile)["failedCharacters"] == []


@pytest.mark.parametrize("content", ["", "broken", "[]"])
def test_runner_length_retry_uses_bounded_budget_and_recovers(
    profile: str, monkeypatch: pytest.MonkeyPatch, content: str,
) -> None:
    selected = confirmed_candidates(profile)["selectedIds"]
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    fence = chr(96) * 3
    valid = fence + 'json\n[{"text":"持有地图","sourceQuote":"村庄地图"}]\n' + fence
    fake = FakeClient([
        ChatResult(content=content, finish_reason="length", usage=None, model="fake-model"),
        valid, "[]",
    ])
    parsed = []
    original = memory_points.parse_memory_points
    def recording(raw: str, source: str | None = None) -> tuple[list[dict[str, str]], int]:
        parsed.append(raw)
        return original(raw, source)
    monkeypatch.setattr(memory_points, "parse_memory_points", recording)
    configured = config_core.load_config().generation.npc_max_tokens
    events, _ = asyncio.run(run(tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)))
    state = memory_points.read_state(profile)
    assert fake.max_tokens == [configured, configured * 3, configured]
    assert fake.timeouts == [None, 240.0, None]
    assert fake.prompts[1].startswith("请纠正上一轮的返回格式")
    assert parsed == [valid, "[]"]
    assert [row["characterId"] for row in state["items"]] == selected
    assert state["items"][0]["points"][0]["text"] == "持有地图"
    assert state["items"][0]["points"][0]["sourceQuote"] == "村庄地图"
    assert state["failedCharacters"] == []
    assert events[-1].data["result"] == {
        "itemCount": 1, "characterCount": 2, "failedCount": 0,
        "truncated": False, "discardedCount": 0,
    }


def test_runner_length_twice_records_truncation_without_parsing(
    profile: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    confirmed_candidates(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    def unexpected_parse(*_: Any) -> None:
        pytest.fail("截断响应不得进入解析器")
    monkeypatch.setattr(memory_points, "parse_memory_points", unexpected_parse)
    fake = FakeClient([ChatResult(content="[]", finish_reason="length", usage=None, model="fake-model")])
    configured = config_core.load_config().generation.npc_max_tokens
    manager = tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)
    events, task_id = asyncio.run(run(manager))
    state = memory_points.read_state(profile)
    assert fake.max_tokens == [configured, configured * 3, configured, configured * 3]
    assert fake.timeouts == [None, 240.0, None, 240.0]
    assert state["items"] == [] and len(state["failedCharacters"]) == 2
    assert all(row["reason"] == "首次调用：截断（finish_reason=length）；救济调用：截断（finish_reason=length）"
               for row in state["failedCharacters"])
    assert events[-1].event == "done" and manager.get(task_id).status == "completed"
    assert events[-1].data["result"] == {
        "itemCount": 0, "characterCount": 2, "failedCount": 2,
        "truncated": False, "discardedCount": 0,
    }


@pytest.mark.parametrize("failure", ["parse", "llm"])
def test_runner_non_length_retry_keeps_configured_budget(
    profile: str, monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    confirmed_candidates(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    bad = "broken" if failure == "parse" else LlmError("LLM_NETWORK_ERROR", "network failed")
    fake = FakeClient([bad, '[{"text":"持有地图","sourceQuote":"村庄地图"}]', "[]"])
    configured = config_core.load_config().generation.npc_max_tokens
    events, _ = asyncio.run(run(tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)))
    assert fake.max_tokens == [configured, configured, configured]
    assert (fake.prompts[0] != fake.prompts[1]) == (failure == "parse")
    assert memory_points.read_state(profile)["failedCharacters"] == []
    assert events[-1].data["result"]["itemCount"] == 1


@pytest.mark.parametrize("failure", ["parse", "llm"])
def test_runner_length_retry_failure_uses_final_failure_reason(
    profile: str, monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    confirmed_candidates(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    bad = "broken" if failure == "parse" else LlmError("LLM_NETWORK_ERROR", "network failed")
    fake = FakeClient([
        ChatResult(content="", finish_reason="length", usage=None, model="fake-model"),
        bad, "[]",
    ])
    configured = config_core.load_config().generation.npc_max_tokens
    events, _ = asyncio.run(run(tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)))
    state = memory_points.read_state(profile)
    assert fake.max_tokens == [configured, configured * 3, configured]
    assert fake.timeouts == [None, 240.0, None]
    brief = "提取解析失败：未找到唯一的有效 JSON" if failure == "parse" else "network failed"
    expected = f"首次调用：截断（finish_reason=length）；救济调用：{brief}"
    assert state["failedCharacters"][0]["reason"] == expected
    assert len(state["failedCharacters"]) == 1 and state["items"][0]["characterName"] == "学者"
    assert events[-1].event == "done" and events[-1].data["result"]["failedCount"] == 1


def test_runner_all_failed_still_done(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    confirmed_candidates(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    fake = FakeClient(["broken"])
    events, _ = asyncio.run(run(tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)))
    assert len(fake.prompts) == 4 and events[-1].event == "done"
    assert memory_points.read_state(profile)["items"] == []
    assert events[-1].data["result"]["failedCount"] == 2


def test_runner_cancel_at_character_boundary_keeps_previous_state(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    confirmed_candidates(profile)
    previous = saved_memory(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    class BoundaryClient(FakeClient):
        async def chat(self, messages: Any, *, max_tokens: int | None = None,
                       extra_payload: dict | None = None) -> ChatResult:
            result = await super().chat(messages, max_tokens=max_tokens)
            current = asyncio.current_task()
            assert current is not None
            current.cancel()
            return result
    fake = BoundaryClient(["[]"])
    manager = tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)
    events, task_id = asyncio.run(run(manager))
    assert len(fake.prompts) == 1 and events[-1].event == "done" and events[-1].data["finishReason"] == "aborted"
    assert manager.get(task_id).status == "cancelled"
    assert memory_points.read_state(profile) == previous


def test_runner_locked_profile_and_full_overwrite(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    confirmed_candidates(profile)
    previous = saved_memory(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    config_core.create_profile("其他档案")
    fake = FakeClient(["[]"])
    async def scenario() -> None:
        manager = tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)
        snapshot = manager.create("npc_memory_points", {"moduleName": MODULE})
        config_core.set_active_profile("其他档案")
        assert manager.require(snapshot.task_id).locked_profile == profile
        _ = [event async for event in manager.stream_events(snapshot.task_id)]
    asyncio.run(scenario())
    assert memory_points.read_state(profile) != previous
    assert memory_points.read_state("其他档案") is None


def test_runner_uses_nullable_npc_max_tokens(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    confirmed_candidates(profile)
    config_core.patch_config(config_core.AppConfigPatch.model_validate({"generation": {"npcMaxTokens": None}}))
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    fake = FakeClient(["[]"])
    asyncio.run(run(tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)))
    assert fake.max_tokens == [None, None]


class RecordingManager:
    def __init__(self) -> None:
        self.calls = []
    def create(self, kind: str, params: dict[str, object], *, profile: str | None = None) -> tasks_core.TaskSnapshot:
        self.calls.append((kind, params))
        return tasks_core.TaskSnapshot("memory-task", kind, "pending", "2026-10-06T00:00:00+00:00", None)


def test_api_generate_success_and_get_exists(client: TestClient, profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    confirmed_candidates(profile)
    recorder = RecordingManager()
    monkeypatch.setattr(prepare_api, "_manager", lambda: recorder)
    assert client.get("/api/modules/memory-points").json() == {"exists": False, "state": None}
    response = client.post("/api/modules/memory-points/generate", json={"moduleName": MODULE})
    assert response.status_code == 200 and response.json()["kind"] == "npc_memory_points"
    assert recorder.calls == [("npc_memory_points", {"moduleName": MODULE})]
    state = saved_memory(profile)
    assert client.get("/api/modules/memory-points").json() == {"exists": True, "state": state}


@pytest.mark.parametrize("selected,confirmed", [(True, False), (False, True)])
@pytest.mark.parametrize("generic", [False, True])
def test_api_candidates_gate_409(client: TestClient, profile: str, selected: bool, confirmed: bool, generic: bool) -> None:
    state = confirmed_candidates(profile)
    state["confirmed"] = confirmed
    if not selected:
        state["selectedIds"] = []
    candidates.write_state(profile, state)
    response = client.post("/api/tasks" if generic else "/api/modules/memory-points/generate", json=(
        {"kind": "npc_memory_points", "params": {"moduleName": MODULE}} if generic else {"moduleName": MODULE}))
    assert response.status_code == 409
    assert set(response.json()) == {"errorCode", "message"}
    assert response.json()["errorCode"] == "CANDIDATES_NOT_CONFIRMED"


@pytest.mark.parametrize("generic", [False, True])
def test_api_missing_module_404(client: TestClient, profile: str, generic: bool) -> None:
    response = client.post("/api/tasks" if generic else "/api/modules/memory-points/generate", json=(
        {"kind": "npc_memory_points", "params": {"moduleName": "missing"}} if generic else {"moduleName": "missing"}))
    assert response.status_code == 404 and response.json()["errorCode"] == "MODULE_NOT_FOUND"


@pytest.mark.parametrize("body", [{}, {"moduleName": ""}, {"moduleName": " "}, {"moduleName": []}, {"moduleName": MODULE, "extra": 1}])
def test_api_invalid_generate_422(client: TestClient, profile: str, body: dict[str, Any]) -> None:
    response = client.post("/api/modules/memory-points/generate", json=body)
    assert response.status_code == 422 and response.json()["errorCode"] == "MEMORY_POINTS_INVALID"
    assert set(response.json()) == {"errorCode", "message"}


def test_api_put_delete_and_confirm(client: TestClient, profile: str) -> None:
    response = client.put("/api/modules/memory-points", json={"confirmed": True})
    assert response.status_code == 422 and response.json()["errorCode"] == "MEMORY_POINTS_INVALID"
    saved_memory(profile)
    draft = client.put("/api/modules/memory-points", json={"removedPointIds": ["point-a"], "confirmed": False})
    assert draft.status_code == 200 and draft.json()["confirmedAt"] is None
    assert draft.json()["items"][0]["points"][0]["id"] == "point-b"
    final = client.put("/api/modules/memory-points", json={"confirmed": True})
    assert final.status_code == 200 and final.json()["confirmed"] and final.json()["confirmedAt"]
    assert client.get("/api/modules/memory-points").json()["state"] == final.json()


@pytest.mark.parametrize("body", [{}, {"confirmed": None}, {"confirmed": "true"}, {"confirmed": True, "removedPointIds": [3]}, {"confirmed": True, "removedPointIds": ["missing"]}, {"confirmed": True, "removedPointIds": ["point-a", "point-a"]}])
def test_api_invalid_put_422(client: TestClient, profile: str, body: dict[str, Any]) -> None:
    saved_memory(profile)
    response = client.put("/api/modules/memory-points", json=body)
    assert response.status_code == 422 and response.json()["errorCode"] == "MEMORY_POINTS_INVALID"


def test_api_no_profile_409(client: TestClient) -> None:
    for method, path, body in [("get", "/api/modules/memory-points", None),
                               ("post", "/api/modules/memory-points/generate", {"moduleName": MODULE}),
                               ("put", "/api/modules/memory-points", {"confirmed": True}),
                               ("post", "/api/tasks", {"kind": "npc_memory_points", "params": {"moduleName": MODULE}})]:
        response = client.request(method, path, json=body)
        assert response.status_code == 409 and response.json()["errorCode"] == "PROFILE_REQUIRED"


def test_runner_length_rescue_keeps_nullable_budget(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    confirmed_candidates(profile)
    config_core.patch_config(config_core.AppConfigPatch.model_validate({"generation": {"npcMaxTokens": None}}))
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    fake = FakeClient([ChatResult("", "length", None, "fake"), "[]", "[]"])
    asyncio.run(run(tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)))
    assert fake.max_tokens == [None, None, None]
    assert fake.timeouts == [None, 240.0, None]
    assert memory_points.read_state(profile)["failedCharacters"] == []


@pytest.mark.parametrize("failure,expected", [
    ("timeouts", "首次调用：超时（60 秒）；救济调用：超时（240 秒）"),
    ("timeout_parse", "首次调用：超时（60 秒）；救济调用：提取解析失败：未找到唯一的有效 JSON"),
    ("lengths", "首次调用：截断（completion_tokens=8192，耗时 40.0s，速率约 205 tok/s）；救济调用：截断（completion_tokens=24576，耗时 120.0s，速率约 205 tok/s）"),
    ("sanitized", "首次调用：上游临时故障；救济调用：上游请求失败"),
])
def test_runner_failure_reason_records_both_phases(
    profile: str, monkeypatch: pytest.MonkeyPatch, failure: str, expected: str,
) -> None:
    from app.core.llm import TokenUsage
    from types import SimpleNamespace
    confirmed_candidates(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    clock = iter([0.0, 40.0, 40.0, 160.0, 160.0, 161.0])
    monkeypatch.setattr(tasks_core, "time", SimpleNamespace(perf_counter=lambda: next(clock)))
    timeout = LlmError("LLM_NETWORK_ERROR", "上游请求总超时（60 秒）")
    if failure == "lengths":
        outputs = [ChatResult("", "length", TokenUsage(1, 8192), "fake"),
                   ChatResult("", "length", TokenUsage(1, 24576), "fake")]
    elif failure == "sanitized":
        outputs = [LlmError("LLM_UPSTREAM_ERROR", "上游临时故障", status_code=503),
                   LlmError("LLM_NETWORK_ERROR", "上游请求失败")]
    else:
        outputs = [timeout, timeout if failure == "timeouts" else "broken"]
    fake = FakeClient([*outputs, "[]"])
    events, _ = asyncio.run(run(tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)))
    failed = memory_points.read_state(profile)["failedCharacters"]
    assert set(failed[0]) == {"characterId", "characterName", "reason"}
    assert failed[0]["reason"] == expected
    assert fake.timeouts == [None, 240.0, None]
    assert events[-1].data["result"]["failedCount"] == 1

@pytest.mark.parametrize("reasoning", [True, False, None, "error"])
def test_runner_reasoning_budget_and_single_detection(profile, monkeypatch, reasoning):
    confirmed_candidates(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    config_core.patch_config(config_core.AppConfigPatch.model_validate({
        "llm": {"global": {"reasoningModel": None if reasoning == "error" else reasoning}},
    }))
    fake = FakeClient([ChatResult("", "length", None, "fake-model"), "[]", "[]"])
    fake.detected = LlmError("LLM_NETWORK_ERROR", "offline") if reasoning == "error" else True
    events, _ = asyncio.run(run(tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)))
    assert events[-1].event == "done" and events[-1].data["result"]["failedCount"] == 0
    assert fake.max_tokens == [8192, 24576, 8192]
    assert fake.timeouts == [None, 240.0, None]
    assert fake.detect_calls == (1 if reasoning in (None, "error") else 0)
    json_format = {"response_format": {"type": "json_object"}}
    first = json_format | ({"thinking": {"type": "enabled"}, "reasoning_effort": "low"}
                           if reasoning is True or reasoning is None else {})
    expected = [first, json_format | {"thinking": {"type": "disabled"}}, first]
    assert fake.extras == expected
    assert config_core.load_config().llm.global_.reasoning_model is (None if reasoning == "error" else reasoning is not False)

def test_runner_reasoning_unlimited_no_budget(profile, monkeypatch):
    confirmed_candidates(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    config_core.patch_config(config_core.AppConfigPatch.model_validate({
        "llm": {"global": {"reasoningModel": True}}, "generation": {"npcMaxTokens": None},
    }))
    fake = FakeClient([ChatResult("", "length", None, "fake-model"), "[]", "[]"])
    events, _ = asyncio.run(run(tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)))
    assert events[-1].data["result"]["failedCount"] == 0
    json_format = {"response_format": {"type": "json_object"}}
    assert fake.extras == [json_format, json_format | {"thinking": {"type": "disabled"}}, json_format]
    assert fake.detect_calls == 0


@pytest.mark.parametrize("fault", ["提取", "核验"])
def test_official_deepseek_memory_json_recovers_in_same_stage(profile, client, monkeypatch, fault):
    target = confirmed_candidates(profile)["selectedIds"][0]
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    config_core.patch_config(config_core.AppConfigPatch.model_validate({
        "llm": {"global": {
            "baseUrl": "https://api.deepseek.com/v1", "apiKey": "synthetic",
        }},
    }))
    endpoint = config_core.resolve_endpoint_config("prepare")
    assert endpoint is not None
    assert config_core.set_reasoning_model("prepare", True, endpoint=endpoint)
    payloads = []
    stages = []

    def upstream(request):
        payload = json.loads(request.content)
        payloads.append(payload)
        prompt = payload["messages"][-1]["content"]
        stage = "核验" if "待核验 JSON" in prompt else "提取"
        first = stage not in stages
        stages.append(stage)
        if first and stage == fault:
            content = "   " if stage == "提取" else '{"acceptedIds":["1"]}'
        elif stage == "提取":
            content = '{"points":[{"text":"持有地图","sourceId":"E1","sourceQuote":"村庄地图"}]}'
        else:
            content = '{"acceptedIds":[1]}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]})

    async def scenario():
        manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: LlmClient(
            endpoint, page=page, transport=httpx.MockTransport(upstream),
        ))
        task = manager.create("npc_memory_points", {"moduleName": MODULE, "characterId": target})
        return [event async for event in manager.stream_events(task.task_id)]

    events = asyncio.run(scenario())
    assert stages == (["提取", "提取", "核验"] if fault == "提取" else ["提取", "核验", "核验"])
    assert all(payload["response_format"] == {"type": "json_object"} for payload in payloads)
    repair = payloads[stages.index(fault) + 1]
    assert repair["thinking"] == {"type": "disabled"} and "reasoning_effort" not in repair
    assert "请纠正上一轮的返回格式" in repair["messages"][-1]["content"]
    state = memory_points.read_state(profile)
    assert state["failedCharacters"] == []
    assert state["items"][0]["points"][0]["sourceQuote"] == "村庄地图"
    assert events[-1].data["result"]["failedCount"] == 0

def test_memory_generation_is_bounded_and_preserves_selection_order(profile, monkeypatch):
    chosen = confirmed_candidates(profile)["selectedIds"]
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))

    async def scenario():
        mayor_started = asyncio.Event()
        scholar_finished = asyncio.Event()
        reached = 0
        active = 0
        completion = []

        class Client:
            async def detect_reasoning(self):
                return False

            async def chat(self, messages, **_kwargs):
                nonlocal reached, active
                active += 1
                reached = max(reached, active)
                prompt = messages[0]["content"]
                mayor = "目标角色：村长" in prompt
                if mayor:
                    mayor_started.set()
                    await asyncio.wait_for(scholar_finished.wait(), 1)
                else:
                    await asyncio.wait_for(mayor_started.wait(), 1)
                    scholar_finished.set()
                completion.append("村长" if mayor else "学者")
                active -= 1
                return ChatResult("[]", "stop", None, "fake")

        events, _ = await run(tasks_core.TaskManager(chat_client_factory=lambda *_: Client()))
        assert events[-1].event == "done" and reached == 2, events[-1].data
        assert completion == ["学者", "村长"]
        assert [row["characterId"] for row in memory_points.read_state(profile)["items"]] == chosen
        progress = [event.data["percent"] for event in events if event.event == "progress"]
        assert progress == sorted(progress)

    asyncio.run(scenario())


def test_automatic_character_retry_recovers_short_name_and_preserves_other_points(
    client: TestClient, profile: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    candidates_state = confirmed_candidates(profile)
    candidates_state["memoryPointsEnabled"] = False
    candidates_state["items"][1].update(name="洛兰·雪羽", summary="守着渡口")
    candidates.write_state(profile, candidates_state)
    target, other = candidates_state["selectedIds"]
    quote = "洛兰知道巡逻队已进入旧船坞"
    source = prepare_source.Snapshot(None, (
        prepare_source.Passage("S1", "洛兰·雪羽守着渡口。", "正文.txt", 1),
        prepare_source.Passage("S2", f"{quote}，但不知道谁接应他们。", "正文.txt", 2),
    ))
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: source)
    existing = {
        "characterId": other, "characterName": "学者",
        "points": [{"id": "existing", "text": "知道入口", "sourceQuote": "学者知道山洞入口。"}],
    }
    previous = memory_points.new_state(MODULE, candidates.validate_module(profile, MODULE), "fake", False, [
        {"characterId": target, "characterName": "洛兰·雪羽", "points": []}, existing,
    ], [])
    previous["confirmed"] = True
    memory_points.write_state(profile, previous)
    fake = FakeClient([json.dumps({"points": [
        {"text": "巡逻队已经进入旧船坞", "sourceQuote": quote, "sourceId": "E2"},
    ]}, ensure_ascii=False)])
    manager = tasks_core.TaskManager(chat_client_factory=lambda *_: fake)
    monkeypatch.setattr(prepare_api, "_manager", lambda: manager)
    monkeypatch.setattr(tasks_api, "_manager", lambda: manager)

    response = client.post("/api/modules/memory-points/generate", json={
        "moduleName": MODULE, "characterId": target,
    })
    assert response.status_code == 200
    events = client.get(f"/api/tasks/{response.json()['taskId']}/events").text
    assert "event: done" in events and "event: error" not in events
    assert len(fake.prompts) == 1 and quote in fake.prompts[0]
    assert "谁接应他们" not in fake.prompts[0]
    state = client.get("/api/modules/memory-points").json()["state"]
    assert state["confirmed"] and state["failedCharacters"] == []
    restored, = state["items"][0]["points"]
    assert restored["text"] == "巡逻队已经进入旧船坞" and restored["sourceQuote"] == quote
    assert restored["source"] == {"file": "正文.txt", "paragraph": 2}
    assert state["items"][1] == existing


def test_memory_review_retry_keeps_generated_evidence_and_backs_off(profile, monkeypatch):
    target = confirmed_candidates(profile)["selectedIds"][0]
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))

    async def scenario():
        prompts = []

        class Client:
            async def detect_reasoning(self):
                return False

            async def chat(self, messages, **_kwargs):
                prompt = messages[0]["content"]
                prompts.append(prompt)
                if len(prompts) == 1:
                    return ChatResult('[{"text":"持有地图","sourceQuote":"村庄地图"}]', "stop", None, "fake")
                if len(prompts) == 2:
                    raise LlmError("LLM_UPSTREAM_ERROR", "限流", status_code=429)
                return ChatResult("[1]", "stop", None, "fake")

        started = asyncio.get_running_loop().time()
        manager = tasks_core.TaskManager(chat_client_factory=lambda *_: Client())
        job = manager.create("npc_memory_points", {"moduleName": MODULE, "characterId": target})
        events = [event async for event in manager.stream_events(job.task_id)]
        assert events[-1].data["result"]["itemCount"] == 1
        assert len(prompts) == 3 and prompts[1] == prompts[2] and "待核验 JSON" in prompts[2]
        assert asyncio.get_running_loop().time() - started >= 1

    asyncio.run(scenario())


def test_memory_endpoint_configuration_error_stops_without_retry(profile, monkeypatch):
    confirmed_candidates(profile)
    original = saved_memory(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    fake = FakeClient([LlmError("LLM_INVALID_KEY", "上游拒绝鉴权", status_code=401)])
    manager = tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *_: fake)
    events, _ = asyncio.run(run(manager))
    assert len(fake.prompts) == 1 and events[-1].data["errorCode"] == "LLM_INVALID_KEY"
    assert memory_points.read_state(profile) == original


def test_memory_cancel_waits_for_both_workers_and_preserves_state(profile, monkeypatch):
    confirmed_candidates(profile)
    original = saved_memory(profile)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))

    async def scenario():
        both_started = asyncio.Event()
        started, closed = 0, 0

        class Client:
            async def detect_reasoning(self):
                return False

            async def chat(self, *_args, **_kwargs):
                nonlocal started, closed
                started += 1
                if started == 2:
                    both_started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    closed += 1

        manager = tasks_core.TaskManager(chat_client_factory=lambda *_: Client())
        job = manager.create("npc_memory_points", {"moduleName": MODULE})
        await asyncio.wait_for(both_started.wait(), 2)
        with pytest.raises(config_core.ProfileBusyError):
            manager.create("npc_memory_points", {"moduleName": MODULE})
        assert (await manager.cancel(job.task_id)).status == "cancelled"
        assert closed == 2 and memory_points.read_state(profile) == original

    asyncio.run(scenario())
