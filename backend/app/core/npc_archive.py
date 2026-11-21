"""NPC 归档卡：独立 JSON、滚动生成快照与原子提交；无 HTTP / 外部 API。"""
from __future__ import annotations

import json
import logging
import re
from hashlib import sha256
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.core import npc_roster, npc_chat
from app.core.npc_scope import DEFAULT_NPC_SCOPE, NpcSessionScope
from app.core.fsatomic import atomic_write_text, utc_now_iso
from app.db import npc_sessions

TEMPLATE_PLACEHOLDERS = {"npc_archive.md": ("npc_name", "persona_summary", "old_card", "messages", "module_name")}
TEMPLATE_DIR = Path(__file__).parents[1] / "templates"
ARCHIVE_MAX_TOKENS = 2048  # 内部工具预算，不消费设置页 generation 滑杆。
_LOGGER = logging.getLogger(__name__)


class NpcArchiveParams(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")
    npc_id: str = Field(min_length=1)
    scope: NpcSessionScope = DEFAULT_NPC_SCOPE

    @field_validator("npc_id")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("npcId 不能为空")
        return value


def archive_path(profile: str, npc_id: str, scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> Path:
    return npc_sessions.session_path(profile, npc_id, scope).with_suffix(".archive.json")


def _fingerprint(card: dict) -> str:
    return sha256(json.dumps(card, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def read_card(profile: str, npc_id: str, scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> dict | None:
    """D7R4 消费入口；只读、验证在册、无卡返回 None、不建文件。"""
    with npc_roster._LOCK:
        npc_roster.require_item(profile, npc_id)
        path = archive_path(profile, npc_id, scope)
        if not path.is_file():
            return None
        card = json.loads(path.read_text(encoding="utf-8"))
        if card.get("version") != 1:
            raise ValueError("NPC 归档卡版本不兼容")
        if npc_sessions.is_archive_invalidated(profile, npc_id, _fingerprint(card), scope):
            return None
        return card


def delete_latest_turn(profile: str, npc_id: str, task_id: str,
                       scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> bool:
    with npc_roster._LOCK:
        card = read_card(profile, npc_id, scope)
        archive = (card["watermark"], _fingerprint(card)) if card else None
        invalidated = npc_sessions.delete_latest_turn(profile, npc_id, task_id, archive=archive, scope=scope)
        if invalidated:
            _remove_invalidated_card(profile, npc_id, scope)
        return invalidated


def replace_latest_answer(
    profile: str, npc_id: str, *, retry_of: str, task_id: str, query: str, content: str,
    mode: str, scope: NpcSessionScope,
) -> None:
    with npc_roster._LOCK:
        card = read_card(profile, npc_id, scope)
        archive = (card["watermark"], _fingerprint(card)) if card else None
        if npc_sessions.replace_latest_answer(
            profile, npc_id, retry_of=retry_of, task_id=task_id, query=query, content=content,
            mode=mode, archive=archive, scope=scope,
        ):
            _remove_invalidated_card(profile, npc_id, scope)


def _remove_invalidated_card(profile: str, npc_id: str, scope: NpcSessionScope) -> None:
    try:
        archive_path(profile, npc_id, scope).unlink(missing_ok=True)
    except OSError:
        # 数据库已原子屏蔽此摘要；即使文件被占用，也不能再回读或注入。
        _LOGGER.warning("无法清理已失效的 NPC 归档文件")


def _write(profile: str, npc_id: str, card: dict, scope: NpcSessionScope) -> dict:
    atomic_write_text(archive_path(profile, npc_id, scope), json.dumps(card, ensure_ascii=False, indent=2) + "\n")
    return card


def edit_card(profile: str, npc_id: str, content: str, scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> dict:
    content = content.strip()
    if not content or len(content) > 4000:
        raise ValueError("归档内容须为 1 至 4000 字")
    with npc_roster._LOCK:
        previous = read_card(profile, npc_id, scope)
        now = utc_now_iso()
        card = previous or {"version": 1, "npcId": npc_id, "model": None, "createdAt": now, "watermark": 0}
        return _write(profile, npc_id, card | {"content": content, "updatedAt": now, "editedAt": now}, scope)


def generation_input(profile: str, npc_id: str, scope: NpcSessionScope = DEFAULT_NPC_SCOPE
                     ) -> tuple[dict | None, list[dict], str]:
    with npc_roster._LOCK:
        roster, item = npc_roster.require_item(profile, npc_id)
        old = read_card(profile, npc_id, scope)
        rows = npc_sessions.read_messages_after(profile, npc_id, old["watermark"] if old else 0, scope)
        prompt = render_prompt(npc_name=item["name"], persona_summary=npc_chat.extract_persona(item["card"]),
                               module_name=roster["moduleName"], old_card=old["content"] if old else "", messages=rows)
        return old, rows, prompt


def render_prompt(*, npc_name: str, persona_summary: str, module_name: str, old_card: str,
                  messages: list[dict]) -> str:
    template = (TEMPLATE_DIR / "npc_archive.md").read_text(encoding="utf-8")
    if set(re.findall(r"\{([a-z_]+)\}", template)) != set(TEMPLATE_PLACEHOLDERS["npc_archive.md"]):
        raise ValueError("NPC 归档模板占位符不符合契约")
    values = {"npc_name": npc_name, "persona_summary": persona_summary, "module_name": module_name,
              "old_card": old_card or "（无）", "messages": "\n".join(f"{r['role']}: {r['content']}" for r in messages)}
    return re.sub(r"\{([a-z_]+)\}", lambda m: values[m.group(1)], template)


def clean_content(raw: str) -> str:
    text = raw.strip()
    match = re.fullmatch(r"```[^\n]*\n(.*?)\n```", text, re.S)
    text = (match.group(1) if match else text).strip()
    if not text or len(text) > 4000:
        raise ValueError("归档叙事为空或超过 4000 字")
    return text


def commit_generated(profile: str, npc_id: str, old: dict | None, rows: list[dict],
                     content: str, model: str, scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> dict:
    with npc_roster._LOCK:
        # 防止并发归档或生成期间手改被旧快照覆盖；删除后不重建孤儿文件。
        current = read_card(profile, npc_id, scope)
        if current != old:
            raise ValueError("归档卡已变化，请重新归档")
        current_rows = npc_sessions.read_messages_after(profile, npc_id, old["watermark"] if old else 0, scope)
        if current_rows[:len(rows)] != rows:
            raise ValueError("归档期间的 NPC 会话已变化，请重新归档")
        now = utc_now_iso()
        return _write(profile, npc_id, {"version": 1, "npcId": npc_id, "content": clean_content(content),
            "model": model, "createdAt": old["createdAt"] if old else now, "updatedAt": now,
            "editedAt": None, "watermark": max(row["id"] for row in rows)}, scope)


def pending_archives(profile: str, scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> dict:
    with npc_roster._LOCK:
        roster = npc_roster.read_state(profile)
        items = []
        for item in roster["items"] if roster else []:
            npc_id = item["npcId"]
            card = read_card(profile, npc_id, scope)
            watermark = card["watermark"] if card else 0
            if npc_sessions.max_message_id(profile, npc_id, scope) <= watermark:
                continue
            count = len(npc_sessions.read_messages_after(profile, npc_id, watermark, scope))
            if count:
                items.append({"npcId": npc_id, "pendingCount": count})
        return {"items": items}
