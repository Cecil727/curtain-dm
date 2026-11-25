"""D6R2 任务与两 HTTP 创建面回归，全部假 client，零真实网络。"""
from __future__ import annotations

import asyncio
import copy
import json
from types import SimpleNamespace

import pytest

from app.api.modules import npc as npc_api, prepare as prepare_api, tasks as tasks_api
from app.core import prepare_source
from app.core import candidates, config as config_core, memory_points, npc_roster, tasks as tasks_core
from app.core.llm import ChatResult, LlmError
from test_memory_points import FakeClient
from test_npc_roster import MODULE, memory_for, seed_id, setup_roster

CARD = '{"name":"村长","description":"守护村庄","first_mes":""}'
SOURCE = "村长藏着村庄地图。学者知道山洞入口。"


def patch(payload):
    return config_core.patch_config(config_core.AppConfigPatch.model_validate(payload))


async def assemble(manager, character_id):
    task = manager.create("npc_assembly", {"characterId": character_id})
    return [event async for event in manager.stream_events(task.task_id)], task.task_id


def fake_manager(monkeypatch, outputs):
    fake = FakeClient(outputs)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    return tasks_core.TaskManager(memory_point_concurrency=1, chat_client_factory=lambda *args: fake), fake


def test_runner_success_snapshot_result_and_locked_profile(setup_roster, monkeypatch):
    profile, state = setup_roster
    memory = memory_for(profile, state)
    manager, fake = fake_manager(monkeypatch, [CARD])
    async def scenario():
        task = manager.create("npc_assembly", {"characterId": state["selectedIds"][0]})
        config_core.create_profile("另一个档案")
        config_core.set_active_profile("另一个档案")
        return [event async for event in manager.stream_events(task.task_id)]
    events = asyncio.run(scenario())
    assert events[-1].event == "done"
    result = events[-1].data["result"]
    assert set(result) == {"npcId", "characterId", "name", "origin", "pointCount"}
    assert result["pointCount"] == 1 and result["origin"] == "generated"
    item = npc_roster.read_state(profile)["items"][0]
    assert item["npcId"] == result["npcId"] and item["card"]["name"] == "村长" and item["card"]["description"]
    assert item["points"] == memory["items"][0]["points"]
    assert npc_roster.read_state("另一个档案") is None
    progress = [event.data["percent"] for event in events if event.event == "progress"]
    assert progress == sorted(progress) and fake.max_tokens == [8192]
    assert "村长藏着村庄地图。" in fake.prompts[0] and "学者知道山洞入口。" not in fake.prompts[0]


@pytest.mark.parametrize("budget", [1000, None])
def test_length_rescue_recomputes_thinking_budget(setup_roster, monkeypatch, budget):
    _, state = setup_roster
    patch({"generation": {"npcMaxTokens": budget}})
    endpoint = config_core.LlmEndpointConfig(base_url="https://api.deepseek.com/v1", api_key="fake-" + "credential",
                                            model="fake-model", reasoning_model=True)
    monkeypatch.setattr(config_core, "resolve_endpoint_config", lambda page: endpoint.model_copy(deep=True))
    manager, fake = fake_manager(monkeypatch, [
        ChatResult(content="", finish_reason="length", usage=None, model="fake"), CARD,
    ])
    events, _ = asyncio.run(assemble(manager, state["selectedIds"][0]))
    assert events[-1].event == "done"
    assert fake.max_tokens == [budget, budget * 3 if budget else None]
    assert fake.timeouts == [None, 240]
    assert fake.extras == ([{"thinking": {"type": "enabled"}, "reasoning_effort": "low"}, {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}] if budget else [None, None])
    assert fake.detect_calls == 0


@pytest.mark.parametrize("first,last,expected", [
    ("parse", "parse", "LLM_UPSTREAM_ERROR"), ("length", "length", "LLM_UPSTREAM_ERROR"),
    ("llm", "llm", "LLM_NETWORK_ERROR"), ("length", "parse", "LLM_UPSTREAM_ERROR"),
])
def test_two_failures_error_terminal_with_two_phase_reason(setup_roster, monkeypatch, first, last, expected):
    profile, state = setup_roster
    def output(kind):
        if kind == "length":
            return ChatResult(content=CARD, finish_reason="length", usage=None, model="fake")
        if kind == "llm":
            return LlmError("LLM_NETWORK_ERROR", "network failure")
        return "broken"
    manager, fake = fake_manager(monkeypatch, [output(first), output(last)])
    events, task_id = asyncio.run(assemble(manager, state["selectedIds"][0]))
    assert events[-1].event == "error" and events[-1].data["errorCode"] == expected
    assert "首次调用" in events[-1].data["message"] and "救济调用" in events[-1].data["message"]
    assert not any(event.event == "done" for event in events)
    assert manager.get(task_id).status == "failed" and len(fake.prompts) == 2
    assert npc_roster.read_state(profile) is None
    if first != "length":
        assert fake.max_tokens == [8192, 8192]


def test_detection_failure_private_cache_not_persisted(setup_roster, monkeypatch):
    profile, state = setup_roster
    patch({"llm": {"global": {"baseUrl": "https://api.deepseek.com/v1",
        "apiKey": "fake-" + "credential", "model": "fake-model"}}})
    before = config_core.load_config().llm.global_.reasoning_model
    manager, fake = fake_manager(monkeypatch, ["broken", CARD])
    fake.detected = LlmError("LLM_NETWORK_ERROR", "detect failure")
    events, _ = asyncio.run(assemble(manager, state["selectedIds"][0]))
    assert events[-1].event == "done" and npc_roster.read_state(profile)
    assert fake.detect_calls == 1 and fake.extras == [None, None]
    assert config_core.load_config().llm.global_.reasoning_model == before


def test_cancel_aborted_without_roster(setup_roster, monkeypatch):
    profile, state = setup_roster
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    async def scenario():
        entered = asyncio.Event()
        class Blocking:
            async def detect_reasoning(self):
                return False

            async def chat(self, *args, **kwargs):
                entered.set()
                await asyncio.Event().wait()
        manager = tasks_core.TaskManager(chat_client_factory=lambda *args: Blocking())
        task = manager.create("npc_assembly", {"characterId": state["selectedIds"][0]})
        await asyncio.wait_for(entered.wait(), timeout=5)
        await manager.cancel(task.task_id)
        return [event async for event in manager.stream_events(task.task_id)]
    events = asyncio.run(scenario())
    assert events[-1].event == "done" and events[-1].data["finishReason"] == "aborted"
    assert npc_roster.read_state(profile) is None


@pytest.mark.parametrize("endpoint", ["generate", "preset", "generic"])
@pytest.mark.parametrize("gate,status,code", [
    ("missing", 409, "CANDIDATES_NOT_CONFIRMED"), ("unconfirmed", 409, "CANDIDATES_NOT_CONFIRMED"),
    ("unselected", 409, "CANDIDATES_NOT_CONFIRMED"), ("unknown", 404, "CHARACTER_NOT_FOUND"),
    ("zero-duplicate", 409, "NPC_ALREADY_ASSEMBLED"), ("duplicate", 409, "NPC_ALREADY_ASSEMBLED"),
    ("mismatch", 409, "CANDIDATES_NOT_CONFIRMED"), ("archive-missing", 404, "MODULE_NOT_FOUND"),
])
def test_create_gates_all_entrypoints(setup_roster, client, monkeypatch, endpoint, gate, status, code):
    profile, state = setup_roster
    character_id = state["selectedIds"][0]
    if gate == "missing":
        candidates.state_path(profile).unlink()
    elif gate == "unconfirmed":
        state["confirmed"] = False
    elif gate == "unselected":
        character_id = state["items"][3]["id"]
    elif gate == "unknown":
        character_id = "unknown"
    elif gate == "zero-duplicate":
        character_id = "npc-zero"
        npc_roster.assemble_preset(profile, character_id, seed_id())
    elif gate == "duplicate":
        npc_roster.assemble_preset(profile, character_id, seed_id())
    elif gate == "mismatch":
        state["moduleId"] = "foreign"
    elif gate == "archive-missing":
        state["moduleName"] = "missing"
    if gate != "missing":
        candidates.write_state(profile, state)
    manager = tasks_core.TaskManager()
    monkeypatch.setattr(npc_api, "_manager", lambda: manager)
    monkeypatch.setattr(tasks_api, "_manager", lambda: manager)
    if endpoint == "generic":
        response = client.post("/api/tasks", json={"kind": "npc_assembly", "params": {"characterId": character_id}})
    else:
        body = {"characterId": character_id}
        if endpoint == "preset":
            body["presetCharacterId"] = seed_id()
        response = client.post("/api/npc/assemble-" + endpoint, json=body)
    assert response.status_code == status and response.json()["errorCode"] == code
    assert set(response.json()) == {"errorCode", "message"}


def test_preset_http_roster_and_missing_preset(setup_roster, client):
    profile, state = setup_roster
    memory = memory_for(profile, state)
    missing = client.post("/api/npc/assemble-preset", json={"characterId": state["selectedIds"][0], "presetCharacterId": "missing"})
    assert missing.status_code == 404 and missing.json()["errorCode"] == "PRESET_NOT_FOUND"
    assert npc_roster.read_state(profile) is None
    result = client.post("/api/npc/assemble-preset", json={"characterId": state["selectedIds"][0], "presetCharacterId": seed_id()})
    assert result.status_code == 200 and result.json()["item"]["points"] == memory["items"][0]["points"]
    from app.core.presets import library as preset_library
    assert result.json()["item"]["card"] == preset_library.load_library().find_character(seed_id()).card
    assert client.get("/api/npc/roster").json()["state"]["items"] == [result.json()["item"]]


def test_generate_http_and_generic_dispatch(setup_roster, client, monkeypatch):
    profile, state = setup_roster
    manager, fake = fake_manager(monkeypatch, [CARD])
    monkeypatch.setattr(npc_api, "_manager", lambda: manager)
    monkeypatch.setattr(tasks_api, "_manager", lambda: manager)
    for character_id, path in zip(state["selectedIds"], ["/api/npc/assemble-generate", "/api/tasks"]):
        body = {"characterId": character_id}
        response = client.post(path, json=body if path != "/api/tasks" else {"kind": "npc_assembly", "params": body})
        assert response.status_code == 200 and response.json()["kind"] == "npc_assembly"
        stream = client.get("/api/tasks/" + response.json()["taskId"] + "/events").text
        assert "event: done" in stream and "event: error" not in stream
    assert len(npc_roster.read_state(profile)["items"]) == 2 and len(fake.prompts) == 2


def test_roster_empty_and_profile_required(data_dir, client):
    assert client.get("/api/npc/roster").status_code == 409
    assert client.post("/api/npc/assemble-generate", json={"characterId": "a"}).json()["errorCode"] == "PROFILE_REQUIRED"
    assert client.post("/api/npc/assemble-preset", json={"characterId": "a", "presetCharacterId": "b"}).status_code == 409
    config_core.create_profile("empty")
    config_core.set_active_profile("empty")
    assert client.get("/api/npc/roster").json() == {"exists": False, "state": None}


@pytest.mark.parametrize("generic", [False, True])
def test_single_character_invalid_rejected(setup_roster, client, generic):
    _, state = setup_roster
    for character_id in ["missing", "npc-zero", state["items"][3]["id"]]:
        body = {"moduleName": MODULE, "characterId": character_id}
        response = client.post("/api/tasks" if generic else "/api/modules/memory-points/generate",
            json={"kind": "npc_memory_points", "params": body} if generic else body)
        assert response.status_code == 404 and response.json()["errorCode"] == "CHARACTER_NOT_FOUND"


def test_single_character_merge_preserves_others_and_roster(setup_roster, monkeypatch):
    profile, state = setup_roster
    previous = memory_for(profile, state)
    first, second = state["selectedIds"]
    npc_roster.assemble_preset(profile, first, seed_id())
    npc_roster.assemble_preset(profile, second, seed_id())
    roster_bytes = npc_roster.state_path(profile).read_bytes()
    other_bytes = json.dumps(previous["items"][0], ensure_ascii=False).encode()
    manager, fake = fake_manager(monkeypatch, ['[{"text":"新入口","sourceQuote":"学者知道山洞入口。"}]'])
    async def scenario():
        task = manager.create("npc_memory_points", {"moduleName": MODULE, "characterId": second})
        return [event async for event in manager.stream_events(task.task_id)]
    events = asyncio.run(scenario())
    saved = memory_points.read_state(profile)
    assert saved["confirmed"] is False and saved["confirmedAt"] is None
    assert json.dumps(saved["items"][0], ensure_ascii=False).encode() == other_bytes
    assert saved["items"][1]["points"] != previous["items"][1]["points"]
    assert saved["items"][1]["points"][0]["text"] == "新入口"
    assert len(fake.prompts) == 1
    assert events[-1].data["result"] == {"itemCount": 1, "characterCount": 1, "failedCount": 0,
                                       "truncated": False, "discardedCount": 0}
    assert npc_roster.state_path(profile).read_bytes() == roster_bytes


@pytest.mark.parametrize("failed", [False, True])
def test_single_merge_appends_missing_target_and_replaces_failure(setup_roster, monkeypatch, failed):
    profile, state = setup_roster
    memory = memory_for(profile, state)
    target = state["selectedIds"][1]
    memory["items"] = memory["items"][:1]
    memory["failedCharacters"] = [{"characterId": target, "characterName": "学者", "reason": "旧失败"}]
    memory_points.write_state(profile, memory)
    manager, _ = fake_manager(monkeypatch, ["bad" if failed else "[]"])
    async def scenario():
        task = manager.create("npc_memory_points", {"moduleName": MODULE, "characterId": target})
        return [event async for event in manager.stream_events(task.task_id)]
    events = asyncio.run(scenario())
    saved = memory_points.read_state(profile)
    assert saved["items"][0] == memory["items"][0]
    assert len(saved["items"]) == (1 if failed else 2)
    assert len(saved["failedCharacters"]) == (1 if failed else 0)
    assert events[-1].data["result"]["characterCount"] == 1


def test_whole_generation_bytes_unchanged_without_character_id(setup_roster, monkeypatch):
    profile, state = setup_roster
    memory_for(profile, state)
    monkeypatch.setattr(memory_points, "utc_now_iso", lambda: "2026-10-10T00:00:00Z")
    monkeypatch.setattr(memory_points, "uuid4", lambda: SimpleNamespace(hex="fixed-point"))
    manager, fake = fake_manager(monkeypatch, [
        '[{"text":"地图","sourceQuote":"村长藏着村庄地图。"}]',
        '[{"text":"入口","sourceQuote":"学者知道山洞入口。"}]',
    ])
    async def scenario():
        task = manager.create("npc_memory_points", {"moduleName": MODULE})
        return [event async for event in manager.stream_events(task.task_id)]
    events = asyncio.run(scenario())
    expected = memory_points.new_state(MODULE, state["moduleId"], "fake-model", False, [
        {"characterId": state["selectedIds"][0], "characterName": "村长", "points": [
            {"id": "fixed-point", "text": "地图", "sourceQuote": "村长藏着村庄地图。",
             "source": {"file": "正文.txt", "paragraph": 1}}]},
        {"characterId": state["selectedIds"][1], "characterName": "学者", "points": [
            {"id": "fixed-point", "text": "入口", "sourceQuote": "学者知道山洞入口。",
             "source": {"file": "正文.txt", "paragraph": 1}}]},
    ], [])
    assert memory_points.state_path(profile).read_bytes() == (json.dumps(expected, ensure_ascii=False, indent=2) + "\n").encode()
    assert len(fake.prompts) == 2 and events[-1].data["result"]["characterCount"] == 2
