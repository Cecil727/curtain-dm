"""D7R2 普通 NPC 物理隔离、三模式、session 全量持久化；纯合成数据。"""
from __future__ import annotations

import asyncio
import hashlib
import re
import subprocess
from pathlib import Path

import pytest

from app.core import candidates, config as config_core, npc_chat, npc_roster, tasks as tasks_core
from app.core.console import knowledge
from app.core.llm import LlmStreamEvent
from app.core.rag import SearchHit
from app.db import DB_KIND_NPC_MEMORY, db_connect
from app.db import npc_sessions
from test_npc_chat import FakeStream, MODES, payload, run_chat, zero
from test_npc_roster import setup_roster, memory_for, seed_id


@pytest.fixture()
def pair(setup_roster):
    profile, state = setup_roster
    memory_for(profile, state)
    items = [npc_roster.assemble_preset(profile, cid, seed_id()) for cid in state["selectedIds"]]
    roster = npc_roster.read_state(profile)
    for index, item in enumerate(roster["items"]):
        item["card"] = {"name": "同名人物", "description": "本地居民"}
        item["points"] = [{"id": str(n), "text": f"{index}号独占秘密{n}：暗语梅花{index}{n}",
                           "sourceQuote": f"私密来源{index}{n}"} for n in range(50)]
    npc_roster.write_state(profile, roster)
    return profile, roster["items"]


def public_only(monkeypatch):
    calls = []
    def search(query, *, top_k):
        calls.append((query, top_k))
        return [SearchHit(1, "public", 0, "公开规则", "规则书", 0.2, frozenset({"fts"}))]
    monkeypatch.setattr(knowledge, "_search_global", search)
    monkeypatch.setattr(knowledge, "_search_module", lambda *a, **k: pytest.fail("普通 NPC 访问模组"))
    def context(hits, *, db_kind, profile):
        assert db_kind == knowledge.DB_KIND_GLOBAL_CORPUS and profile is None
        return "公开规则正文"
    monkeypatch.setattr(knowledge, "build_context", context)
    return calls


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("index", [0, 1])
def test_regular_isolation_full_points_runner(pair, monkeypatch, mode, index):
    profile, items = pair
    calls = public_only(monkeypatch)
    fake = FakeStream()
    manager = tasks_core.TaskManager(chat_client_factory=lambda *a: fake)
    _, events = run_chat(manager, payload(items[index]["npcId"], mode=mode))
    assert [event.event for event in events] == ["thinking", "token", "done"]
    prompt = fake.calls[0][0][0]["content"]
    assert all(point["text"] in prompt for point in items[index]["points"])
    assert not any(point["text"] in prompt for point in items[1-index]["points"])
    assert "公开规则正文" in prompt
    refs = events[-1].data["result"]["references"]
    assert refs and all(row["scope"] == "global" for row in refs)
    assert all(set(row) == {"docId", "titlePath", "scope", "score"} for row in refs)
    assert set(events[-1].data["result"]) == {"mode", "references"}
    assert calls == [("谁是幕后真凶？", 8)]


@pytest.mark.parametrize("mode", MODES)
def test_regular_template_contract(mode):
    template = npc_chat.load_template(mode, regular=True)
    filename = f"npc_chat_regular_{mode}.md"
    assert set(re.findall(r"\{([a-z_]+)\}", template)) == set(npc_chat.TEMPLATE_PLACEHOLDERS[filename])
    assert all(word in template for word in ("记忆边界", "其他角色的秘密", "不得编造", "自然推拒", "档位必须保持单调", "禁止提及书名"))
    prompt = npc_chat.render_prompt(mode, persona="人格{question}", context="公开{persona}",
        history=[npc_chat.HistoryMessage(role="user", content="先前")], question="问题", module_name="模组", points=[])
    assert all(word in prompt for word in ("人格{question}", "公开{persona}", "先前", "问题", "模组", "没有已授予"))


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("replacement", ["{unexpected}", "empty"])
def test_regular_template_invalid(mode, replacement, tmp_path, monkeypatch):
    monkeypatch.setattr(npc_chat, "TEMPLATE_DIR", tmp_path)
    (tmp_path/f"npc_chat_regular_{mode}.md").write_text(replacement, encoding="utf-8")
    with pytest.raises(ValueError, match="占位符"):
        npc_chat.load_template(mode, regular=True)


@pytest.mark.parametrize("mode", MODES)
def test_zero_template_byte_hash_frozen(mode):
    root = Path(__file__).resolve().parents[2]
    name = f"backend/app/templates/npc_chat_{mode}.md"
    baseline = subprocess.check_output(["git", "show", "17b0d13:"+name], cwd=root)
    assert hashlib.sha256((root/name).read_bytes()).digest() == hashlib.sha256(baseline).digest()


@pytest.mark.parametrize("finish", ["stop", "length", "aborted", "error", "exception"])
@pytest.mark.parametrize("is_zero", [False, True])
def test_session_terminal_timing_and_thinking(pair, monkeypatch, finish, is_zero):
    profile, items = pair
    item = zero(profile) if is_zero else items[0]
    monkeypatch.setattr(npc_chat, "retrieve_regular", lambda *a, **k: ("", []))
    monkeypatch.setattr(npc_chat, "retrieve", lambda *a, **k: ("", []))
    class Stream(FakeStream):
        async def chat_stream(self, *args, **kwargs):
            initial = npc_roster.read_session(profile, item["npcId"])["items"]
            assert len(initial) == 1 and initial[0]["role"] == "user"
            yield LlmStreamEvent.thinking(1, "私密思考不可落库")
            yield LlmStreamEvent.token(2, "完整")
            yield LlmStreamEvent.token(3, "正文")
            if finish == "error":
                yield LlmStreamEvent.error(4, "LLM_NETWORK_ERROR", "模拟错误")
            elif finish == "exception":
                raise ValueError("合成异常")
            else:
                yield LlmStreamEvent.done(4, finish, None)
    manager = tasks_core.TaskManager(chat_client_factory=lambda *a: Stream())
    task, events = run_chat(manager, payload(item["npcId"]))
    rows = npc_roster.read_session(profile, item["npcId"])["items"]
    assert [row["role"] for row in rows] == (["user", "assistant"] if finish in ("stop", "length") else ["user"])
    assert not any("私密思考" in row["content"] for row in rows)
    if len(rows) == 2:
        assert rows[1]["content"] == "完整正文"
    assert all(row["taskId"] == task.task_id and row["mode"] == "normal" and "+00:00" in row["createdAt"] for row in rows)
    assert npc_sessions.read_session(profile, item["npcId"])["items"] == rows
    assert npc_sessions.read_session(profile, items[1]["npcId"]) == {"exists": False, "items": []}
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=item["npcId"]) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_cancel_partial_only_user(pair, monkeypatch):
    profile, items = pair
    item = items[0]
    monkeypatch.setattr(npc_chat, "retrieve_regular", lambda *a, **k: ("", []))
    async def scenario():
        entered = asyncio.Event()
        class Blocking(FakeStream):
            async def chat_stream(self, *a, **k):
                yield LlmStreamEvent.token(1, "部分正文")
                entered.set()
                await asyncio.Event().wait()
        manager = tasks_core.TaskManager(chat_client_factory=lambda *a: Blocking())
        task = manager.create("npc_chat", payload(item["npcId"]))
        await asyncio.wait_for(entered.wait(), 5)
        await manager.cancel(task.task_id)
        assert manager.get(task.task_id).status == "cancelled"
    asyncio.run(scenario())
    assert [row["role"] for row in npc_roster.read_session(profile, item["npcId"])["items"]] == ["user"]


def test_session_api_restart_isolation_delete(pair, make_client):
    profile, items = pair
    first, second = [item["npcId"] for item in items]
    c = make_client()
    assert c.get(f"/api/npc/{first}/session").json() == {"exists": False, "items": []}
    for npc_id, content in ((first, "甲会话"), (second, "乙会话")):
        npc_roster.append_session_message(profile, npc_id, task_id="task", role="user", content=content, mode=None)
    before = c.get(f"/api/npc/{first}/session").json()
    assert set(before) == {"exists", "items"}
    assert before["items"][0]["content"] == "甲会话"
    assert set(before["items"][0]) == {"role", "content", "mode", "createdAt", "taskId"}
    assert make_client().get(f"/api/npc/{first}/session").json() == before
    assert c.get(f"/api/npc/{second}/session").json()["items"][0]["content"] == "乙会话"
    assert npc_sessions.session_path(profile, first).name == first+".db"
    assert c.delete(f"/api/npc/{first}").status_code == 200
    assert not npc_sessions.session_path(profile, first).exists()
    assert npc_sessions.session_path(profile, second).is_file()
    missing = c.get(f"/api/npc/{first}/session")
    assert missing.status_code == 404 and missing.json()["errorCode"] == "NPC_NOT_FOUND"
    config_core.save_config(config_core.load_config().model_copy(update={"active_profile": None}))
    absent = c.get(f"/api/npc/{second}/session")
    assert absent.status_code == 409 and absent.json()["errorCode"] == "PROFILE_REQUIRED"


def test_delete_failure_restores_session_and_roster(pair, monkeypatch):
    profile, items = pair
    npc_id = items[0]["npcId"]
    npc_roster.append_session_message(profile, npc_id, task_id="t", role="user", content="不可丢失", mode="soup")
    before = npc_roster.read_session(profile, npc_id)
    monkeypatch.setattr(npc_roster, "write_state", lambda *a: (_ for _ in ()).throw(OSError("模拟写入失败")))
    with pytest.raises(OSError):
        npc_roster.delete_item(profile, npc_id)
    assert npc_roster.read_session(profile, npc_id) == before


def test_session_write_failure_does_not_publish_success(pair, monkeypatch):
    profile, items = pair
    original = npc_sessions.append_message
    def fail_assistant(*args, **kwargs):
        if kwargs["role"] == "assistant":
            raise OSError("合成磁盘失败")
        return original(*args, **kwargs)
    monkeypatch.setattr(npc_sessions, "append_message", fail_assistant)
    monkeypatch.setattr(npc_chat, "retrieve_regular", lambda *a, **k: ("", []))
    _, events = run_chat(tasks_core.TaskManager(chat_client_factory=lambda *a: FakeStream()), payload(items[0]["npcId"]))
    assert events[-1].event == "error"
    assert [row["role"] for row in npc_roster.read_session(profile, items[0]["npcId"])["items"]] == ["user"]
