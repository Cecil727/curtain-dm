
"""D6R3 删除、清空候选与全局显示开关，tmp 档案全离线。"""
import copy
import json
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core import candidates, config as config_core, memory_points, npc_roster
from test_npc_roster import memory_for, seed_id, setup_roster
from test_npc_portrait import body, png_bytes


def test_delete_cascade_and_preserve_other_bytes(setup_roster, client, monkeypatch):
    profile, state = setup_roster
    one, two = [npc_roster.assemble_preset(profile, value, seed_id()) for value in state["selectedIds"]]
    npc_roster.set_portrait(profile, one["npcId"], body()["imageBase64"], "image/png")
    other = json.dumps(two, ensure_ascii=False, indent=2).encode()
    path = npc_roster.portrait_path(profile, one["npcId"], "png")
    calls = []
    original = npc_roster.atomic_write_text
    def spy(target, text):
        calls.append(target)
        return original(target, text)
    monkeypatch.setattr(npc_roster, "atomic_write_text", spy)
    response = client.delete(f'/api/npc/{one["npcId"]}')
    assert response.status_code == 200 and response.json() == {"deletedNpcId": one["npcId"]}
    roster = npc_roster.read_state(profile)
    assert roster["items"] == [two] and json.dumps(roster["items"][0], ensure_ascii=False, indent=2).encode() == other
    assert not path.exists() and calls == [npc_roster.state_path(profile)]
    assert client.delete(f'/api/npc/{one["npcId"]}').status_code == 404
    replacement = npc_roster.assemble_preset(profile, one["characterId"], seed_id())
    assert replacement["npcId"] != one["npcId"]


@pytest.mark.parametrize("npc_id", ["missing", uuid4().hex, "a" * 32])
def test_delete_unknown(setup_roster, client, npc_id):
    response = client.delete(f"/api/npc/{npc_id}")
    assert response.status_code == 404 and response.json()["errorCode"] == "NPC_NOT_FOUND"


def test_delete_no_profile(data_dir, client):
    response = client.delete(f"/api/npc/{uuid4().hex}")
    assert response.status_code == 409 and response.json()["errorCode"] == "PROFILE_REQUIRED"


def test_delete_roster_failure_restores_portrait(setup_roster, monkeypatch):
    profile, state = setup_roster
    item = npc_roster.assemble_preset(profile, state["selectedIds"][0], seed_id())
    npc_roster.set_portrait(profile, item["npcId"], body()["imageBase64"], "image/png")
    path = npc_roster.portrait_path(profile, item["npcId"], "png")
    before = npc_roster.state_path(profile).read_bytes()
    def fail(*args):
        raise OSError("roster write failure")
    monkeypatch.setattr(npc_roster, "atomic_write_text", fail)
    with pytest.raises(OSError):
        npc_roster.delete_item(profile, item["npcId"])
    assert path.read_bytes() == png_bytes() and npc_roster.state_path(profile).read_bytes() == before


@pytest.mark.parametrize("assembled", [0, 1, 2])
@pytest.mark.parametrize("confirmed", [False, True])
def test_clear_keeps_assembled_confirmation_and_roster(setup_roster, client, monkeypatch, assembled, confirmed):
    profile, state = setup_roster
    memory = memory_for(profile, state, confirmed=confirmed)
    state["confirmedAt"] = "stable"
    candidates.write_state(profile, state)
    keep = state["selectedIds"][:assembled]
    for value in keep:
        npc_roster.assemble_preset(profile, value, seed_id())
    roster_path = npc_roster.state_path(profile)
    before = roster_path.read_bytes() if roster_path.exists() else None
    calls = []
    for module in (candidates, memory_points):
        original = module.atomic_write_text
        def spy(path, text, original=original):
            calls.append(path)
            return original(path, text)
        monkeypatch.setattr(module, "atomic_write_text", spy)
    response = client.put("/api/modules/candidates", json={
        "removedIds": [], "selectedIds": [], "confirmed": False, "clearUnassembled": True,
    })
    assert response.status_code == 200
    saved = candidates.read_state(profile)
    points = memory_points.read_state(profile)
    assert [row["id"] for row in saved["items"]] == keep and saved["selectedIds"] == keep
    assert saved["confirmed"] is True and saved["confirmedAt"] == "stable"
    assert [row["characterId"] for row in points["items"]] == keep
    assert points["confirmed"] == memory["confirmed"] and points["confirmedAt"] == memory["confirmedAt"]
    assert points["items"] == memory["items"][:assembled]
    assert calls == [candidates.state_path(profile), memory_points.state_path(profile)]
    assert (roster_path.read_bytes() if roster_path.exists() else None) == before
    if keep:
        response = client.put("/api/modules/candidates", json={
            "removedIds": [], "selectedIds": keep, "confirmed": True,
        })
        assert response.status_code == 200 and response.json()["selectedIds"] == keep


def test_clear_failure_rolls_candidates_back(setup_roster, monkeypatch):
    profile, state = setup_roster
    memory_for(profile, state)
    before = candidates.state_path(profile).read_bytes()
    def fail(*args):
        raise OSError("memory write failure")
    monkeypatch.setattr(memory_points, "write_state", fail)
    with pytest.raises(OSError):
        candidates.clear_unassembled(profile)
    assert candidates.state_path(profile).read_bytes() == before


def test_clear_missing_and_profile_errors(data_dir, client):
    request = {"removedIds": [], "selectedIds": [], "confirmed": False, "clearUnassembled": True}
    assert client.put("/api/modules/candidates", json=request).status_code == 409
    config_core.create_profile("empty")
    config_core.set_active_profile("empty")
    response = client.put("/api/modules/candidates", json=request)
    assert response.status_code == 422 and response.json()["errorCode"] == "CANDIDATES_INVALID"


def test_setting_default_patch_states_public_persistence(data_dir, client):
    assert config_core.AppConfig().show_original_module_name is True
    assert client.get("/api/system/config").json()["showOriginalModuleName"] is True
    assert client.put("/api/system/config", json={"showOriginalModuleName": False}).json()["showOriginalModuleName"] is False
    assert client.put("/api/system/config", json={}).json()["showOriginalModuleName"] is False
    assert config_core.load_config().show_original_module_name is False
    assert client.get("/api/system/config").json()["showOriginalModuleName"] is False
    assert client.put("/api/system/config", json={"showOriginalModuleName": True}).json()["showOriginalModuleName"] is True
    response = client.put("/api/system/config", json={"showOriginalModuleName": None})
    assert response.status_code == 422 and response.json()["errorCode"] == "CONFIG_INVALID"


@pytest.mark.parametrize("value", [None, 1, "false", []])
def test_setting_rejects_non_boolean(value):
    with pytest.raises(ValidationError):
        config_core.AppConfigPatch.model_validate({"showOriginalModuleName": value})


def test_clear_foreign_roster_not_kept(setup_roster):
    profile, state = setup_roster
    npc_roster.assemble_preset(profile, state["selectedIds"][0], seed_id())
    before = npc_roster.state_path(profile).read_bytes()
    state["moduleId"] = "foreign"
    candidates.write_state(profile, state)
    assert candidates.clear_unassembled(profile)["items"] == []
    assert npc_roster.state_path(profile).read_bytes() == before
