"""D6R2 roster、预设装配与模板登记契约；全离线。"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from app.core import candidates, config as config_core, memory_points, npc_roster, npc_chat, npc_archive
from app.core.console import prompts
from app.core.presets import library as preset_library

MODULE = "装配模组"


@pytest.fixture()
def setup_roster(data_dir: Path) -> tuple[str, dict]:
    profile = "装配档案"
    config_core.create_profile(profile)
    config_core.set_active_profile(profile)
    config_core.resolve_profile_path(profile, "modules", MODULE).mkdir(parents=True)
    state = candidates.new_state(MODULE, candidates.validate_module(profile, MODULE), "fake", False, [
        {"name": "村长", "summary": "守护村庄"}, {"name": "学者", "summary": "研究山洞"},
        {"name": "路人", "summary": "不选"},
    ])
    state["confirmed"] = True
    state["selectedIds"] = [row["id"] for row in state["items"][1:3]]
    candidates.write_state(profile, state)
    return profile, state


def memory_for(profile: str, state: dict, confirmed: bool = True, failed: bool = False) -> dict:
    memory = memory_points.new_state(MODULE, state["moduleId"], "fake", False, [
        {"characterId": row["id"], "characterName": row["name"], "points": [
            {"id": "point-" + str(index), "text": "秘密", "sourceQuote": " A\n B "},
        ]} for index, row in enumerate(state["items"][1:3])
    ], [])
    memory["confirmed"] = confirmed
    memory["confirmedAt"] = "2026-10-10T00:00:00Z" if confirmed else None
    if failed:
        memory["failedCharacters"] = [{"characterId": state["selectedIds"][0], "characterName": "村长", "reason": "失败"}]
    memory_points.write_state(profile, memory)
    return memory


def seed_id() -> str:
    library = preset_library.load_library()
    return next(character.id for group in library.groups for character in group.characters)


@pytest.mark.parametrize("raw", ["", " ", "broken", "[]", "null", "{}", '{"name":"A"}',
                               '{"name":" ","description":"B"}', '{"name":"A","description":5}'])
def test_card_parser_rejects_bad_card(raw: str) -> None:
    with pytest.raises(npc_roster.AssembledCardParseError):
        npc_roster.parse_assembled_card(raw)


@pytest.mark.parametrize("fenced", [False, True])
def test_card_parser_preserves_data(fenced: bool) -> None:
    card = {"name": "人物", "description": "设定", "first_mes": "", "tags": ["tag"], "extensions": {"nested": [1]}}
    raw = json.dumps(card, ensure_ascii=False)
    fence = chr(96) * 3
    assert npc_roster.parse_assembled_card(fence + "json\n" + raw + "\n" + fence if fenced else raw) == card


# 冻结已有表；新表单独登记，再合并逐模板校验。
FROZEN_TEMPLATE_PLACEHOLDERS = {
    **{prompts.TEMPLATE_FILENAMES[name]: values for name, values in prompts.ALL_TEMPLATE_PLACEHOLDERS.items()},
    "npc_candidates.md": ("module_name", "module_text"),
    "npc_memory_points.md": ("module_name", "character_name", "character_summary", "module_text"),
}
D6R2_TEMPLATE_PLACEHOLDERS = {
    "npc_assembly.md": ("module_name", "character_name", "character_summary", "memory_points", "module_text"),
}
# D8R2 监督方裁定登记：音频两模板按测试注释「新表单独登记，再合并逐模板校验」扩展路径接入；
# core/audio/prompts.py 有意不扩冻结的 console 登记表，占位符契约以其 load_template 为准（{request}）。
D8R2_AUDIO_TEMPLATE_PLACEHOLDERS = {
    "audio_rewrite.md": ("request",),
    "audio_fallback.md": ("request",),
}
ALL_TEMPLATE_PLACEHOLDERS = {**FROZEN_TEMPLATE_PLACEHOLDERS, **D6R2_TEMPLATE_PLACEHOLDERS, **D8R2_AUDIO_TEMPLATE_PLACEHOLDERS, **npc_chat.TEMPLATE_PLACEHOLDERS, **npc_archive.TEMPLATE_PLACEHOLDERS}


def test_all_template_registration_and_single_pass() -> None:
    root = npc_roster._TEMPLATE_PATH.parent
    assert {path.name for path in root.glob("*.md")} == set(ALL_TEMPLATE_PLACEHOLDERS)
    assert npc_roster.TEMPLATE_PLACEHOLDERS == D6R2_TEMPLATE_PLACEHOLDERS["npc_assembly.md"]
    for name, placeholders in ALL_TEMPLATE_PLACEHOLDERS.items():
        text = (root / name).read_text(encoding="utf-8")
        assert set(re.findall(r"\{([a-z_]+)\}", text)) == set(placeholders), name
    rendered = npc_roster.render_prompt(MODULE, "村长", "{module_text}", [], "资料 {character_name}")
    assert "资料 {character_name}" in rendered and "{module_text}" in rendered


def test_storage_atomic_roundtrip_single_file_and_camelcase(setup_roster, monkeypatch) -> None:
    profile, state = setup_roster
    assert npc_roster.read_state(profile) is None
    calls = []
    original = npc_roster.atomic_write_text
    def record(path, text):
        calls.append(path)
        original(path, text)
    monkeypatch.setattr(npc_roster, "atomic_write_text", record)
    one = npc_roster.assemble_preset(profile, state["selectedIds"][0], seed_id())
    two = npc_roster.assemble_preset(profile, state["selectedIds"][1], seed_id())
    saved = npc_roster.read_state(profile)
    assert saved == {"version": 1, "moduleName": MODULE, "moduleId": state["moduleId"], "items": [one, two]}
    assert calls == [npc_roster.state_path(profile)] * 2
    assert npc_roster.state_path(profile).name == "npc_roster.json"
    assert not npc_roster.state_path(profile).read_bytes().startswith(bytes([239, 187, 191]))
    assert set(one) == {"npcId", "characterId", "name", "origin", "presetCharacterId", "card", "points", "assembledAt", "hasPortrait"}
    assert re.fullmatch("[0-9a-f]{32}", one["npcId"])
    assert one["hasPortrait"] is False and one["assembledAt"]
    assert not config_core.resolve_profile_path(profile, "npc").exists()
    before = npc_roster.state_path(profile).read_bytes()
    def fail(*args):
        raise OSError("atomic failure")
    monkeypatch.setattr(npc_roster, "atomic_write_text", fail)
    with pytest.raises(OSError):
        npc_roster.write_state(profile, saved)
    assert npc_roster.state_path(profile).read_bytes() == before


def test_storage_rejects_version(setup_roster) -> None:
    profile, _ = setup_roster
    with pytest.raises(ValueError):
        npc_roster.write_state(profile, {"version": 2})


def test_preset_deepcopy_and_original_name(setup_roster) -> None:
    profile, state = setup_roster
    preset = seed_id()
    original = copy.deepcopy(preset_library.load_library().find_character(preset).card)
    card = npc_roster.preset_card(preset, "村长")
    card["tags"] = ["changed"]
    assert preset_library.load_library().find_character(preset).card == original
    item = npc_roster.assemble_preset(profile, state["selectedIds"][0], preset)
    assert item["card"] == original
    assert item["card"]["name"] == original["name"] and item["name"] == "村长"
    assert item["origin"] == "preset" and item["presetCharacterId"] == preset
    assert preset_library.load_library().find_character(preset).card == original


@pytest.mark.parametrize("mode", ["confirmed", "draft", "failed", "missing", "no-row", "empty"])
def test_memory_snapshot_states_and_decoupling(setup_roster, mode: str) -> None:
    profile, state = setup_roster
    memory = memory_for(profile, state, confirmed=mode != "draft", failed=mode == "failed") if mode != "missing" else None
    if mode in ("no-row", "empty"):
        if mode == "no-row":
            memory["items"] = []
        else:
            memory["items"][0]["points"] = []
        memory_points.write_state(profile, memory)
    expected = copy.deepcopy(memory["items"][0]["points"]) if mode == "confirmed" else []
    item = npc_roster.assemble_preset(profile, state["selectedIds"][0], seed_id())
    assert item["points"] == expected
    if memory:
        memory["items"] = []
        memory_points.write_state(profile, memory)
        memory_points.state_path(profile).unlink()
    assert npc_roster.read_state(profile)["items"][0]["points"] == expected


@pytest.mark.parametrize("field", ["moduleName", "moduleId"])
def test_snapshot_rejects_foreign_module(setup_roster, field: str) -> None:
    profile, state = setup_roster
    memory = memory_for(profile, state)
    memory[field] = "foreign"
    memory_points.write_state(profile, memory)
    with pytest.raises(memory_points.CandidatesNotConfirmedError):
        npc_roster.assemble_preset(profile, state["selectedIds"][0], seed_id())
    assert npc_roster.read_state(profile) is None
