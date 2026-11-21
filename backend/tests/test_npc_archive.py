"""D7R3：全合成 roster/session + 假 LLM；不读真件、不访问网络。"""
from __future__ import annotations

import asyncio
import json
from uuid import uuid4

import pytest

from app.api.modules import npc as npc_api, tasks as tasks_api
from app.core import config as config_core, npc_archive, npc_chat, npc_roster, tasks as tasks_core
from app.core.llm import ChatResult, LlmError
from app.db import npc_sessions, db_connect, initialize_business_db
from app.db.tasks_store import load_task_record
from test_memory_points import FakeClient
from test_npc_chat import FakeStream

CARD_KEYS = {"version", "npcId", "content", "model", "createdAt", "updatedAt", "editedAt", "watermark"}


@pytest.fixture()
def archive_npc(data_dir):
    initialize_business_db()
    profile = "归档合成档案"
    config_core.create_profile(profile)
    config_core.set_active_profile(profile)
    ids = [uuid4().hex, uuid4().hex]
    npc_roster.write_state(profile, {"version": 1, "moduleName": "归档模组", "moduleId": "synthetic", "items": [
        {"npcId": npc_id, "characterId": str(i), "name": "守门人" + str(i), "origin": "generated",
         "presetCharacterId": None, "card": {"name": "守门人", "description": "谨慎"}, "points": [],
         "assembledAt": "2026-10-16T00:00:00+00:00", "hasPortrait": False} for i, npc_id in enumerate(ids)]})
    return profile, ids[0], ids[1]


def message(profile, npc_id, content="我们约好明天在北门见。", role="user"):
    npc_roster.append_session_message(profile, npc_id, task_id="synthetic-task", role=role, content=content, mode="normal")


def run_archive(manager, npc_id):
    async def scenario():
        task = manager.create("npc_archive", {"npcId": npc_id})
        events = [e async for e in manager.stream_events(task.task_id)]
        return task, events
    return asyncio.run(scenario())


def fake_manager(outputs):
    fake = FakeClient(outputs)
    return tasks_core.TaskManager(chat_client_factory=lambda *a: fake), fake


def test_read_absent_no_file_or_session_creation(archive_npc):
    profile, npc_id, _ = archive_npc
    assert npc_archive.read_card(profile, npc_id) is None
    assert npc_archive.pending_archives(profile) == {"items": []}
    assert npc_sessions.max_message_id(profile, npc_id) == 0
    assert npc_sessions.read_messages_after(profile, npc_id, 0) == []
    assert not npc_archive.archive_path(profile, npc_id).exists()
    assert not npc_sessions.session_path(profile, npc_id).exists()


def test_manual_first_card_shape_and_atomic_roundtrip(archive_npc, monkeypatch):
    profile, npc_id, _ = archive_npc
    calls = []
    original = npc_archive.atomic_write_text
    def record(path, text):
        calls.append(path)
        original(path, text)
    monkeypatch.setattr(npc_archive, "atomic_write_text", record)
    card = npc_archive.edit_card(profile, npc_id, "  手工承诺  ")
    assert set(card) == CARD_KEYS and card["model"] is None and card["watermark"] == 0
    assert card["content"] == "手工承诺" and card["editedAt"] == card["updatedAt"] == card["createdAt"]
    path = npc_archive.archive_path(profile, npc_id)
    assert path.name == npc_id + ".archive.json" and path.parent == npc_sessions.session_path(profile, npc_id).parent
    assert calls == [path] and json.loads(path.read_text(encoding="utf-8")) == card
    assert not path.read_bytes().startswith(bytes.fromhex("efbbbf"))
    assert npc_archive.read_card(profile, npc_id) == card


@pytest.mark.parametrize("content", ["", "  ", "字" * 4001])
def test_manual_validation(archive_npc, content):
    profile, npc_id, _ = archive_npc
    with pytest.raises(ValueError): npc_archive.edit_card(profile, npc_id, content)
    assert npc_archive.read_card(profile, npc_id) is None


def test_rolling_prompt_watermark_manual_edits_and_later_messages(archive_npc):
    profile, npc_id, other = archive_npc
    message(profile, npc_id, "最初会话")
    message(profile, other, "别人的秘密")
    manager, fake = fake_manager(["首卡", "新卡整体替换"])
    _, events = run_archive(manager, npc_id)
    first = npc_archive.read_card(profile, npc_id)
    assert events[-1].data["result"] == {"archived": True, "messageCount": 1, "contentLength": 2}
    edited = npc_archive.edit_card(profile, npc_id, "手改的旧卡全文{messages}")
    assert edited["createdAt"] == first["createdAt"] and edited["watermark"] == first["watermark"] == 1
    message(profile, npc_id, "新的承诺", "assistant")
    old, rows, prompt = npc_archive.generation_input(profile, npc_id)
    assert old == edited and [r["id"] for r in rows] == [2]
    assert "手改的旧卡全文{messages}" in prompt and "assistant: 新的承诺" in prompt
    assert "最初会话" not in prompt and "别人的秘密" not in prompt
    assert {r["npcId"]: r["pendingCount"] for r in npc_archive.pending_archives(profile)["items"]} == {npc_id: 1, other: 1}
    _, events = run_archive(manager, npc_id)
    card = npc_archive.read_card(profile, npc_id)
    assert card["watermark"] == 2 and card["content"] == "新卡整体替换" and card["editedAt"] is None
    assert card["createdAt"] == first["createdAt"] and card["model"] == "fake-model"
    assert "手改的旧卡全文{messages}" in fake.prompts[-1] and "新的承诺" in fake.prompts[-1]
    assert npc_archive.pending_archives(profile) == {"items": [{"npcId": other, "pendingCount": 1}]}
    with db_connect("npc_memory", profile=profile, name=npc_id) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()[0][0] == "session_messages"


@pytest.mark.parametrize("existing", [False, True])
def test_no_new_messages_no_llm_and_no_config(archive_npc, monkeypatch, existing):
    profile, npc_id, _ = archive_npc
    if existing:
        message(profile, npc_id)
        old, rows, _ = npc_archive.generation_input(profile, npc_id)
        npc_archive.commit_generated(profile, npc_id, old, rows, "现有卡", "fake")
    monkeypatch.setattr(config_core, "resolve_endpoint_config", lambda *a: pytest.fail("无新消息不解析 LLM"))
    manager, fake = fake_manager(["不得调用"])
    _, events = run_archive(manager, npc_id)
    assert events[-1].data["result"] == {"archived": False, "messageCount": 0,
        "contentLength": 3 if existing else 0, "reason": "no_new_messages"}
    assert fake.prompts == []


def test_manual_first_card_watermark_zero_still_archives_all(archive_npc):
    profile, npc_id, _ = archive_npc
    message(profile, npc_id)
    npc_archive.edit_card(profile, npc_id, "手写旧卡")
    manager, fake = fake_manager(["生成替换"])
    run_archive(manager, npc_id)
    assert "手写旧卡" in fake.prompts[0] and "user: 我们约好" in fake.prompts[0]
    assert npc_archive.read_card(profile, npc_id)["watermark"] == 1


def test_pending_count_gapped_ids_and_zero_rows(archive_npc):
    profile, npc_id, other = archive_npc
    message(profile, npc_id)
    message(profile, npc_id)
    with db_connect("npc_memory", profile=profile, name=npc_id) as conn:
        conn.execute("UPDATE session_messages SET id=7 WHERE id=2")
    assert npc_archive.pending_archives(profile) == {"items": [{"npcId": npc_id, "pendingCount": 2}]}
    assert npc_sessions.max_message_id(profile, npc_id) == 7
    assert [r["id"] for r in npc_sessions.read_messages_after(profile, npc_id, 1)] == [7]
    assert not npc_sessions.session_path(profile, other).exists()


@pytest.mark.parametrize("budget", [1000, None])
def test_runner_rescue_internal_budget_progress_and_audit(archive_npc, monkeypatch, budget):
    profile, npc_id, _ = archive_npc
    message(profile, npc_id)
    config_core.patch_config(config_core.AppConfigPatch.model_validate({"generation": {"npcMaxTokens": budget}}))
    endpoint = config_core.LlmEndpointConfig(base_url="https://api.deepseek.com/v1", api_key="fake-credential",
        model="fake", reasoning_model=True)
    monkeypatch.setattr(config_core, "resolve_endpoint_config", lambda *a: endpoint.model_copy(deep=True))
    manager, fake = fake_manager([ChatResult(content="截断", finish_reason="length", usage=None, model="fake"), "```text\n叙事卡\n```"])
    task, events = run_archive(manager, npc_id)
    assert events[-1].event == "done" and npc_archive.read_card(profile, npc_id)["content"] == "叙事卡"
    assert fake.max_tokens == [2048, 6144] and fake.timeouts == [None, 240]
    assert fake.extras == [{"thinking": {"type": "enabled"}, "reasoning_effort": "low"}, {"thinking": {"type": "enabled"}, "reasoning_effort": "low"}]
    progress = [e.data for e in events if e.event == "progress"]
    assert [e["percent"] for e in progress] == [5, 30, 60, 95] and all(e["stage"] for e in progress)
    record = load_task_record(task.task_id)
    assert set(record.__dataclass_fields__) == {"task_id", "kind", "status", "created_at", "finished_at", "error_code"}
    assert record.kind == "npc_archive" and record.status == "completed" and not hasattr(record, "params")


def test_creation_locks_profile_before_switch(archive_npc):
    profile, npc_id, _ = archive_npc
    message(profile, npc_id)
    manager, fake = fake_manager(["锁定档案的叙事"])
    async def scenario():
        task = manager.create("npc_archive", {"npcId": npc_id})
        assert manager.require(task.task_id).locked_profile == profile
        assert manager.has_active_task_for_profile(profile)
        config_core.create_profile("另档")
        config_core.set_active_profile("另档")
        return [e async for e in manager.stream_events(task.task_id)]
    assert asyncio.run(scenario())[-1].event == "done"
    assert npc_archive.read_card(profile, npc_id)["watermark"] == 1
    assert not config_core.resolve_profile_path("另档", "npc").exists()


def test_cancel_during_llm_no_card(archive_npc):
    profile, npc_id, _ = archive_npc
    message(profile, npc_id)
    async def scenario():
        entered = asyncio.Event()
        class Blocking(FakeClient):
            async def chat(self, *a, **k):
                entered.set()
                await asyncio.Event().wait()
        manager = tasks_core.TaskManager(chat_client_factory=lambda *a: Blocking([]))
        task = manager.create("npc_archive", {"npcId": npc_id})
        await asyncio.wait_for(entered.wait(), 5)
        await manager.cancel(task.task_id)
        events = [e async for e in manager.stream_events(task.task_id)]
        assert events[-1].data["finishReason"] == "aborted" and manager.get(task.task_id).status == "cancelled"
        assert load_task_record(task.task_id).status == "cancelled"
    asyncio.run(scenario())
    assert npc_archive.read_card(profile, npc_id) is None


@pytest.mark.parametrize("failure", ["length", "empty", "network"])
def test_two_failed_attempts_preserve_card_and_watermark(archive_npc, failure):
    profile, npc_id, _ = archive_npc
    original = npc_archive.edit_card(profile, npc_id, "保留手改卡")
    message(profile, npc_id)
    value = {"length": ChatResult(content="部分", finish_reason="length", usage=None, model="fake"),
             "empty": " ", "network": LlmError("LLM_NETWORK_ERROR", "synthetic failure")}[failure]
    manager, fake = fake_manager([value, value])
    task, events = run_archive(manager, npc_id)
    assert events[-1].event == "error" and manager.get(task.task_id).status == "failed"
    assert len(fake.prompts) == 2 and npc_archive.read_card(profile, npc_id) == original


@pytest.mark.parametrize("change", ["edit", "delete", "generate"])
def test_stale_generation_does_not_overwrite_or_recreate(archive_npc, change):
    profile, npc_id, _ = archive_npc
    message(profile, npc_id)
    old, rows, _ = npc_archive.generation_input(profile, npc_id)
    if change == "edit": npc_archive.edit_card(profile, npc_id, "同时手改")
    elif change == "delete": npc_roster.delete_item(profile, npc_id)
    else: npc_archive.commit_generated(profile, npc_id, old, rows, "另一任务先完成", "fake")
    with pytest.raises((ValueError, npc_roster.NpcNotFoundError)):
        npc_archive.commit_generated(profile, npc_id, old, rows, "不得覆盖", "fake")
    if change == "delete": assert not npc_archive.archive_path(profile, npc_id).exists()
    else: assert npc_archive.read_card(profile, npc_id)["content"] != "不得覆盖"


def test_messages_arriving_during_generation_remain_pending(archive_npc):
    profile, npc_id, _ = archive_npc
    message(profile, npc_id)
    old, rows, _ = npc_archive.generation_input(profile, npc_id)
    message(profile, npc_id, "迟到的新消息")
    npc_archive.commit_generated(profile, npc_id, old, rows, "只覆盖首条", "fake")
    assert npc_archive.read_card(profile, npc_id)["watermark"] == 1
    assert npc_archive.pending_archives(profile)["items"] == [{"npcId": npc_id, "pendingCount": 1}]


@pytest.mark.parametrize("rollback", [False, True])
def test_delete_archive_and_db_rollback(archive_npc, monkeypatch, rollback):
    profile, npc_id, _ = archive_npc
    message(profile, npc_id)
    npc_archive.edit_card(profile, npc_id, "归档内容")
    paths = [npc_sessions.session_path(profile, npc_id), npc_archive.archive_path(profile, npc_id)]
    before = {p: p.read_bytes() for p in paths}
    state = npc_roster.state_path(profile).read_bytes()
    if rollback:
        monkeypatch.setattr(npc_roster, "write_state", lambda *a: (_ for _ in ()).throw(OSError("synthetic write failure")))
        with pytest.raises(OSError): npc_roster.delete_item(profile, npc_id)
        assert all(p.read_bytes() == data for p, data in before.items())
        assert npc_roster.state_path(profile).read_bytes() == state
        assert npc_roster.read_session(profile, npc_id)["items"][0]["content"]
    else:
        npc_roster.delete_item(profile, npc_id)
        assert not any(p.exists() for p in paths)
        assert not any(p.exists() for p in paths[0].parent.glob(npc_id + '*'))


@pytest.mark.parametrize("content", ["", " ", "字" * 4001, 123, None])
def test_put_422_contract(archive_npc, client, content):
    _, npc_id, _ = archive_npc
    response = client.put(f"/api/npc/{npc_id}/archive", json={"content": content})
    assert response.status_code == 422 and response.json()["errorCode"] == "TASK_INVALID"
    assert set(response.json()) == {"errorCode", "message"}


@pytest.mark.parametrize("method", ["get", "post", "put"])
def test_archive_missing_npc_404(archive_npc, client, method):
    response = getattr(client, method)(f"/api/npc/{uuid4().hex}/archive", **({"json": {"content": "有效内容"}} if method == "put" else {}))
    assert response.status_code == 404 and response.json()["errorCode"] == "NPC_NOT_FOUND"


@pytest.mark.parametrize("method,path", [("get", "/archive-pending"), ("get", "/missing/archive"), ("post", "/missing/archive"), ("put", "/missing/archive")])
def test_all_four_endpoints_profile_409(data_dir, client, method, path):
    response = getattr(client, method)("/api/npc" + path, **({"json": {"content": "有效内容"}} if method == "put" else {}))
    assert response.status_code == 409 and response.json()["errorCode"] == "PROFILE_REQUIRED"


def test_http_read_put_generate_pending_and_restart(archive_npc, make_client, monkeypatch):
    profile, npc_id, other = archive_npc
    manager, fake = fake_manager(["HTTP 叙事归档"])
    monkeypatch.setattr(npc_api, "_manager", lambda: manager)
    monkeypatch.setattr(tasks_api, "_manager", lambda: manager)
    client = make_client()
    path = f"/api/npc/{npc_id}/archive"
    assert client.get(path).json() == {"exists": False}
    assert not npc_archive.archive_path(profile, npc_id).exists()
    card = client.put(path, json={"content": "  首卡  "}).json()
    assert set(card) == CARD_KEYS and card["model"] is None and card["watermark"] == 0
    message(profile, npc_id)
    message(profile, npc_id, "我会赴约。", "assistant")
    assert client.get("/api/npc/archive-pending").json() == {"items": [{"npcId": npc_id, "pendingCount": 2}]}
    created = client.post(path).json()
    assert set(created) == {"taskId", "kind", "status"} and created["kind"] == "npc_archive"
    response = client.get(f"/api/tasks/{created['taskId']}/events")
    assert 'event: progress' in response.text and 'event: done' in response.text
    assert '"archived": true' in response.text
    card = client.get(path).json()["card"]
    assert set(card) == CARD_KEYS and card["editedAt"] is None and card["watermark"] == 2
    updated = client.put(path, json={"content": "手改保留"}).json()
    assert updated["watermark"] == 2 and updated["model"] == card["model"] and updated["editedAt"]
    assert make_client().get(path).json()["card"] == updated
    assert client.get("/api/npc/archive-pending").json() == {"items": []}
    assert client.get(f"/api/npc/{other}/archive").json() == {"exists": False}
    assert len(fake.prompts) == 1


def test_generic_task_validation_and_success(archive_npc, client, monkeypatch):
    _, npc_id, _ = archive_npc
    manager, _ = fake_manager(["不会用到"])
    monkeypatch.setattr(tasks_api, "_manager", lambda: manager)
    for params in ({}, {"npcId": " "}, {"npcId": npc_id, "extra": True}):
        response = client.post("/api/tasks", json={"kind": "npc_archive", "params": params})
        assert response.status_code == 422 and response.json()["errorCode"] == "TASK_INVALID"
    response = client.post("/api/tasks", json={"kind": "npc_archive", "params": {"npcId": npc_id}})
    assert response.status_code == 200 and response.json()["kind"] == "npc_archive"


@pytest.mark.parametrize("bad", ["{unexpected}", "no placeholders"])
def test_archive_template_exact_placeholder_validation(tmp_path, monkeypatch, bad):
    monkeypatch.setattr(npc_archive, "TEMPLATE_DIR", tmp_path)
    (tmp_path / "npc_archive.md").write_text(bad, encoding="utf-8")
    with pytest.raises(ValueError, match="占位符"):
        npc_archive.render_prompt(npc_name="人", persona_summary="人设", old_card="", messages=[], module_name="模组")


def test_template_empty_old_and_single_pass(archive_npc):
    profile, npc_id, _ = archive_npc
    _, _, prompt = npc_archive.generation_input(profile, npc_id)
    assert "（无）" in prompt and "不得编造" in prompt and "500" in prompt
    prompt = npc_archive.render_prompt(npc_name="{messages}", persona_summary="人设", old_card="旧卡{npc_name}",
        messages=[{"role": "user", "content": "新{old_card}"}], module_name="模组")
    assert "{messages}" in prompt and "旧卡{npc_name}" in prompt and "user: 新{old_card}" in prompt


def test_atomic_write_failure_keeps_previous(archive_npc, monkeypatch):
    profile, npc_id, _ = archive_npc
    card = npc_archive.edit_card(profile, npc_id, "原卡")
    monkeypatch.setattr(npc_archive, "atomic_write_text", lambda *a: (_ for _ in ()).throw(OSError("synthetic")))
    with pytest.raises(OSError): npc_archive.edit_card(profile, npc_id, "新卡")
    assert npc_archive.read_card(profile, npc_id) == card


def test_same_npc_scopes_isolate_http_sessions_archives_and_model_context(archive_npc, make_client, monkeypatch):
    profile, npc_id, _ = archive_npc
    message(profile, npc_id, "旧开团专属原文")
    message(profile, npc_id, "旧开团回答", "assistant")
    legacy_path = npc_sessions.session_path(profile, npc_id)
    stream = FakeStream()
    manager = tasks_core.TaskManager(chat_client_factory=lambda *args: stream)
    monkeypatch.setattr(npc_api, "_manager", lambda: manager)
    monkeypatch.setattr(tasks_api, "_manager", lambda: manager)
    monkeypatch.setattr(npc_chat, "retrieve_regular", lambda query: ("", []))
    client = make_client()
    prefix = f"/api/npc/{npc_id}"
    prepare = {"scope": "prepare"}
    assert client.get(prefix + "/session", params=prepare).json() == {"exists": False, "items": []}
    assert client.get(prefix + "/archive", params=prepare).json() == {"exists": False}
    assert not npc_sessions.session_path(profile, npc_id, "prepare").exists()
    assert client.get(prefix + "/session").json()["items"][0]["content"] == "旧开团专属原文"
    assert client.get(prefix + "/session", params={"scope": "other"}).status_code == 422

    def finish(response):
        assert response.status_code == 200, response.text
        task_id = response.json()["taskId"]
        events = client.get(f"/api/tasks/{task_id}/events")
        assert "event: done" in events.text, events.text
        return task_id

    chat = {"npcId": npc_id, "mode": "normal"}
    prepare_task = finish(client.post("/api/npc/chat", json=chat | prepare | {"query": "备团专属新问"}))
    finish(client.post("/api/npc/chat", json=chat | {"query": "开团专属新问"}))
    assert "旧开团专属原文" not in stream.calls[0][0][0]["content"]
    assert "旧开团专属原文" in stream.calls[1][0][0]["content"]
    assert "备团专属新问" not in stream.calls[1][0][0]["content"]
    prepare_rows = client.get(prefix + "/session", params=prepare).json()["items"]
    assert [row["taskId"] for row in prepare_rows] == [prepare_task, prepare_task]
    play_rows = client.get(prefix + "/session", params={"scope": "play"}).json()["items"]
    assert [row["content"] for row in play_rows if row["role"] == "user"] == ["旧开团专属原文", "开团专属新问"]
    assert client.get("/api/npc/archive-pending", params=prepare).json()["items"][0]["pendingCount"] == 2
    assert client.get("/api/npc/archive-pending").json()["items"][0]["pendingCount"] == 4

    manager, archive_llm = fake_manager(["备团专属摘要", "开团专属摘要"])
    finish(client.post(prefix + "/archive", params=prepare))
    assert client.get(prefix + "/archive").json() == {"exists": False}
    finish(client.post(prefix + "/archive"))
    assert "备团专属新问" in archive_llm.prompts[0] and "旧开团专属原文" not in archive_llm.prompts[0]
    assert "旧开团专属原文" in archive_llm.prompts[1] and "备团专属新问" not in archive_llm.prompts[1]
    assert client.get(prefix + "/archive", params=prepare).json()["card"]["watermark"] == 2
    assert client.get(prefix + "/archive").json()["card"]["watermark"] == 4

    manager = tasks_core.TaskManager(chat_client_factory=lambda *args: stream)
    npc_roster.append_session_message(profile, npc_id, task_id="prepare-extra", role="user",
                                      content="备团近期原文", mode="normal", scope="prepare")
    npc_roster.append_session_message(profile, npc_id, task_id="play-extra", role="user",
                                      content="开团近期原文", mode="normal")
    finish(client.post("/api/npc/chat", json=chat | prepare | {"query": "检查备团注入"}))
    finish(client.post("/api/npc/chat", json=chat | {"query": "检查开团注入"}))
    prepare_prompt = stream.calls[2][0][0]["content"]
    play_prompt = stream.calls[3][0][0]["content"]
    assert "备团专属摘要" in prepare_prompt and "备团近期原文" in prepare_prompt
    assert "开团专属摘要" not in prepare_prompt and "开团近期原文" not in prepare_prompt
    assert "开团专属摘要" in play_prompt and "开团近期原文" in play_prompt
    assert "备团专属摘要" not in play_prompt and "备团近期原文" not in play_prompt

    latest = make_client().get(prefix + "/session", params=prepare).json()["items"][-1]["taskId"]
    delete_query = {"profile": profile, "taskId": latest}
    assert client.delete(prefix + "/session/latest", params=delete_query).status_code == 409
    assert client.delete(prefix + "/session/latest", params=delete_query | prepare).status_code == 204
    edited = client.put(prefix + "/archive", params=prepare, json={"content": "只改测试归档"})
    assert edited.json()["content"] == "只改测试归档"
    assert client.get(prefix + "/archive").json()["card"]["content"] == "开团专属摘要"
    assert legacy_path.is_file()
    npc_roster.delete_item(profile, npc_id)
    for scope in ("play", "prepare"):
        assert not npc_sessions.session_path(profile, npc_id, scope).exists()
        assert not npc_archive.archive_path(profile, npc_id, scope).exists()
