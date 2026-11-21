"""D7R4 合成会话注入与同步现场记忆点编辑；无服务、无真实凭据。"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest

from app.core import npc_archive, npc_chat, npc_roster, tasks as tasks_core
from app.core import fsatomic
from app.db import npc_sessions
from test_npc_archive import archive_npc
from test_npc_chat import FakeStream, payload, run_chat


def append(profile, npc_id, task, role, content):
    npc_roster.append_session_message(profile, npc_id, task_id=task, role=role,
                                      content=content, mode="normal")


def rounds(profile, npc_id, count):
    for n in range(count):
        append(profile, npc_id, str(n), "user", f"提问[{n:02d}]")
        append(profile, npc_id, str(n), "assistant", f"回复[{n:02d}]")


@pytest.mark.parametrize("count", [0, 1, 20, 21, 25])
@pytest.mark.parametrize("with_card", [False, True])
def test_history_exact_format_round_limit_and_watermark(archive_npc, count, with_card):
    profile, npc_id, _ = archive_npc
    watermark = 0
    if with_card:
        rounds(profile, npc_id, 3)
        watermark = npc_sessions.max_message_id(profile, npc_id)
        card = npc_archive.edit_card(profile, npc_id, "旧卡{question}全文")
        card["watermark"] = watermark
        fsatomic.atomic_write_text(npc_archive.archive_path(profile, npc_id), json.dumps(card, ensure_ascii=False))
    for n in range(count):
        append(profile, npc_id, f"new-{n}", "user", f"新问[{n:02d}]")
        append(profile, npc_id, f"new-{n}", "assistant", f"新答[{n:02d}]")
    expected = "\n".join(f"user: 新问[{n:02d}]\nassistant: 新答[{n:02d}]"
                         for n in range(max(0, count-20), count))
    if with_card:
        expected = "【前情归档】\n旧卡{question}全文" + ("\n\n【近期对话】\n" + expected if expected else "")
    assert npc_chat.build_history(profile, npc_id, task_id="current") == expected
    if count == 0:
        assert not npc_sessions.session_path(profile, npc_id).exists() if not with_card else watermark == 6


def test_hanging_user_interleaving_and_current_task_exclusion(archive_npc):
    profile, npc_id, _ = archive_npc
    rounds(profile, npc_id, 1)
    for n in range(19):
        append(profile, npc_id, f"hang-{n}", "user", f"悬空[{n:02d}]")
    append(profile, npc_id, "current", "user", "本任务问题")
    append(profile, npc_id, "current", "assistant", "本任务旧回复")
    append(profile, npc_id, "late", "user", "最新问题")
    append(profile, npc_id, "hang-18", "assistant", "迟到的交错回复")
    history = npc_chat.build_history(profile, npc_id, task_id="current")
    assert history == "\n".join([*(f"user: 悬空[{n:02d}]" for n in range(19)),
                                "user: 最新问题", "assistant: 迟到的交错回复"])
    assert "本任务" not in history and "提问[00]" not in history and "回复[00]" not in history


def test_history_no_character_truncation(archive_npc):
    profile, npc_id, _ = archive_npc
    long = "😀长文" * 5000
    append(profile, npc_id, "old", "user", long)
    assert npc_chat.build_history(profile, npc_id, task_id="current") == "user: " + long


@pytest.mark.parametrize("scope", ["prepare", "play"])
@pytest.mark.parametrize("finish", ["stop", "aborted", "error"])
def test_refresh_latest_npc_answer_preserves_turn_and_scope(client, archive_npc, monkeypatch, scope, finish):
    profile, npc_id, _ = archive_npc
    other_scope = "play" if scope == "prepare" else "prepare"
    for task_id, role, text in [
        ("first", "user", "更早的问题"),
        ("first", "assistant", "更早的回答"),
        ("latest", "user", "原问题"),
        ("latest", "assistant", "将要替换的旧回答"),
    ]:
        npc_roster.append_session_message(profile, npc_id, task_id=task_id, role=role,
                                         content=text, mode="prophecy", scope=scope)
    npc_roster.append_session_message(profile, npc_id, task_id="other", role="user",
                                     content="另一范围问题", mode="normal", scope=other_scope)
    old, rows, _ = npc_archive.generation_input(profile, npc_id, scope)
    card = npc_archive.commit_generated(profile, npc_id, old, rows, "包含旧回答的归档", "fake", scope)
    npc_roster.append_session_message(profile, npc_id, task_id="pending", role="user",
                                     content="后来的未完成问题", mode="normal", scope=scope)
    monkeypatch.setattr(npc_chat, "retrieve_regular", lambda *a, **k: ("", []))
    fake = FakeStream(finish=finish, error="LLM_UPSTREAM_ERROR" if finish == "error" else None)
    manager = tasks_core.TaskManager(chat_client_factory=lambda *a: fake)
    from app.api.modules import npc as npc_api, tasks as tasks_api
    monkeypatch.setattr(npc_api, "_manager", lambda: manager)
    monkeypatch.setattr(tasks_api, "_manager", lambda: manager)
    request = payload(npc_id, scope=scope, query="原问题", retryOf="latest")
    before = npc_roster.read_session(profile, npc_id, scope)["items"]
    other_before = npc_roster.read_session(profile, npc_id, other_scope)
    with client:
        response = client.post("/api/npc/chat", json=request)
        assert response.status_code == 200
        task_id = response.json()["taskId"]
        event_response = client.get(f"/api/tasks/{task_id}/events")
    assert event_response.status_code == 200
    prompt = fake.calls[0][0][0]["content"]
    assert prompt.count("原问题") == 1 and "更早的回答" in prompt
    for excluded in ("将要替换的旧回答", "包含旧回答的归档", "后来的未完成问题", "另一范围问题"):
        assert excluded not in prompt
    assert npc_roster.read_session(profile, npc_id, other_scope) == other_before
    after = npc_roster.read_session(profile, npc_id, scope)["items"]
    if finish == "stop":
        assert after[:2] == before[:2] and after[4:] == before[4:]
        assert after[2] == before[2] | {"taskId": task_id}
        assert (after[3]["role"], after[3]["content"], after[3]["mode"], after[3]["taskId"]) == (
            "assistant", "是。", "prophecy", task_id,
        )
        assert npc_archive.read_card(profile, npc_id, scope) is None
        assert "SESSION_CONFLICT" in run_chat(manager, request)[1][-1].data.values()
        assert len(fake.calls) == 1
    else:
        assert after == before
        assert npc_archive.read_card(profile, npc_id, scope) == card


def test_archive_snapshot_cannot_commit_answer_replaced_by_refresh(archive_npc):
    profile, npc_id, _ = archive_npc
    rounds(profile, npc_id, 1)
    old, rows, _ = npc_archive.generation_input(profile, npc_id)
    npc_archive.replace_latest_answer(profile, npc_id, retry_of="0", task_id="new",
                                      query="提问[00]", content="新答", mode="normal", scope="play")
    with pytest.raises(ValueError, match="NPC 会话已变化"):
        npc_archive.commit_generated(profile, npc_id, old, rows, "过期摘要", "fake")


@pytest.mark.parametrize("archived_rounds", [0, 1, 21])
def test_delete_latest_npc_turn_removes_both_rows_and_archived_context(client, archive_npc, archived_rounds):
    profile, npc_id, other = archive_npc
    rounds(profile, npc_id, archived_rounds)
    stale_archive = None
    if archived_rounds:
        old, rows, _ = npc_archive.generation_input(profile, npc_id)
        npc_archive.commit_generated(profile, npc_id, old, rows, "已归档摘要", "fake")
        stale_archive = npc_archive.archive_path(profile, npc_id).read_bytes()
    for index in range(archived_rounds, 21):
        append(profile, npc_id, str(index), "user", f"提问[{index:02d}]")
        append(profile, npc_id, str(index), "assistant", f"回复[{index:02d}]")
    rounds(profile, other, 1)
    root = f"/api/npc/{npc_id}/session"
    target = {"profile": profile, "taskId": "20"}
    assert client.delete(root + "/latest", params=target | {"taskId": "19"}).status_code == 409
    assert client.delete(root + "/latest", params=target | {"profile": "其他档案"}).status_code == 409
    assert client.delete(root + "/latest", params=target).status_code == 204
    assert client.delete(root + "/latest", params=target).status_code == 409
    assert len(client.get(root).json()["items"]) == 40
    assert len(npc_sessions.read_session(profile, other)["items"]) == 2
    if archived_rounds == 21:
        path = npc_archive.archive_path(profile, npc_id)
        assert not path.exists()
        path.write_bytes(stale_archive)  # 文件清理失败时，旧内容仍不能读回或进入 prompt。
        assert npc_archive.read_card(profile, npc_id) is None
    history = npc_chat.build_history(profile, npc_id, task_id="next")
    assert "提问[20]" not in history and "回复[20]" not in history
    if archived_rounds == 1:
        assert "已归档摘要" in history and "提问[01]" in history
    else:
        assert "已归档摘要" not in history and "提问[00]" in history
    if archived_rounds == 21:
        old, rows, _ = npc_archive.generation_input(profile, npc_id)
        assert old is None and len(rows) == 40
        npc_archive.commit_generated(profile, npc_id, old, rows, "剩余会话的新摘要", "fake")
        assert npc_archive.read_card(profile, npc_id)["content"] == "剩余会话的新摘要"


@pytest.mark.parametrize("mode", ["normal", "prophecy", "soup"])
@pytest.mark.parametrize("is_zero", [False, True])
@pytest.mark.parametrize("with_card", [False, True])
def test_runner_injects_server_history_only_once(archive_npc, monkeypatch, mode, is_zero, with_card):
    profile, npc_id, _ = archive_npc
    if is_zero:
        roster = npc_roster.read_state(profile)
        roster["items"][0]["characterId"] = "npc-zero"
        npc_roster.write_state(profile, roster)
    if with_card:
        npc_archive.edit_card(profile, npc_id, "归档独特事实")
    append(profile, npc_id, "old", "user", "上轮问题")
    append(profile, npc_id, "old", "assistant", "上轮回答")
    monkeypatch.setattr(npc_chat, "retrieve", lambda *a, **k: ("", []))
    monkeypatch.setattr(npc_chat, "retrieve_regular", lambda *a, **k: ("", []))
    fake = FakeStream()
    task, events = run_chat(tasks_core.TaskManager(chat_client_factory=lambda *a: fake),
                            payload(npc_id, mode=mode, query="当前独特问题"))
    prompt = fake.calls[0][0][0]["content"]
    assert "user: 上轮问题\nassistant: 上轮回答" in prompt
    assert ("【前情归档】\n归档独特事实" in prompt) == with_card
    assert prompt.count("当前独特问题") == 1
    assert events[-1].event == "done"
    rows = npc_roster.read_session(profile, npc_id)["items"]
    assert [r["role"] for r in rows if r["taskId"] == task.task_id] == ["user", "assistant"]


@pytest.mark.parametrize("text", ["字", "字"*400, "  字  ", "  "+"字"*400+"  ", "😀"*400])
def test_points_add_delete_full_response_and_disk(archive_npc, client, text):
    profile, npc_id, _ = archive_npc
    url = f"/api/npc/{npc_id}/points"
    response = client.post(url, json={"text": text})
    assert response.status_code == 200
    points = response.json()["points"]
    assert len(points) == 1
    point = points[0]
    assert set(point) == {"id", "text", "sourceQuote"}
    assert UUID(hex=point["id"]).version == 4 and len(point["id"]) == 32
    assert point["text"] == text.strip() and point["sourceQuote"] == "（主持人现场添加）"
    assert client.get('/api/npc/roster').json()["state"]["items"][0]["points"] == points
    assert npc_roster.read_state(profile)["items"][0]["points"] == points
    assert client.delete(url+'/'+point["id"]).json() == {"points": []}
    missing = client.delete(url+'/'+point["id"])
    assert missing.status_code == 404 and missing.json()["errorCode"] == "POINT_NOT_FOUND"
    assert npc_roster.read_state(profile)["items"][0]["points"] == []


@pytest.mark.parametrize("body", [{"text": ""}, {"text": "  "}, {"text": "字"*401}, {"text": 1}, {}, {"text": "a", "extra": True}])
def test_points_invalid(archive_npc, client, body):
    _, npc_id, _ = archive_npc
    response = client.post(f"/api/npc/{npc_id}/points", json=body)
    assert response.status_code == 422 and response.json()["errorCode"] == "CONFIG_INVALID"


@pytest.mark.parametrize("method", ["post", "delete"])
@pytest.mark.parametrize("gate", ["missing", "zero", "profile"])
def test_points_gates(archive_npc, client, method, gate):
    from app.core import config as config_core
    profile, npc_id, _ = archive_npc
    if gate == "missing":
        npc_id = uuid4().hex
        status, code = 404, "NPC_NOT_FOUND"
    elif gate == "zero":
        state = npc_roster.read_state(profile)
        state["items"][0]["characterId"] = "npc-zero"
        npc_roster.write_state(profile, state)
        status, code = 409, "NPC_POINTS_READ_ONLY"
    else:
        config_core.save_config(config_core.load_config().model_copy(update={"active_profile": None}))
        status, code = 409, "PROFILE_REQUIRED"
    response = (client.post(f"/api/npc/{npc_id}/points", json={"text": "记忆"}) if method == "post"
                else client.delete(f"/api/npc/{npc_id}/points/nonexistent"))
    assert response.status_code == status and response.json()["errorCode"] == code


def test_delete_point_immediately_changes_next_runner_prompt(archive_npc, monkeypatch, client):
    profile, npc_id, _ = archive_npc
    point = client.post(f"/api/npc/{npc_id}/points", json={"text": "不可泄露的钻石暗语"}).json()["points"][0]
    fake = FakeStream()
    monkeypatch.setattr(npc_chat, "retrieve_regular", lambda *a, **k: ("", []))
    manager = tasks_core.TaskManager(chat_client_factory=lambda *a: fake)
    run_chat(manager, payload(npc_id))
    assert point["text"] in fake.calls[-1][0][0]["content"]
    assert client.delete(f"/api/npc/{npc_id}/points/{point['id']}").status_code == 200
    run_chat(manager, payload(npc_id))
    assert point["text"] not in fake.calls[-1][0][0]["content"]
    assert npc_roster.read_state(profile)["items"][0]["points"] == []


@pytest.mark.parametrize("operation", ["add", "delete"])
def test_points_atomic_write_failure_preserves_disk(archive_npc, monkeypatch, operation):
    profile, npc_id, _ = archive_npc
    point = npc_roster.add_point(profile, npc_id, "已有记忆")[0]
    path = npc_roster.state_path(profile)
    before = path.read_bytes()
    def fail(*a):
        raise OSError("合成原子替换失败")
    monkeypatch.setattr(fsatomic.os, "replace", fail)
    with pytest.raises(OSError, match="原子替换"):
        if operation == "add":
            npc_roster.add_point(profile, npc_id, "不能落盘")
        else:
            npc_roster.delete_point(profile, npc_id, point["id"])
    assert path.read_bytes() == before
    assert not list(path.parent.glob('.npc_roster.json.*.tmp'))


def test_concurrent_points_updates_no_lost_changes(archive_npc):
    profile, npc_id, _ = archive_npc
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda n: npc_roster.add_point(profile, npc_id, f"点{n}"), range(12)))
    points = npc_roster.read_state(profile)["items"][0]["points"]
    assert len(points) == 12 and len({p["id"] for p in points}) == 12
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda p: npc_roster.delete_point(profile, npc_id, p["id"]), points[:6]))
    remaining = npc_roster.read_state(profile)["items"][0]["points"]
    assert {p["id"] for p in remaining} == {p["id"] for p in points[6:]}
