"""D5R3 候选提取 hermetic 契约。"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.modules import prepare as prepare_api
from app.core import prepare_source
from app.core import candidates, config as config_core, tasks as tasks_core
from app.core.llm import ChatResult
from app.core.rag import store
from app.db import db_connect

PROFILE = "候选测试档案"
MODULE = "绿龙测试模组"


@pytest.fixture()
def profile(data_dir: Path) -> str:
    config_core.create_profile(PROFILE)
    config_core.set_active_profile(PROFILE)
    config_core.resolve_profile_path(PROFILE, "modules", MODULE).mkdir(parents=True)
    return PROFILE


def _state(profile: str) -> dict[str, Any]:
    state = candidates.new_state(MODULE, "mod-test", "fake-model", False, [
        {"name": "村长", "summary": "推动剧情"}, {"name": "学者", "summary": "提供线索"},
    ])
    candidates.write_state(profile, state)
    return state


def test_template_placeholders() -> None:
    assert candidates.TEMPLATE_PLACEHOLDERS == ("module_name", "module_text")
    prompt = candidates.render_prompt(MODULE, "村长守护村庄")
    assert MODULE in prompt and "村长守护村庄" in prompt
    assert "{module_name}" not in prompt and "{module_text}" not in prompt


def test_parser_fence_zero_and_shapes() -> None:
    fence = chr(96) * 3
    rows = candidates.parse_candidates(
        fence + 'json\n[{"name":"0 号","summary":"重复"},{"name":"村长","summary":"重要"}]\n' + fence
    )
    assert rows == [{"name": "村长", "summary": "重要"}]
    for raw in ('{"name":"村长"}', '[{"name":" ","summary":"空"}]'):
        with pytest.raises(candidates.CandidateParseError):
            candidates.parse_candidates(raw)


def test_prepare_batches_cover_last_passage() -> None:
    passages = tuple(prepare_source.Passage(f"S{index}", "甲" * 2000, "长篇.txt", index)
                     for index in range(1, 60))
    batches = list(prepare_source.batches(passages))
    assert [passage for batch in batches for passage in batch] == list(passages)
    assert all(len(prepare_source.render(batch)) <= prepare_source.BATCH_CHARS for batch in batches)


def test_chunk_enumeration_order_and_scope(profile: str) -> None:
    with db_connect("module_kb", profile=profile) as conn:
        conn.execute("CREATE TABLE documents(doc_id TEXT, title_path TEXT, meta TEXT)")
        conn.execute("CREATE TABLE chunks(doc_id TEXT, ordinal INTEGER, content TEXT)")
        for doc, title, module in [("b", "二", "mod-test"), ("a", "一", "mod-test"), ("c", "外", "other")]:
            conn.execute("INSERT INTO documents VALUES (?,?,?)", (doc, title, json.dumps({"module_id": module})))
        for doc, ordinal, content in [("b",0,"乙"),("a",1,"甲二"),("a",0,"甲一"),("c",0,"外部")]:
            conn.execute("INSERT INTO chunks VALUES (?,?,?)", (doc, ordinal, content))
    assert store.list_module_chunks(profile, "mod-test") == [
        ("一", "甲一"), ("一", "甲二"), ("二", "乙"),
    ]


def test_state_selection_and_idempotence(profile: str) -> None:
    state = _state(profile)
    first, second = [item["id"] for item in state["items"][1:]]
    updated = candidates.update_state(profile, [second], [first], True)
    assert updated["selectedIds"] == [first] and updated["confirmedAt"]
    assert len(updated["items"]) == 2 and updated["items"][0]["id"] == "npc-zero"
    again = candidates.update_state(profile, [], [first], True)
    assert again["confirmedAt"] == updated["confirmedAt"]
    assert candidates.read_state(profile) == again
    assert candidates.state_path(profile).read_bytes().startswith(b"{")


@pytest.mark.parametrize("removed,selected", [
    (["npc-zero"], []), (["missing"], []), ([], ["missing"]),
])
def test_invalid_ids(profile: str, removed: list[str], selected: list[str]) -> None:
    _state(profile)
    with pytest.raises(candidates.CandidatesInvalidError):
        candidates.update_state(profile, removed, selected, True)


def test_selected_removed_and_duplicates(profile: str) -> None:
    state = _state(profile)
    target = state["items"][1]["id"]
    for removed, selected in [([target], [target]), ([], [target, target])]:
        with pytest.raises(candidates.CandidatesInvalidError):
            candidates.update_state(profile, removed, selected, True)


def test_missing_state(profile: str) -> None:
    with pytest.raises(candidates.CandidatesInvalidError, match="尚未提取"):
        candidates.update_state(profile, [], [], True)


class FakeClient:
    def __init__(self, outputs: list[str]) -> None:
        self.outputs = outputs
        self.calls = 0
        self.max_tokens: list[int | None] = []
        self.extras: list[dict | None] = []

    async def detect_reasoning(self) -> bool:
        return False

    async def chat(self, messages: Any, *, max_tokens: int | None = None,
                   extra_payload: dict | None = None) -> ChatResult:
        self.max_tokens.append(max_tokens)
        self.extras.append(extra_payload)
        content = self.outputs[min(self.calls, len(self.outputs)-1)]
        self.calls += 1
        return ChatResult(content=content, finish_reason="stop", usage=None, model="fake-model")


async def _run(manager: tasks_core.TaskManager) -> tuple[list[tasks_core.TaskEvent], str]:
    snap = manager.create("npc_candidates", {"moduleName": MODULE})
    return [event async for event in manager.stream_events(snap.task_id)], snap.task_id


def test_runner_success_and_reextract_overwrites(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", "村长与学者", "正文.txt", 1),)))
    fake = FakeClient(['[{"name":"村长","summary":"守护村庄"}]'])
    manager = tasks_core.TaskManager(chat_client_factory=lambda *_: fake)
    events, task_id = asyncio.run(_run(manager))
    state = candidates.read_state(profile)
    assert state is not None and state["items"][0]["id"] == "npc-zero"
    assert state["items"][0]["pinned"] is True and state["items"][1]["name"] == "村长"
    assert events[-1].event == "done" and events[-1].data["result"]["itemCount"] == 1
    assert [event.data["percent"] for event in events if event.event == "progress"] == [5,15,30,85,95]
    assert manager.get(task_id).status == "completed"
    candidates.update_state(profile, [], [state["items"][1]["id"]], True)
    asyncio.run(_run(manager))
    overwritten = candidates.read_state(profile)
    assert overwritten is not None and overwritten["selectedIds"] == []
    assert overwritten["confirmed"] is False and overwritten["items"][1]["id"] != state["items"][1]["id"]


def test_runner_retries_fence(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", "正文。学者提供线索。村长守护村庄。", "正文.txt", 1),)))
    fence = chr(96) * 3
    fake = FakeClient(["坏 JSON", fence + 'json\n[{"name":"学者","summary":"线索"}]\n' + fence])
    events, _ = asyncio.run(_run(tasks_core.TaskManager(chat_client_factory=lambda *_: fake)))
    assert fake.calls == 2 and events[-1].event == "done"
    assert candidates.read_state(profile)["items"][1]["name"] == "学者"


def test_runner_bad_json_twice(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", "正文。学者提供线索。村长守护村庄。", "正文.txt", 1),)))
    fake = FakeClient(["坏 JSON"])
    events, _ = asyncio.run(_run(tasks_core.TaskManager(chat_client_factory=lambda *_: fake)))
    assert fake.calls == 2 and events[-1].event == "error"
    assert events[-1].data["errorCode"] == "LLM_UPSTREAM_ERROR"
    assert "候选清单解析失败" in events[-1].data["message"]
    assert candidates.read_state(profile) is None


def test_runner_cancel_no_state(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", "正文。学者提供线索。村长守护村庄。", "正文.txt", 1),)))

    class WaitingClient(FakeClient):
        def __init__(self) -> None:
            super().__init__([])
        async def chat(self, messages: Any, *, max_tokens: int | None = None,
                   extra_payload: dict | None = None) -> ChatResult:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

    async def scenario() -> list[tasks_core.TaskEvent]:
        manager = tasks_core.TaskManager(chat_client_factory=lambda *_: WaitingClient())
        snap = manager.create("npc_candidates", {"moduleName": MODULE})
        while not any(e.event == "progress" and e.data["percent"] == 30 for e in manager.events_after(snap.task_id).events):
            await asyncio.sleep(0)
        await manager.cancel(snap.task_id)
        return [e async for e in manager.stream_events(snap.task_id)]

    events = asyncio.run(scenario())
    assert events[-1].event == "done" and events[-1].data["finishReason"] == "aborted"
    assert candidates.read_state(profile) is None


def test_state_uses_atomic_writer(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Path, str]] = []
    original = candidates.atomic_write_text

    def recording(path: Path, text: str) -> None:
        calls.append((path, text))
        original(path, text)

    monkeypatch.setattr(candidates, "atomic_write_text", recording)
    _state(profile)
    assert len(calls) == 1 and calls[0][0] == candidates.state_path(profile)
    assert json.loads(calls[0][1])["version"] == 1


def test_runner_uses_npc_max_tokens_null(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", "正文。学者提供线索。村长守护村庄。", "正文.txt", 1),)))
    config_core.patch_config(config_core.AppConfigPatch.model_validate(
        {"generation": {"npcMaxTokens": None}}
    ))
    fake = FakeClient(["[]"])
    asyncio.run(_run(tasks_core.TaskManager(chat_client_factory=lambda *_: fake)))
    assert fake.max_tokens == [None]


def test_runner_per_page_missing_endpoint(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", "正文。学者提供线索。村长守护村庄。", "正文.txt", 1),)))
    config_core.patch_config(config_core.AppConfigPatch.model_validate(
        {"llm": {"mode": "per_page"}}
    ))
    events, _ = asyncio.run(_run(tasks_core.TaskManager()))
    assert events[-1].event == "error"
    assert events[-1].data["errorCode"] == "LLM_NOT_CONFIGURED"
    assert candidates.read_state(profile) is None


def test_cancel_at_write_boundary_has_no_state(profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", "正文。学者提供线索。村长守护村庄。", "正文.txt", 1),)))
    original = candidates.new_state

    def cancel_after_state(*args: Any, **kwargs: Any) -> dict[str, Any]:
        result = original(*args, **kwargs)
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        return result

    monkeypatch.setattr(candidates, "new_state", cancel_after_state)
    fake = FakeClient(["[]"])
    events, _ = asyncio.run(_run(tasks_core.TaskManager(chat_client_factory=lambda *_: fake)))
    assert events[-1].event == "done" and events[-1].data["finishReason"] == "aborted"
    assert candidates.read_state(profile) is None

class RecordingManager:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []

    def create(self, kind: str, params: dict[str, object], *, profile: str | None = None) -> tasks_core.TaskSnapshot:
        self.calls.append((kind, params))
        return tasks_core.TaskSnapshot("task_demo", kind, "pending", "2026-10-03T00:00:00+00:00", None)


def test_api_extract_branches(client: TestClient, profile: str, monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = RecordingManager()
    monkeypatch.setattr(prepare_api, "_manager", lambda: recorder)
    response = client.post("/api/modules/candidates/extract", json={"moduleName": MODULE})
    assert response.status_code == 200 and response.json()["taskId"] == "task_demo"
    assert recorder.calls == [("npc_candidates", {"moduleName": MODULE})]
    response = client.post("/api/modules/candidates/extract", json={"moduleName": "不存在"})
    assert response.status_code == 404 and response.json()["errorCode"] == "MODULE_NOT_FOUND"
    for body in ({"moduleName": "  "}, {}):
        assert client.post("/api/modules/candidates/extract", json=body).status_code == 422


def test_api_get_put_branches(client: TestClient, profile: str) -> None:
    response = client.get("/api/modules/candidates")
    assert response.status_code == 200 and response.json()["exists"] is False
    response = client.put("/api/modules/candidates", json={"removedIds":[],"selectedIds":[],"confirmed":True})
    assert response.status_code == 422 and response.json()["errorCode"] == "CANDIDATES_INVALID"
    state = _state(profile)
    assert client.get("/api/modules/candidates").json()["state"]["items"][0]["id"] == "npc-zero"
    target = state["items"][1]["id"]
    for removed, selected in [(["npc-zero"], []), ([target], [target])]:
        response = client.put("/api/modules/candidates", json={"removedIds":removed,"selectedIds":selected,"confirmed":True})
        assert response.status_code == 422
    response = client.put("/api/modules/candidates", json={"removedIds":[],"selectedIds":[target],"confirmed":True})
    assert response.status_code == 200 and response.json()["selectedIds"] == [target]
    assert response.json()["confirmedAt"]


def test_generic_task_api_checks_module_before_creation(client: TestClient, profile: str) -> None:
    response = client.post("/api/tasks", json={
        "kind": "npc_candidates", "params": {"moduleName": "不存在"},
    })
    assert response.status_code == 404
    assert response.json()["errorCode"] == "MODULE_NOT_FOUND"
    response = client.post("/api/tasks", json={
        "kind": "npc_candidates", "params": {"moduleName": "  "},
    })
    assert response.status_code == 422 and response.json()["errorCode"] == "TASK_INVALID"

def test_api_without_profile(client: TestClient) -> None:
    response = client.post("/api/modules/candidates/extract", json={"moduleName": MODULE})
    assert response.status_code == 409 and response.json()["errorCode"] == "PROFILE_REQUIRED"
    assert client.get("/api/modules/candidates").status_code == 409


@pytest.mark.parametrize("reasoning", [True, False, "error"])
def test_candidates_budget_injection(profile, monkeypatch, reasoning):
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", "正文。学者提供线索。村长守护村庄。", "正文.txt", 1),)))
    config_core.patch_config(config_core.AppConfigPatch.model_validate({
        "llm": {"global": {"reasoningModel": None if reasoning == "error" else reasoning}},
    }))
    fake = FakeClient(['[{"name":"村长","summary":"守护村庄"}]'])
    if reasoning == "error":
        async def fail_detect():
            raise tasks_core.LlmError("LLM_NETWORK_ERROR", "offline")
        fake.detect_reasoning = fail_detect
    events, _ = asyncio.run(_run(tasks_core.TaskManager(chat_client_factory=lambda *_: fake)))
    assert events[-1].event == "done"
    assert fake.extras == ([{"thinking": {"type": "enabled"}, "reasoning_effort": "low"}]
                           if reasoning is True else [None])
