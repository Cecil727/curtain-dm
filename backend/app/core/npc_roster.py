"""第三轮 NPC 装配：档案 roster、门控、卡片解析与知识快照。"""
from __future__ import annotations

import copy
import json
import re
import threading
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core import candidates, memory_points
from app.core import config as config_core
from app.core.fsatomic import atomic_write_text, utc_now_iso
from app.core.presets import library as preset_library

STATE_FILENAME = "npc_roster.json"
TEMPLATE_PLACEHOLDERS = ("module_name", "character_name", "character_summary", "memory_points", "module_text")
_TEMPLATE_PATH = Path(__file__).parents[1] / "templates" / "npc_assembly.md"
_FENCE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n```\s*$", re.I | re.S)
_LOCK = threading.RLock()


class CharacterNotFoundError(Exception):
    """请求角色不存在或不属于单角色记忆点目标。"""


class NpcZeroReservedError(Exception):
    """0 号装配归 D6R4。"""


class NpcAlreadyAssembledError(Exception):
    """本轮拒绝覆盖已有装配。"""


class AssembledCardParseError(Exception):
    """生成的人物卡 JSON 或必需字段非法。"""


def state_path(profile: str) -> Path:
    return config_core.resolve_profile_path(profile, STATE_FILENAME)


def read_state(profile: str) -> dict[str, Any] | None:
    path = state_path(profile)
    if not path.is_file():
        return None
    state = json.loads(path.read_text(encoding="utf-8"))
    if state.get("version") != 1:
        raise ValueError("NPC 库版本不兼容")
    return state


def write_state(profile: str, state: dict[str, Any]) -> None:
    if state.get("version") != 1:
        raise ValueError("NPC 库版本不兼容")
    atomic_write_text(state_path(profile), json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def validate_assembly(profile: str, character_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    state = candidates.read_state(profile)
    if not state or not state.get("confirmed"):
        raise memory_points.CandidatesNotConfirmedError("请先确认出场人格并选择目标角色")
    character = next((item for item in state["items"] if item["id"] == character_id), None)
    if character is None:
        raise CharacterNotFoundError("候选角色不存在")
    if character_id == candidates.ZERO_ITEM["id"]:
        raise NpcZeroReservedError("0 号装配归 D6R4 实装")
    if character_id not in state.get("selectedIds", []):
        raise memory_points.CandidatesNotConfirmedError("请先确认此角色为目标角色")
    memory_points.selected_characters(profile, state["moduleName"])
    module_id = candidates.validate_module(profile, state["moduleName"])
    if state.get("moduleId") != module_id:
        raise memory_points.CandidatesNotConfirmedError("请先确认此模组的出场人格")
    roster = read_state(profile)
    if roster:
        if roster.get("moduleName") != state["moduleName"] or roster.get("moduleId") != module_id:
            raise memory_points.CandidatesNotConfirmedError("请先确认此模组的出场人格")
        if any(item["characterId"] == character_id for item in roster["items"]):
            raise NpcAlreadyAssembledError("此角色已装配，本轮不支持覆盖")
    return state, character


def points_snapshot(profile: str, state: dict[str, Any], character_id: str) -> list[dict[str, str]]:
    memory = memory_points.read_state(profile)
    if not memory or not memory.get("confirmed"):
        return []
    if memory.get("moduleName") != state["moduleName"] or memory.get("moduleId") != state["moduleId"]:
        raise memory_points.CandidatesNotConfirmedError("请先确认此模组的记忆点")
    if any(item["characterId"] == character_id for item in memory.get("failedCharacters", [])):
        return []
    row = next((item for item in memory["items"] if item["characterId"] == character_id), None)
    return copy.deepcopy(row["points"]) if row else []


def parse_assembled_card(raw: str) -> dict[str, Any]:
    match = _FENCE.fullmatch(raw)
    try:
        card = json.loads(match.group(1) if match else raw.strip())
    except (ValueError, TypeError) as exc:
        raise AssembledCardParseError("人物卡解析失败：不是合法 JSON") from exc
    if not isinstance(card, dict) or any(
        not isinstance(card.get(key), str) or not card[key].strip() for key in ("name", "description")
    ):
        raise AssembledCardParseError("人物卡需要非空 name 与 description")
    return card


def preset_card(preset_character_id: str, name: str) -> dict[str, Any]:
    character = preset_library.load_library().find_character(preset_character_id)
    if character is None:
        raise preset_library.PresetNotFoundError("预设人物不存在或已被删除")
    card = copy.deepcopy(character.card)
    card["name"] = name
    return card


def render_prompt(module_name: str, character_name: str, character_summary: str,
                  points: list[dict[str, str]], module_text: str) -> str:
    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    if set(re.findall(r"\{([a-z_]+)\}", template)) != set(TEMPLATE_PLACEHOLDERS):
        raise ValueError("装配模板占位符不符合契约")
    values = dict(zip(TEMPLATE_PLACEHOLDERS, (
        module_name, character_name, character_summary, json.dumps(points, ensure_ascii=False), module_text,
    )))
    return re.sub(r"\{([a-z_]+)\}", lambda match: values[match.group(1)], template)


def append_item(profile: str, character_id: str, card: dict[str, Any], origin: str,
                preset_character_id: str | None, points: list[dict[str, str]]) -> dict[str, Any]:
    # 两入口提交时再次门控，锁内读改写避免并发丢条目和覆盖。
    with _LOCK:
        state, character = validate_assembly(profile, character_id)
        roster = read_state(profile) or {
            "version": 1, "moduleName": state["moduleName"], "moduleId": state["moduleId"], "items": [],
        }
        item = {
            "npcId": uuid4().hex, "characterId": character_id, "name": character["name"],
            "origin": origin, "presetCharacterId": preset_character_id, "card": copy.deepcopy(card),
            "points": copy.deepcopy(points), "assembledAt": utc_now_iso(), "hasPortrait": False,
        }
        roster["items"].append(item)
        write_state(profile, roster)
        return item


def assemble_preset(profile: str, character_id: str, preset_character_id: str) -> dict[str, Any]:
    with _LOCK:
        state, character = validate_assembly(profile, character_id)
        card = preset_card(preset_character_id, character["name"])
        return append_item(profile, character_id, card, "preset", preset_character_id,
                           points_snapshot(profile, state, character_id))
