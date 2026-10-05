"""备团第二轮：逐角色记忆点解析与档案级状态。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core import candidates
from app.core import config as config_core
from app.core.fsatomic import atomic_write_text, utc_now_iso

STATE_FILENAME = "npc_memory_points.json"
TEMPLATE_PLACEHOLDERS = ("module_name", "character_name", "character_summary", "module_text")
_TEMPLATE_PATH = Path(__file__).parents[1] / "templates" / "npc_memory_points.md"
_FENCE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n```\s*$", re.I | re.S)


class CandidatesNotConfirmedError(Exception):
    """目标候选尚未确认、为空或与请求模组不符。"""


class MemoryPointsInvalidError(Exception):
    """记忆点状态更新非法。"""


class MemoryPointParseError(Exception):
    """LLM 返回的记忆点 JSON 非法。"""


def selected_characters(profile: str, module_name: str) -> list[dict[str, Any]]:
    state = candidates.read_state(profile)
    if not state or not state.get("confirmed") or not state.get("selectedIds"):
        raise CandidatesNotConfirmedError("请先确认出场人格并选择目标角色")
    if state.get("moduleName") != module_name:
        raise CandidatesNotConfirmedError("请先确认此模组的出场人格")
    by_id = {item["id"]: item for item in state["items"]}
    return [by_id[character_id] for character_id in state["selectedIds"]
            if character_id != candidates.ZERO_ITEM["id"] and character_id in by_id]


def state_path(profile: str) -> Path:
    return config_core.resolve_profile_path(profile, STATE_FILENAME)


def read_state(profile: str) -> dict[str, Any] | None:
    path = state_path(profile)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def write_state(profile: str, state: dict[str, Any]) -> None:
    atomic_write_text(state_path(profile), json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def render_prompt(module_name: str, character_name: str, character_summary: str, module_text: str) -> str:
    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    if set(re.findall(r"\{([a-z_]+)\}", template)) != set(TEMPLATE_PLACEHOLDERS):
        raise ValueError("记忆点模板占位符不符合契约")
    values = dict(zip(TEMPLATE_PLACEHOLDERS, (module_name, character_name, character_summary, module_text)))
    # 单遍替换，不把正文中恰好出现的占位符当成模板继续展开。
    return re.sub(r"\{([a-z_]+)\}", lambda match: values[match.group(1)], template)


def parse_memory_points(raw: str, source: str | None = None) -> tuple[list[dict[str, str]], int]:
    if not raw.strip():
        raise MemoryPointParseError("记忆点解析失败：LLM 返回空内容")
    match = _FENCE.fullmatch(raw)
    text = match.group(1) if match else raw.strip()
    try:
        value = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise MemoryPointParseError("记忆点解析失败：不是合法 JSON") from exc
    if not isinstance(value, list):
        raise MemoryPointParseError("记忆点解析失败：根节点必须是数组")
    points: list[dict[str, str]] = []
    discarded = 0
    for row in value:
        if (not isinstance(row, dict)
            or not isinstance(row.get("text"), str) or not row["text"].strip()
            or not isinstance(row.get("sourceQuote"), str) or not row["sourceQuote"].strip()
            or (source is not None and row["sourceQuote"] not in source)):
            discarded += 1
            continue
        points.append({"id": uuid4().hex, "text": row["text"].strip(), "sourceQuote": row["sourceQuote"]})
    return points, discarded


def new_state(module_name: str, module_id: str, model: str, truncated: bool,
              items: list[dict[str, Any]], failed_characters: list[dict[str, str]]) -> dict[str, Any]:
    return {
        "version": 1, "moduleName": module_name, "moduleId": module_id, "model": model,
        "truncated": truncated, "generatedAt": utc_now_iso(), "confirmed": False,
        "confirmedAt": None, "items": items, "failedCharacters": failed_characters,
    }


def update_state(profile: str, removed_point_ids: list[str], confirmed: bool) -> dict[str, Any]:
    state = read_state(profile)
    if state is None:
        raise MemoryPointsInvalidError("尚未生成记忆点")
    existing = {point["id"] for item in state["items"] for point in item["points"]}
    removed = set(removed_point_ids)
    if len(removed) != len(removed_point_ids) or not removed <= existing:
        raise MemoryPointsInvalidError("removedPointIds 含重复或不存在的记忆点 id")
    for item in state["items"]:
        item["points"] = [point for point in item["points"] if point["id"] not in removed]
    unchanged = confirmed and state.get("confirmed") and not removed
    state["confirmedAt"] = (state.get("confirmedAt") if unchanged else utc_now_iso()) if confirmed else None
    state["confirmed"] = confirmed
    write_state(profile, state)
    return state
