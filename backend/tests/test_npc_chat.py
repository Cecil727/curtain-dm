"""D6R4 全知人格：hermetic 双入口、模板、检索、预算与内存生命周期。"""
from __future__ import annotations

import asyncio
import copy
import logging
import re

import pytest

from app.api.modules import npc as npc_api, tasks as tasks_api
from app.core import candidates, config as config_core, memory_points, npc_chat, npc_roster, tasks as tasks_core
from app.core.console import knowledge
from app.core.llm import LlmStreamEvent
from app.core.presets import library as preset_library
from app.core.rag import SearchHit
from app.core.rag.store import DocumentInput, register_documents
from app.db import DB_KIND_GLOBAL_CORPUS
from test_npc_roster import MODULE, setup_roster, seed_id, memory_for
from test_npc_assembly import fake_manager, assemble

MODES = ("normal", "prophecy", "soup")


def zero(profile):
    return npc_roster.assemble_preset(profile, "npc-zero", seed_id())


def payload(npc_id, **changes):
    return {"npcId": npc_id, "mode": "normal", "query": "谁是幕后真凶？"} | changes


def run_chat(manager, params):
    async def scenario():
        snapshot = manager.create("npc_chat", params)
        events = [event async for event in manager.stream_events(snapshot.task_id)]
        return snapshot, events
    return asyncio.run(scenario())


class FakeStream:
    def __init__(self, finish="stop", error=None):
        self.calls = []
        self.finish = finish
        self.error = error

    async def detect_reasoning(self):
        return False

    async def chat_stream(self, messages, *, max_tokens=None, extra_payload=None):
        self.calls.append((messages, max_tokens, extra_payload))
        if self.error:
            yield LlmStreamEvent.error(1, self.error, "fake failure")
            return
        yield LlmStreamEvent.thinking(1, "判断依据")
        yield LlmStreamEvent.token(2, "是。")
        yield LlmStreamEvent.done(3, self.finish, None)


@pytest.mark.parametrize("mode", MODES)
def test_templates_exact_registration_and_single_pass(mode):
    text = npc_chat.load_template(mode)
    assert set(re.findall(r"\{([a-z_]+)\}", text)) == set(npc_chat.TEMPLATE_PLACEHOLDERS[f"npc_chat_{mode}.md"])
    prompt = npc_chat.render_prompt(mode, persona="神明 {question}", context="资料 {persona}",
                                   history="", question="问题", module_name=MODULE)
    assert "神明 {question}" in prompt and "资料 {persona}" in prompt
    assert "问题" in prompt and MODULE in prompt


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("replacement", ["{unexpected}", "no placeholders"])
def test_template_registration_rejects_drift(mode, replacement, tmp_path, monkeypatch):
    monkeypatch.setattr(npc_chat, "TEMPLATE_DIR", tmp_path)
    (tmp_path / f"npc_chat_{mode}.md").write_text(replacement, encoding="utf-8")
    with pytest.raises(ValueError, match="占位符"):
        npc_chat.load_template(mode)


def test_three_mode_semantics_and_soup_hard_constraint():
    normal, prophecy, soup = [npc_chat.load_template(mode) for mode in MODES]
    assert "可以直接回答" in normal and "中文" in normal
    assert all(word in prophecy for word in ("模糊寓言", "禁止直答", "具体人名", "地名", "情节", "人设影响"))
    assert all(word in soup for word in ("「是。」", "「否。」", "「不重要。」", "三者之一", "单句硬约束", "禁止解释与扩写"))
    assert len({normal, prophecy, soup}) == 3


@pytest.mark.parametrize("wrapped", [False, True])
def test_persona_nonempty_text_fields_and_no_card_mutation(wrapped):
    card = {"name": "神明", "description": " 知晓全部 ", "personality": " ",
            "scenario": "", "system_prompt": "像诗人", "first_mes": "欢迎",
            "tags": ["不作为正文"], "extensions": {"private": "不注入"}}
    before = copy.deepcopy(card)
    text = npc_chat.extract_persona({"data": card} if wrapped else card)
    assert text == "name: 神明\ndescription: 知晓全部\nsystem_prompt: 像诗人\nfirst_mes: 欢迎"
    assert card == before


@pytest.mark.parametrize("field,value", [
    ("mode", "invalid"), ("query", ""), ("query", " "), ("query", "字" * 4001),
    ("query", 1), ("npcId", ""), ("history", []), ("extra", True),
])
@pytest.mark.parametrize("generic", [False, True])
def test_invalid_matrix_both_entrypoints(data_dir, client, field, value, generic):
    params = payload("unknown", **{field: value})
    response = client.post("/api/tasks" if generic else "/api/npc/chat",
                           json={"kind": "npc_chat", "params": params} if generic else params)
    assert response.status_code == 422
    assert response.json()["errorCode"] == "TASK_INVALID"
    assert set(response.json()) == {"errorCode", "message"}


@pytest.mark.parametrize("generic", [False, True])
@pytest.mark.parametrize("gate,status,code", [
    ("no-profile", 409, "PROFILE_REQUIRED"),
    ("no-roster", 404, "NPC_NOT_FOUND"),
    ("missing", 404, "NPC_NOT_FOUND"),
    ("ordinary", 200, None),
])
def test_create_gate_matrix(setup_roster, client, generic, gate, status, code):
    profile, state = setup_roster
    npc_id = "unknown"
    if gate == "no-profile":
        config_core.save_config(config_core.load_config().model_copy(update={"active_profile": None}))
    elif gate == "missing":
        zero(profile)
    elif gate == "ordinary":
        npc_id = npc_roster.assemble_preset(profile, state["selectedIds"][0], seed_id())["npcId"]
    params = payload(npc_id)
    response = client.post("/api/tasks" if generic else "/api/npc/chat",
                           json={"kind": "npc_chat", "params": params} if generic else params)
    assert response.status_code == status
    assert response.json()["errorCode"] == code if code else response.json()["kind"] == "npc_chat"


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("generic", [False, True])
def test_http_stream_success_with_server_history(setup_roster, client, monkeypatch, mode, generic, caplog):
    profile, _ = setup_roster
    item = zero(profile)
    fake = FakeStream()
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: fake)
    monkeypatch.setattr(npc_api, "_manager", lambda: manager)
    monkeypatch.setattr(tasks_api, "_manager", lambda: manager)
    monkeypatch.setattr(npc_chat, "retrieve", lambda *args, **kwargs: ("资料", []))
    npc_roster.append_session_message(profile, item["npcId"], task_id="old", role="user",
                                      content="史" * 9000, mode="normal")
    params = payload(item["npcId"], mode=mode, query="字" * 4000)
    with caplog.at_level(logging.INFO, logger="uvicorn.error.app.core.dialog_timing"):
        response = client.post("/api/tasks" if generic else "/api/npc/chat",
                               json={"kind": "npc_chat", "params": params} if generic else params)
        assert response.status_code == 200 and response.json()["kind"] == "npc_chat"
        text = client.get("/api/tasks/" + response.json()["taskId"] + "/events").text
    assert all(f"event: {event}" in text for event in ("thinking", "token", "done"))
    assert "event: error" not in text
    assert f'"mode": "{mode}"' in text and '"references": []' in text
    assert len(fake.calls) == 1
    timing, = [row.message for row in caplog.records if row.name.endswith(".dialog_timing")]
    assert "kind=npc_chat" in timing and "route=zero" in timing
    assert "first_thinking_ms=None" not in timing and "first_text_ms=None" not in timing
    assert all(f"'{segment}': " in timing for segment in ("archive", "recent", "persona", "memory_points", "prompt"))
    assert "史" not in timing and "字" not in timing


@pytest.mark.parametrize("endpoint", ["generate", "preset", "generic"])
def test_zero_without_selection_or_confirmation_both_assembly_paths(setup_roster, client, monkeypatch, endpoint):
    profile, state = setup_roster
    state["confirmed"] = False
    state["selectedIds"] = []
    candidates.write_state(profile, state)
    memory = memory_for(profile, state)
    memory["moduleId"] = "foreign"  # 0 号不消费记忆点，亦不受其门控。
    memory_points.write_state(profile, memory)
    manager, fake = fake_manager(monkeypatch, ['{"name":"高维之眼","description":"全知"}'])
    monkeypatch.setattr(npc_api, "_manager", lambda: manager)
    monkeypatch.setattr(tasks_api, "_manager", lambda: manager)
    body = {"characterId": "npc-zero"}
    if endpoint == "preset":
        original = copy.deepcopy(preset_library.load_library().find_character(seed_id()).card)
        body["presetCharacterId"] = seed_id()
    response = client.post("/api/tasks" if endpoint == "generic" else "/api/npc/assemble-" + endpoint,
                           json={"kind": "npc_assembly", "params": body} if endpoint == "generic" else body)
    assert response.status_code == 200
    if endpoint != "preset":
        text = client.get("/api/tasks/" + response.json()["taskId"] + "/events").text
        assert "event: done" in text and "event: error" not in text
        assert npc_roster.ZERO_PERSONA_SUMMARY in fake.prompts[0]
        assert "[]" in fake.prompts[0] and fake.max_tokens == [8192]
    item = npc_roster.read_state(profile)["items"][0]
    assert item["characterId"] == "npc-zero" and item["points"] == [] and item["npcId"] != "npc-zero"
    assert item["origin"] == ("preset" if endpoint == "preset" else "generated")
    assert item["card"] == original if endpoint == "preset" else item["card"]["name"] == "高维之眼"
    assert len(item) == 9
    duplicate = client.post("/api/npc/assemble-preset", json={"characterId": "npc-zero", "presetCharacterId": seed_id()})
    assert duplicate.status_code == 409 and duplicate.json()["errorCode"] == "NPC_ALREADY_ASSEMBLED"
    npc_roster.delete_item(profile, item["npcId"])
    assert zero(profile)["npcId"] != item["npcId"]


@pytest.mark.parametrize("gate", ["missing", "mismatch", "roster-mismatch", "archive-missing"])
def test_zero_remaining_assembly_gates(setup_roster, gate):
    profile, state = setup_roster
    state["confirmed"] = False
    if gate == "missing":
        candidates.state_path(profile).unlink()
    elif gate == "mismatch":
        state["moduleId"] = "foreign"
    elif gate == "roster-mismatch":
        zero(profile)
        roster = npc_roster.read_state(profile)
        roster["moduleName"] = "foreign"
        npc_roster.write_state(profile, roster)
    elif gate == "archive-missing":
        state["moduleName"] = "missing"
    if gate != "missing":
        candidates.write_state(profile, state)
    with pytest.raises((memory_points.CandidatesNotConfirmedError, candidates.ModuleNotFoundError)):
        npc_roster.validate_assembly(profile, "npc-zero")


@pytest.mark.parametrize("budget", [1000, None])
@pytest.mark.parametrize("mode", MODES)
def test_runner_npc_page_budget_snapshot_and_session_writes(setup_roster, monkeypatch, budget, mode):
    profile, _ = setup_roster
    item = zero(profile)
    config_core.patch_config(config_core.AppConfigPatch.model_validate({"generation": {"npcMaxTokens": budget}}))
    endpoint = config_core.LlmEndpointConfig(base_url="https://api.deepseek.com/v1",
        api_key="fake-credential", model="fake-model", reasoning_model=True)
    pages, retrievals = [], []
    def resolve(page):
        pages.append(page)
        return endpoint.model_copy(deep=True)
    monkeypatch.setattr(config_core, "resolve_endpoint_config", resolve)
    refs = [{"docId": "d", "titlePath": "来源", "score": 0.1, "scope": "module"}]
    def retrieve(query, *, profile):
        retrievals.append((query, profile))
        return "模组资料", refs
    monkeypatch.setattr(npc_chat, "retrieve", retrieve)
    def no_audit(*args):
        raise AssertionError("npc_chat 不允许写 task audit DB")
    monkeypatch.setattr(tasks_core, "save_task_record", no_audit)
    fake = FakeStream(finish="length")
    def factory(endpoint, page):
        assert page == "npc"
        return fake
    manager = tasks_core.TaskManager(chat_client_factory=factory)
    root = config_core.resolve_profile_path(profile)
    before = {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}
    async def scenario():
        task = manager.create("npc_chat", payload(item["npcId"], mode=mode, profile="forged"))
        config_core.create_profile("新档案")
        config_core.set_active_profile("新档案")
        assert manager.has_active_task_for_profile(profile)
        events = [event async for event in manager.stream_events(task.task_id)]
        assert manager.require(task.task_id).params.profile == profile
        return task, events
    task, events = asyncio.run(scenario())
    assert [row.event for row in events] == ["thinking", "token", "done"]
    assert [row.id for row in events] == [1, 2, 3]
    assert events[-1].data["finishReason"] == "length"
    assert events[-1].data["result"] == {"mode": mode, "references": refs}
    assert manager.get(task.task_id).status == "completed"
    assert pages == ["npc"] and retrievals == [("谁是幕后真凶？", profile)]
    assert len(fake.calls) == 1 and fake.calls[0][1] == budget
    assert fake.calls[0][2] == ({"thinking": {"type": "enabled"}, "reasoning_effort": "low"} if budget else None)
    assert "谁是幕后真凶？" in fake.calls[0][0][0]["content"]
    assert before == {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*")
                      if path.is_file() and path.parent.name != "npc"}
    rows = npc_roster.read_session(profile, item["npcId"])["items"]
    assert [row["content"] for row in rows] == ["谁是幕后真凶？", "是。"]
    assert all(row["taskId"] == task.task_id and row["mode"] == mode for row in rows)


@pytest.mark.parametrize("code", ["LLM_NOT_CONFIGURED", "LLM_INVALID_KEY"])
def test_llm_configuration_errors_only_inside_stream(setup_roster, monkeypatch, code):
    profile, _ = setup_roster
    item = zero(profile)
    monkeypatch.setattr(npc_chat, "retrieve", lambda *args, **kwargs: ("", []))
    fake = FakeStream(error=code)
    manager = tasks_core.TaskManager(chat_client_factory=lambda *args: fake)
    _, events = run_chat(manager, payload(item["npcId"]))
    assert len(events) == 1 and events[0].event == "error" and events[0].data["errorCode"] == code


def test_missing_global_corpus_is_stream_error(setup_roster):
    profile, _ = setup_roster
    item = zero(profile)
    fake = FakeStream()
    _, events = run_chat(tasks_core.TaskManager(chat_client_factory=lambda *args: fake), payload(item["npcId"]))
    assert events[-1].event == "error" and events[-1].data["errorCode"] == "CORPUS_NOT_FOUND"
    assert not fake.calls


def test_cancel_aborted_and_no_persistence(setup_roster, monkeypatch):
    profile, _ = setup_roster
    item = zero(profile)
    monkeypatch.setattr(npc_chat, "retrieve", lambda *args, **kwargs: ("", []))
    async def scenario():
        entered = asyncio.Event()
        class Blocking:
            async def detect_reasoning(self):
                return False

            async def chat_stream(self, *args, **kwargs):
                entered.set()
                await asyncio.Event().wait()
                yield
        manager = tasks_core.TaskManager(chat_client_factory=lambda *args: Blocking())
        task = manager.create("npc_chat", payload(item["npcId"]))
        await asyncio.wait_for(entered.wait(), timeout=5)
        await manager.cancel(task.task_id)
        events = [event async for event in manager.stream_events(task.task_id)]
        return manager, task, events
    monkeypatch.setattr(tasks_core, "save_task_record", lambda *args: pytest.fail("对话不写 DB"))
    manager, task, events = asyncio.run(scenario())
    assert events[-1].data["finishReason"] == "aborted"
    assert manager.get(task.task_id).status == "cancelled"


def test_global_module_search_once_rrf_scope_and_context(monkeypatch):
    def hit(doc, cid):
        return SearchHit(cid, doc, 0, "资料", doc, 99, frozenset({"fts"}))
    global_hit, module_hit = hit("g", 1), hit("m", 1)
    calls, contexts = [], []
    def global_search(query, *, top_k):
        calls.append(("global", query, top_k))
        return [global_hit]
    def module_search(query, *, profile, top_k):
        calls.append(("module", query, top_k, profile))
        return [module_hit]
    def build(group, *, db_kind, profile):
        contexts.append((db_kind, profile, group))
        return "[背景知识]\n" + group[0].doc_id
    monkeypatch.setattr(knowledge, "_search_global", global_search)
    monkeypatch.setattr(knowledge, "_search_module", module_search)
    monkeypatch.setattr(knowledge, "build_context", build)
    context, refs = npc_chat.retrieve("query", profile="locked")
    assert calls == [("global", "query", 8), ("module", "query", 8, "locked")]
    assert {row["scope"] for row in refs} == {"global", "module"}
    assert {row["docId"] for row in refs} == {"g", "m"}
    assert all(row["score"] == pytest.approx(1 / 61) for row in refs)
    assert all(set(row) == {"docId", "titlePath", "score", "scope"} for row in refs)
    assert context.count("[背景知识]") == 1 and len(contexts) == 2
    assert contexts[0][1] is None and contexts[1][1] == "locked"


def test_real_hermetic_global_with_missing_module_is_legal(setup_roster, embedding_model):
    profile, _ = setup_roster
    register_documents([DocumentInput(doc_id="rule", text="幕后真凶隐藏了秘密。", title_path="规则")],
                       db_kind=DB_KIND_GLOBAL_CORPUS)
    context, refs = npc_chat.retrieve("幕后真凶", profile=profile)
    assert context and refs and all(row["scope"] == "global" for row in refs)
    assert not knowledge.module_kb_path(profile).exists()


def test_reserved_code_retired_and_eight_kinds():
    from typing import get_args
    assert not hasattr(npc_roster, "NpcZeroReservedError")
    assert not hasattr(npc_api, "ERROR_CODE_NPC_ZERO_RESERVED")
    assert len(tasks_core.TASK_KINDS) == 9
    assert set(get_args(tasks_core.TaskKind)) == set(tasks_core.TASK_KINDS) == set(tasks_core._PARAMS_MODELS)


def test_npc_endpoint_global_per_page_missing_and_private_snapshot(data_dir):
    config_core.patch_config(config_core.AppConfigPatch.model_validate({
        "llm": {"global": {"apiKey": "fake-global", "model": "global-model"}}
    }))
    assert config_core.resolve_endpoint_config("npc").model == "global-model"
    config_core.patch_config(config_core.AppConfigPatch.model_validate({"llm": {"mode": "per_page"}}))
    assert config_core.resolve_endpoint_config("npc") is None
    config_core.patch_config(config_core.AppConfigPatch.model_validate({
        "llm": {"pages": {"npc": {"apiKey": "fake-npc", "model": "npc-model"}}}
    }))
    snapshot = config_core.resolve_endpoint_config("npc")
    assert snapshot.model == "npc-model" and snapshot.api_key == "fake-npc"
    snapshot.reasoning_model = True
    assert config_core.load_config().llm.pages["npc"].reasoning_model is None
    assert config_core.resolve_endpoint_config("prepare") is None
