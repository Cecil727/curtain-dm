"""第三轮 NPC 装配：档案 roster、门控、卡片解析与知识快照。"""
from __future__ import annotations

import copy
import json
import logging
import re
import threading
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from app.core.npc_scope import DEFAULT_NPC_SCOPE, NPC_SESSION_SCOPES, NpcSessionScope
from app.db import npc_sessions

from app.core import candidates, memory_points, prepare_source
from app.core import config as config_core
from app.core.fsatomic import atomic_write_bytes, atomic_write_text, utc_now_iso
from app.core.presets import library as preset_library

STATE_FILENAME = "npc_roster.json"
ZERO_PERSONA_SUMMARY = (
    "超越模组世界观的全知人格，通常以神明或高维意志的形态存在，拥有全部记忆与全部视角。"
    "请依据模组全文自行命名并塑造其具体人格、表达风格和形态；其知识不受任何普通角色的视角限制。"
)
TEMPLATE_PLACEHOLDERS = ("module_name", "character_name", "character_summary", "memory_points", "module_text")
_TEMPLATE_PATH = Path(__file__).parents[1] / "templates" / "npc_assembly.md"
_FENCE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n```\s*$", re.I | re.S)
_LOCK = threading.RLock()
_LOG = logging.getLogger(__name__)
PORTRAITS_DIRNAME = "npc_portraits"


class CharacterNotFoundError(Exception):
    """请求角色不存在或不属于单角色记忆点目标。"""


class NpcNotFoundError(Exception):
    """NPC 不在册或立绘不存在。"""


class NpcAlreadyAssembledError(Exception):
    """本轮拒绝覆盖已有装配。"""


class PointNotFoundError(Exception):
    """记忆点不存在。"""


class NpcPointsReadOnlyError(Exception):
    """全知人格不使用记忆点。"""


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
    if not state or (character_id != candidates.ZERO_ITEM["id"] and not state.get("confirmed")):
        raise memory_points.CandidatesNotConfirmedError("请先确认出场人格并选择目标角色")
    character = next((item for item in state["items"] if item["id"] == character_id), None)
    if character is None:
        raise CharacterNotFoundError("候选角色不存在")
    if character_id != candidates.ZERO_ITEM["id"]:
        if character_id not in state.get("selectedIds", []):
            raise memory_points.CandidatesNotConfirmedError("请先确认此角色为目标角色")
        memory_points.selected_characters(profile, state["moduleName"])
    module_id = candidates.validate_module(profile, state["moduleName"])
    if state.get("moduleId") != module_id:
        raise memory_points.CandidatesNotConfirmedError("请先确认此模组的出场人格")
    prepare_source.require_current(profile, module_id, state.get("moduleRevision"))
    roster = read_state(profile)
    if roster:
        if roster.get("moduleName") != state["moduleName"] or roster.get("moduleId") != module_id:
            raise memory_points.CandidatesNotConfirmedError("请先确认此模组的出场人格")
        if any(item["characterId"] == character_id for item in roster["items"]):
            raise NpcAlreadyAssembledError("此角色已装配，本轮不支持覆盖")
    return state, character


def points_snapshot(profile: str, state: dict[str, Any], character_id: str) -> list[dict[str, Any]]:
    if character_id == candidates.ZERO_ITEM["id"]:
        return []
    memory = memory_points.read_state(profile)
    if not memory or not memory.get("confirmed"):
        return []
    if memory.get("moduleName") != state["moduleName"] or memory.get("moduleId") != state["moduleId"]:
        raise memory_points.CandidatesNotConfirmedError("请先确认此模组的记忆点")
    if memory.get("moduleRevision") is not None:
        if memory.get("candidateGeneration") != state.get("generatedAt"):
            return []  # 候选已重提，原角色 id 与知识授权已经失效。
        prepare_source.require_current(profile, state["moduleId"], memory["moduleRevision"])
    elif state.get("moduleRevision") is not None:
        return []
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
    return card


def render_prompt(module_name: str, character_name: str, character_summary: str,
                  points: list[dict[str, Any]], module_text: str) -> str:
    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    if set(re.findall(r"\{([a-z_]+)\}", template)) != set(TEMPLATE_PLACEHOLDERS):
        raise ValueError("装配模板占位符不符合契约")
    values = dict(zip(TEMPLATE_PLACEHOLDERS, (
        module_name, character_name, character_summary, json.dumps(points, ensure_ascii=False), module_text,
    )))
    return re.sub(r"\{([a-z_]+)\}", lambda match: values[match.group(1)], template)


def append_item(profile: str, character_id: str, card: dict[str, Any], origin: str,
                preset_character_id: str | None, points: list[dict[str, Any]], *,
                candidate_state: dict[str, Any] | None = None,
                module_revision: str | None = None) -> dict[str, Any]:
    # 两入口提交时再次门控，锁内读改写避免并发丢条目和覆盖。
    with _LOCK:
        state, character = validate_assembly(profile, character_id)
        if candidate_state is not None and (state != candidate_state or points_snapshot(profile, state, character_id) != points):
            raise prepare_source.ModuleRevisionChanged("出场人格或记忆点确认结果已变化，请重新装配人物卡。")
        prepare_source.require_current(profile, state["moduleId"], module_revision)
        roster = read_state(profile) or {
            "version": 1, "moduleName": state["moduleName"], "moduleId": state["moduleId"], "items": [],
        }
        item = {
            "npcId": uuid4().hex, "characterId": character_id, "name": character["name"],
            "origin": origin, "presetCharacterId": preset_character_id, "card": copy.deepcopy(card),
            "points": [] if character_id == candidates.ZERO_ITEM["id"] else copy.deepcopy(points), "assembledAt": utc_now_iso(), "hasPortrait": False,
        }
        revision = module_revision or state.get("moduleRevision")
        if revision is not None:
            item["moduleRevision"] = revision
        roster["items"].append(item)
        write_state(profile, roster)
        return item


def assemble_preset(profile: str, character_id: str, preset_character_id: str) -> dict[str, Any]:
    with _LOCK:
        state, character = validate_assembly(profile, character_id)
        card = preset_card(preset_character_id, character["name"])
        return append_item(profile, character_id, card, "preset", preset_character_id,
                           points_snapshot(profile, state, character_id))


def require_item(profile: str, npc_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """先验证在册 uuid4 hex，再允许其参与档案内路径构造。调用方持锁。"""
    if not re.fullmatch(r"[0-9a-f]{32}", npc_id) or UUID(hex=npc_id).version != 4:
        raise NpcNotFoundError("NPC 不存在或已被删除")
    roster = read_state(profile)
    item = next((row for row in roster["items"] if row["npcId"] == npc_id), None) if roster else None
    if item is None:
        raise NpcNotFoundError("NPC 不存在或已被删除")
    return roster, item


def add_point(profile: str, npc_id: str, text: str) -> list[dict[str, str]]:
    with _LOCK:
        roster, item = require_item(profile, npc_id)
        if item["characterId"] == candidates.ZERO_ITEM["id"]:
            raise NpcPointsReadOnlyError("全知人格不支持编辑记忆点")
        item["points"].append({"id": uuid4().hex, "text": text, "sourceQuote": "（主持人现场添加）"})
        write_state(profile, roster)
        return copy.deepcopy(item["points"])


def delete_point(profile: str, npc_id: str, point_id: str) -> list[dict[str, str]]:
    with _LOCK:
        roster, item = require_item(profile, npc_id)
        if item["characterId"] == candidates.ZERO_ITEM["id"]:
            raise NpcPointsReadOnlyError("全知人格不支持编辑记忆点")
        point = next((row for row in item["points"] if row["id"] == point_id), None)
        if point is None:
            raise PointNotFoundError("记忆点不存在或已被删除")
        item["points"].remove(point)
        write_state(profile, roster)
        return copy.deepcopy(item["points"])


def portrait_path(profile: str, npc_id: str, ext: str) -> Path:
    with _LOCK:
        require_item(profile, npc_id)
        if ext not in (*preset_library.PORTRAIT_EXTS, "jpeg"):
            raise NpcNotFoundError("立绘路径非法")
        return config_core.resolve_profile_path(profile, PORTRAITS_DIRNAME, f"{npc_id}.{ext}")


def _portrait_files(profile: str, npc_id: str) -> list[Path]:
    paths = [portrait_path(profile, npc_id, ext) for ext in (*preset_library.PORTRAIT_EXTS, "jpeg")]
    return [path for path in paths if path.is_file()]


def update_has_portrait(profile: str, npc_id: str, value: bool) -> dict[str, Any]:
    with _LOCK:
        roster, item = require_item(profile, npc_id)
        item["hasPortrait"] = value
        write_state(profile, roster)
        return copy.deepcopy(item)


def set_portrait(profile: str, npc_id: str, image_base64: str, mime_type: str) -> dict[str, Any]:
    with _LOCK:
        require_item(profile, npc_id)
        # 复用预设库的 mime/base64/5MB 校验；既有函数不校验 magic，本面补双检。
        payload = preset_library.decode_portrait(image_base64, mime_type)
        valid = (
            (mime_type == "image/png" and payload.startswith(bytes.fromhex("89504e47")))
            or (mime_type == "image/jpeg" and payload.startswith(bytes.fromhex("ffd8ff")))
            or (mime_type == "image/webp" and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP")
        )
        if not valid:
            raise preset_library.PresetInvalidError("立绘文件头与 mimeType 不符")
        ext = preset_library.MIME_TO_EXT[mime_type]
        path = portrait_path(profile, npc_id, ext)
        old = {file: file.read_bytes() for file in _portrait_files(profile, npc_id)}
        atomic_write_bytes(path, payload)
        try:
            for file in old:
                if file != path:
                    file.unlink(missing_ok=True)
            return update_has_portrait(profile, npc_id, True)
        except BaseException:
            if path not in old:
                path.unlink(missing_ok=True)
            for file, data in old.items():
                atomic_write_bytes(file, data)
            raise


def _preset_portrait_id(item: dict[str, Any]) -> str | None:
    return item.get("presetCharacterId") if item["origin"] == "preset" else None


def _load_portrait_library() -> preset_library.PresetLibrary | None:
    try:
        return preset_library.load_library()
    except (preset_library.PresetLibraryCorruptError, OSError):
        # 预设库不可读时，已有模组 NPC 仍可使用，仅失去预设立绘回退。
        _LOG.warning("无法读取用于模组 NPC 立绘的预设库", exc_info=True)
        return None


def _preset_portrait_path(library: preset_library.PresetLibrary | None,
                          preset_id: str, style: config_core.NpcPortraitStyle | None = None) -> tuple[Path, str] | None:
    character = library.find_character(preset_id) if library else None
    return preset_library.resolve_portrait_path(character, style) if character is not None else None


def project_portraits(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """API 的 hasPortrait 包含预设立绘；磁盘字段仍只表示档案内上传。"""
    fallback_ids = {preset_id for item in items if not item["hasPortrait"]
                    if (preset_id := _preset_portrait_id(item)) is not None}
    if not fallback_ids:
        return items
    library = _load_portrait_library()
    available = {preset_id for preset_id in fallback_ids if _preset_portrait_path(library, preset_id)}
    return [{**item, "hasPortrait": True} if _preset_portrait_id(item) in available else item for item in items]


def read_display_state(profile: str) -> dict[str, Any] | None:
    state = read_state(profile)
    if state is None:
        return None
    return {**state, "items": project_portraits(state["items"])}


def read_portrait_path(profile: str, npc_id: str,
                       style: config_core.NpcPortraitStyle | None = None) -> tuple[Path, str]:
    with _LOCK:
        _, item = require_item(profile, npc_id)
        if item["hasPortrait"]:
            for path in _portrait_files(profile, npc_id):
                ext = path.suffix[1:]
                mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
                return path, mime
        preset_id = _preset_portrait_id(item)
        if preset_id is not None:
            inherited = _preset_portrait_path(_load_portrait_library(), preset_id, style)
            if inherited is not None:
                return inherited
        raise NpcNotFoundError("NPC 立绘不存在或文件缺失")


def delete_item(profile: str, npc_id: str) -> None:
    with _LOCK:
        roster, item = require_item(profile, npc_id)
        files = {path: path.read_bytes() for path in _portrait_files(profile, npc_id)}
        # 连接均为短连接；连带清理两侧的 WAL 和归档，失败按既有快照方式回滚。
        for scope in NPC_SESSION_SCOPES:
            db_path = npc_sessions.session_path(profile, npc_id, scope)
            for path in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm"),
                         db_path.with_suffix(".archive.json")):
                if path.is_file():
                    files[path] = path.read_bytes()
        try:
            for path in files:
                path.unlink()
            roster["items"].remove(item)
            write_state(profile, roster)
        except BaseException:
            for path, data in files.items():
                atomic_write_bytes(path, data)
            raise


def read_session(profile: str, npc_id: str, scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> dict:
    with _LOCK:
        require_item(profile, npc_id)
        return npc_sessions.read_session(profile, npc_id, scope)


def append_session_message(profile: str, npc_id: str, **message: Any) -> None:
    # 与删除共用锁；删除先完成时在册校验失败，不会重建孤儿库。
    with _LOCK:
        require_item(profile, npc_id)
        npc_sessions.append_message(profile, npc_id, **message)
