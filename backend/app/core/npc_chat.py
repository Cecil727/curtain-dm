"""NPC 对话：服务端会话注入、0 号双库与普通 NPC 记忆点隔离。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.core.console import knowledge
from app.core import npc_archive, npc_roster
from app.core.npc_scope import DEFAULT_NPC_SCOPE, NpcSessionScope
from app.db import npc_sessions
from app.core.rag import merge_ranked
from app.core.rag.retrieval import reuse_query_vectors

ChatMode = Literal["normal", "prophecy", "soup"]
TEMPLATE_PLACEHOLDERS = {
    f"npc_chat_{mode}.md": ("persona", "context", "history", "question", "module_name")
    for mode in ("normal", "prophecy", "soup")
}
TEMPLATE_PLACEHOLDERS.update({
    f"npc_chat_regular_{mode}.md": ("persona", "memory_points", "context", "history", "question", "module_name")
    for mode in ("normal", "prophecy", "soup")
})
TEMPLATE_DIR = Path(__file__).parents[1] / "templates"
PERSONA_FIELDS = (
    "name", "description", "personality", "scenario", "system_prompt",
    "first_mes", "mes_example", "creator_notes", "post_history_instructions",
)
_PARAMS_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class NpcChatRequest(BaseModel):
    model_config = _PARAMS_CONFIG
    npc_id: str = Field(min_length=1)
    mode: ChatMode
    scope: NpcSessionScope = DEFAULT_NPC_SCOPE
    query: str = Field(min_length=1, max_length=4000)
    retry_of: str | None = Field(
        default=None, min_length=1, max_length=64,
        description="重新生成最新回答时传其 taskId。成功后替换原回答。",
    )

    @field_validator("npc_id", "query")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空")
        return value


class NpcChatParams(NpcChatRequest):
    # 创建时覆盖为激活档案快照，runner 不再读取 active_profile。
    profile: str | None = None


def extract_persona(card: dict[str, Any]) -> str:
    data = card.get("data", card)
    if not isinstance(data, dict):
        raise ValueError("人物卡 data 必须是对象")
    return "\n".join(
        f"{name}: {data[name].strip()}" for name in PERSONA_FIELDS
        if isinstance(data.get(name), str) and data[name].strip()
    )


def load_template(mode: ChatMode, *, regular: bool = False) -> str:
    filename = f"npc_chat_{'regular_' if regular else ''}{mode}.md"
    placeholders = TEMPLATE_PLACEHOLDERS[filename]
    template = (TEMPLATE_DIR / filename).read_text(encoding="utf-8")
    if set(re.findall(r"\{([a-z_]+)\}", template)) != set(placeholders):
        raise ValueError(f"NPC 对话模板占位符不符合契约：{filename}")
    return template


def build_history(profile: str, npc_id: str, *, task_id: str, before_id: int | None = None,
                  scope: NpcSessionScope = DEFAULT_NPC_SCOPE,
                  sizes: dict[str, int] | None = None) -> str:
    """服务端记忆上下文；与归档/删除共锁，当前问题不重复进入 history。"""
    with npc_roster._LOCK:
        card = npc_archive.read_card(profile, npc_id, scope)
        if before_id is not None and card is not None and card["watermark"] >= before_id:
            card = None
        rows = npc_sessions.read_recent_rounds(
            profile, npc_id, after_id=card["watermark"] if card else 0,
            exclude_task_id=task_id, before_id=before_id, scope=scope,
        )
    recent = "\n".join(f"{row['role']}: {row['content']}" for row in rows)
    if sizes is not None:
        sizes.update(archive=len(card["content"]) if card else 0, recent=len(recent))
    if card is None:
        return recent
    return "【前情归档】\n" + card["content"] + ("\n\n【近期对话】\n" + recent if recent else "")


def render_prompt(mode: ChatMode, *, persona: str, context: str,
                  history: str, question: str, module_name: str,
                  points: list[dict[str, str]] | None = None) -> str:
    values = {
        "persona": persona, "context": context or knowledge.EMPTY_CONTEXT_PLACEHOLDER,
        "history": history,
        "question": question, "module_name": module_name,
        "memory_points": "\n".join(point["text"] for point in points) if points else "（没有已授予的记忆点）",
    }
    return re.sub(r"\{([a-z_]+)\}", lambda match: values[match.group(1)], load_template(mode, regular=points is not None))


def retrieve(query: str, *, profile: str, top_k: int = 8) -> tuple[str, list[dict[str, object]]]:
    # 两库独立访问；同 chunk id 在两库中也保持各自身份。RRF k=60 复用唯一实现。
    with reuse_query_vectors():
        groups = [knowledge._search_global(query, top_k=top_k),
                  knowledge._search_module(query, profile=profile, top_k=top_k)]
    merged = merge_ranked(groups, top_k=top_k)
    scopes = (knowledge.SCOPE_GLOBAL, knowledge.SCOPE_MODULE)
    result = knowledge.ConsoleKnowledge(
        hits=tuple(knowledge._to_knowledge_hit(row.hit, scope=scopes[row.group_index], score=row.score)
                   for row in merged),
        global_hits=tuple(row.hit for row in merged if row.group_index == 0),
        module_hits=tuple(row.hit for row in merged if row.group_index == 1),
    )
    return knowledge.build_console_context(result, profile=profile), result.references()


def retrieve_regular(query: str, *, top_k: int = 8) -> tuple[str, list[dict[str, object]]]:
    """仅公开规则；不接受 profile，不能访问模组库或其他 NPC。"""
    hits = knowledge._search_global(query, top_k=top_k)
    result = knowledge.ConsoleKnowledge(
        hits=tuple(knowledge._to_knowledge_hit(hit, scope=knowledge.SCOPE_GLOBAL, score=hit.score)
                   for hit in hits),
        global_hits=tuple(hits), module_hits=(),
    )
    return knowledge.build_console_context(result, profile=None), result.references()
