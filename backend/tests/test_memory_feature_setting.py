"""记忆点可选流程：全局默认、候选批次快照、自动接受及旧档案兼容。"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.core import prepare_source
from app.core import candidates, config, memory_points, tasks
from app.core.llm import ChatResult

PROFILE = "记忆点开关测试"
MODULE = "测试模组"
SOURCE = "村长拥有地图。村长负责夜巡。学者知道入口。"


class FakeClient:
    def __init__(self, output: str):
        self.output = output

    async def detect_reasoning(self):
        return False

    async def chat(self, messages, **_kwargs):
        prompt = messages[0]["content"]
        if prompt.startswith("请独立核验角色记忆点"):
            claims = json.loads(prompt.split("待核验 JSON\n", 1)[1])
            return ChatResult(json.dumps([claim["id"] for claim in claims]), "stop", None, "fake")
        return ChatResult(content=self.output, finish_reason="stop", usage=None, model="fake")


@pytest.fixture()
def profile(data_dir, monkeypatch):
    config.create_profile(PROFILE)
    config.set_active_profile(PROFILE)
    config.resolve_profile_path(PROFILE, "modules", MODULE).mkdir(parents=True)
    monkeypatch.setattr(prepare_source, "read_snapshot", lambda *_: prepare_source.Snapshot(
        None, (prepare_source.Passage("S1", SOURCE, "正文.txt", 1),)))
    return PROFILE


def test_default_false_legacy_config_read_has_no_side_effect(data_dir, client):
    assert client.get("/api/system/config").json()["memoryPointsEnabled"] is False
    path = config.get_config_path()
    # 兼容缺少新字段的旧配置，读取不迁移写盘。
    path.write_text('{"archivePolicy":"ask"}', encoding="utf-8")
    before = path.read_bytes()
    assert config.load_config().memory_points_enabled is False
    assert client.get("/api/system/config").json()["memoryPointsEnabled"] is False
    assert path.read_bytes() == before


@pytest.mark.parametrize("value", [None, 0, 1, "true", "false"])
def test_setting_rejects_non_boolean(client, value):
    response = client.put("/api/system/config", json={"memoryPointsEnabled": value})
    assert response.status_code == 422
    assert response.json()["errorCode"] == "CONFIG_INVALID"


def test_toggle_persists_without_touching_existing_points(profile, client):
    state = candidates.new_state(MODULE, "id", "fake", False, [{"name": "村长", "summary": "守护村庄"}])
    candidates.write_state(profile, state)
    memory = memory_points.new_state(MODULE, "id", "fake", False, [{"characterId": state["items"][1]["id"],
        "characterName": "村长", "points": [{"id": "point", "text": "持有地图", "sourceQuote": "地图"}]}], [])
    memory_points.write_state(profile, memory)
    paths = [candidates.state_path(profile), memory_points.state_path(profile)]
    before = [p.read_bytes() for p in paths]
    for value in (True, False, True):
        assert client.put("/api/system/config", json={"memoryPointsEnabled": value}).json()["memoryPointsEnabled"] is value
        assert config.load_config().memory_points_enabled is value
        assert client.put("/api/system/config", json={"archivePolicy": "auto"}).json()["memoryPointsEnabled"] is value
        assert [p.read_bytes() for p in paths] == before


@pytest.mark.parametrize("enabled", [False, True])
def test_parse_latches_setting_at_task_creation(profile, enabled):
    async def scenario():
        config.patch_config(config.AppConfigPatch(memoryPointsEnabled=enabled))
        manager = tasks.TaskManager(chat_client_factory=lambda *_: FakeClient('[{"name":"村长","summary":"守护村庄"}]'))
        first = manager.create("npc_candidates", {"moduleName": MODULE})
        # runner 尚未调度；创建后修改配置也不能改变此批。
        config.patch_config(config.AppConfigPatch(memoryPointsEnabled=not enabled))
        events = [event async for event in manager.stream_events(first.task_id)]
        assert events[-1].event == "done"
        state = candidates.read_state(profile)
        assert state["memoryPointsEnabled"] is enabled
        second = manager.create("npc_candidates", {"moduleName": MODULE})
        events = [event async for event in manager.stream_events(second.task_id)]
        assert events[-1].event == "done"
        assert candidates.read_state(profile)["memoryPointsEnabled"] is not enabled
    asyncio.run(scenario())


@pytest.mark.parametrize("mode", [False, True, None])
def test_memory_uses_batch_mode_and_accepts_all_points(profile, client, mode):
    state = candidates.new_state(MODULE, candidates.validate_module(profile, MODULE), "fake", False,
        [{"name": "村长", "summary": "守护村庄"}])
    if mode is None:
        state.pop("memoryPointsEnabled")
    else:
        state["memoryPointsEnabled"] = mode
    candidates.write_state(profile, state)
    candidates.update_state(profile, [], [state["items"][1]["id"]], True)
    # 与批次相反的全局设置，不影响既有批次。
    config.patch_config(config.AppConfigPatch(memoryPointsEnabled=mode is False))
    fake = FakeClient(json.dumps([
        {"text": "持有地图", "sourceQuote": "村长拥有地图"},
        {"text": "负责夜巡", "sourceQuote": "村长负责夜巡"},
        {"text": "知道入口", "sourceQuote": "学者知道入口"},
    ], ensure_ascii=False))
    async def scenario():
        manager = tasks.TaskManager(chat_client_factory=lambda *_: fake)
        task = manager.create("npc_memory_points", {"moduleName": MODULE})
        return [event async for event in manager.stream_events(task.task_id)]
    events = asyncio.run(scenario())
    assert events[-1].event == "done"
    memory = memory_points.read_state(profile)
    assert memory["confirmed"] is (mode is False)
    assert bool(memory["confirmedAt"]) is (mode is False)
    assert len(memory["items"][0]["points"]) == 2
    assert events[-1].data["result"]["discardedCount"] == 1
    assert client.get("/api/modules/candidates").json()["state"]["memoryPointsEnabled"] is (mode is not False)
    # 旧批次继续手动确认，不改写候选文件。
    if mode is None:
        assert "memoryPointsEnabled" not in candidates.read_state(profile)
