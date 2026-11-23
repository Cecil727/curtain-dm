"""备团第一轮：模组全文候选提取与档案级状态。"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core import config as config_core
from app.core import ingest as ingest_core
from app.core import prepare_source
from app.core.fsatomic import atomic_write_text, utc_now_iso

STATE_FILENAME = "npc_candidates.json"
ZERO_ITEM = {
    "id": "npc-zero",
    "name": "0 号 · 全知人格",
    "summary": "全库全量上帝视角；无需记忆点，可直接装配。",
    "pinned": True,
}
TEMPLATE_PLACEHOLDERS = ("module_name", "module_text")
_TEMPLATE_PATH = Path(__file__).parents[1] / "templates" / "npc_candidates.md"
_FENCE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n```\s*$", re.I | re.S)


class ModuleNotFoundError(Exception):
    """归档区没有指定模组。"""


class CandidatesInvalidError(Exception):
    """候选状态更新非法。"""


class CandidateParseError(Exception):
    """LLM 返回的候选 JSON 非法。"""


def validate_module(profile: str, module_name: str) -> str:
    """检查归档目录，返回 ingest 公共规则生成的 module id。"""
    root = config_core.resolve_profile_path(profile, ingest_core.MODULES_DIRNAME)
    if not root.is_dir() or not any(
        child.is_dir() and child.name == module_name for child in root.iterdir()
    ):
        raise ModuleNotFoundError("归档区没有此模组，请先上传并完成投喂")
    return ingest_core.module_id_for(profile, module_name)


def state_path(profile: str) -> Path:
    return config_core.resolve_profile_path(profile, STATE_FILENAME)


def read_state(profile: str) -> dict[str, Any] | None:
    path = state_path(profile)
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def write_state(profile: str, state: dict[str, Any]) -> None:
    atomic_write_text(state_path(profile), json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def render_prompt(module_name: str, module_text: str) -> str:
    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    if tuple(sorted(set(re.findall(r"\{([a-z_]+)\}", template)))) != tuple(sorted(TEMPLATE_PLACEHOLDERS)):
        raise ValueError("候选提取模板占位符不符合契约")
    values = {"module_name": module_name, "module_text": module_text}
    return re.sub(r"\{([a-z_]+)\}", lambda match: values[match.group(1)], template)


def parse_candidates(raw: str, passages: Sequence[prepare_source.Passage] | None = None) -> list[dict[str, Any]]:
    match = _FENCE.fullmatch(raw)
    text = match.group(1) if match else raw.strip()
    try:
        value = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise CandidateParseError("候选清单解析失败：不是合法 JSON") from exc
    if not isinstance(value, list):
        raise CandidateParseError("候选清单解析失败：根节点必须是数组")
    output: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in value:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"].strip() or not isinstance(row.get("summary"), str):
            raise CandidateParseError("候选清单解析失败：条目需要非空 name 和字符串 summary")
        name = row["name"].strip()
        if re.match(r"^[（(]?0\s*号", name) or (passages is None and name.casefold() in seen):
            continue
        seen.add(name.casefold())
        result = {"name": name, "summary": row["summary"].strip()[:120]}
        if passages is not None:
            quote = row.get("sourceQuote")
            source_id = row.get("sourceId")
            if quote is not None or source_id is not None:
                if not isinstance(quote, str) or (source_id is not None and not isinstance(source_id, str)):
                    continue
                match = prepare_source.find_quote(passages, quote, source_id)
                if match is None or not prepare_source.mentions(quote, name):
                    continue
                evidence, result["sourceQuote"] = match
            else:
                evidence = next((passage for passage in passages if prepare_source.mentions(passage.text, name)), None)
                if evidence is None:
                    continue
            result["source"] = evidence.position()
            identity = row.get("identity")
            if isinstance(identity, str) and 1 < len(identity.strip()) <= 80 and prepare_source.mentions(evidence.text, identity):
                result["identity"] = identity.strip()
            aliases = row.get("aliases")
            if isinstance(aliases, list):
                valid = [alias.strip() for alias in aliases if isinstance(alias, str) and 1 < len(alias.strip()) <= 80
                         and _explicit_alias(passages, name, alias.strip())]
                if valid:
                    result["aliases"] = list(dict.fromkeys(valid))[:10]
        output.append(result)
    return output


def _explicit_alias(passages: Sequence[prepare_source.Passage], name: str, alias: str) -> bool:
    left, right = map(prepare_source.normalized_name, (name, alias))
    if left == right:
        return False
    relation = r"(?:\s*\(\s*{alias}\s*\)|\s*(?:又名|别名[为:]?|也叫|即为|也称|also known as|aka)\s*{alias}(?![a-z0-9]))"
    left_pattern, right_pattern = (prepare_source.name_pattern([label]).pattern for label in (left, right))
    forward = left_pattern + relation.format(alias=right_pattern)
    backward = right_pattern + relation.format(alias=left_pattern)
    pattern = re.compile(f"{forward}|{backward}")
    return any(pattern.search(prepare_source.normalized_name(passage.text)) for passage in passages)


def merge_candidates(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """合并跨批次同名或有原文别名关系的候选，保留清单首次出现顺序。"""
    merged: list[dict[str, Any]] = []
    for row in rows:
        labels = [row["name"], *row.get("aliases", [])]
        keys = {prepare_source.normalized_name(label) for label in labels}
        identity = prepare_source.normalized_name(row.get("identity", ""))
        matches = [item for item in merged if keys.intersection(
            prepare_source.normalized_name(label) for label in [item["name"], *item.get("aliases", [])]
        ) and (not identity or not item.get("identity") or prepare_source.normalized_name(item["identity"]) == identity)]
        if not matches:
            merged.append(dict(row))
            continue
        if len({prepare_source.normalized_name(item["identity"]) for item in matches if item.get("identity")}) > 1:
            continue  # 无法定位的同名提及不能把已区分的人物合并。
        first = matches[0]
        labels = list(dict.fromkeys(label for item in [*matches, row]
                                    for label in [item["name"], *item.get("aliases", [])]))
        name = next((label for label in labels if re.search(r"[\u3400-\u9fff]", label)), first["name"])
        aliases = [label for label in labels if prepare_source.normalized_name(label) != prepare_source.normalized_name(name)]
        summaries = list(dict.fromkeys(item["summary"] for item in [*matches, row] if item["summary"]))
        first.update(name=name, summary="；".join(summaries)[:120])
        if row.get("identity") and not first.get("identity"):
            first["identity"] = row["identity"]
            first["source"] = row["source"]
            first.pop("sourceQuote", None)
            if row.get("sourceQuote"):
                first["sourceQuote"] = row["sourceQuote"]
        if aliases:
            first["aliases"] = aliases[:10]
        for duplicate in matches[1:]:
            merged.remove(duplicate)
    return merged


def new_state(module_name: str, module_id: str, model: str, truncated: bool, candidates: list[dict[str, Any]],
              *, memory_points_enabled: bool = True, module_revision: str | None = None) -> dict[str, Any]:
    state = {
        "version": 1,
        # 旧批次缺失此字段时沿用手动确认；新任务在创建时锁定全局设置。
        "memoryPointsEnabled": memory_points_enabled,
        "moduleName": module_name,
        "moduleId": module_id,
        "generatedAt": utc_now_iso(),
        "model": model,
        "truncated": truncated,
        "items": [dict(ZERO_ITEM), *[{"id": uuid4().hex, **item, "pinned": False} for item in candidates]],
        "selectedIds": [],
        "confirmed": False,
        "confirmedAt": None,
    }
    if module_revision is not None:
        state["moduleRevision"] = module_revision
    return state


def update_state(profile: str, removed_ids: list[str], selected_ids: list[str], confirmed: bool) -> dict[str, Any]:
    state = read_state(profile)
    if state is None:
        raise CandidatesInvalidError("尚未提取候选人格")
    prepare_source.require_current(profile, state["moduleId"], state.get("moduleRevision"))
    if ZERO_ITEM["id"] in removed_ids:
        raise CandidatesInvalidError("0 号全知人格不可删除")
    if len(set(removed_ids)) != len(removed_ids) or len(set(selected_ids)) != len(selected_ids):
        raise CandidatesInvalidError("候选 id 不可重复")
    existing = {item["id"] for item in state["items"] if item["id"] != ZERO_ITEM["id"]}
    if not set(removed_ids) <= existing:
        raise CandidatesInvalidError("removedIds 含不存在的候选 id")
    remaining = existing - set(removed_ids)
    if not set(selected_ids) <= remaining:
        raise CandidatesInvalidError("selectedIds 含已删除或不存在的候选 id")
    unchanged_confirmation = (
        confirmed and state.get("confirmed") and not removed_ids
        and state.get("selectedIds") == selected_ids
    )
    confirmed_at = state.get("confirmedAt") if unchanged_confirmation else utc_now_iso()
    state["items"] = [item for item in state["items"] if item["id"] not in removed_ids]
    state["selectedIds"] = selected_ids
    state["confirmed"] = confirmed
    state["confirmedAt"] = confirmed_at if confirmed else None
    write_state(profile, state)
    return state


def clear_unassembled(profile: str) -> dict[str, Any]:
    """既有 candidates PUT 的清空分支；两个状态过滤，confirmed/roster 保持原样。"""
    from app.core import memory_points, npc_roster
    with npc_roster._LOCK:
        state = read_state(profile)
        if state is None:
            raise CandidatesInvalidError("尚未提取候选人格")
        roster = npc_roster.read_state(profile)
        aligned = roster and all(roster[key] == state[key] for key in ("moduleName", "moduleId"))
        keep = {row["characterId"] for row in roster["items"]} if aligned else set()
        state["items"] = [row for row in state["items"] if row["id"] in keep]
        state["selectedIds"] = [value for value in state["selectedIds"] if value in keep]
        memory = memory_points.read_state(profile)
        if memory is not None:
            memory_keep = keep if all(memory[key] == state[key] for key in ("moduleName", "moduleId")) else set()
            memory["items"] = [row for row in memory["items"] if row["characterId"] in memory_keep]
            memory["failedCharacters"] = [row for row in memory["failedCharacters"] if row["characterId"] in memory_keep]
        old = read_state(profile)
        write_state(profile, state)
        try:
            if memory is not None:
                memory_points.write_state(profile, memory)
        except BaseException:
            write_state(profile, old)
            raise
        return state
