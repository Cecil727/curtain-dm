"""0 号内存对话：模板、人格投影与全局/模组独立检索合并。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

from app.core import candidates, npc_roster
from app.core.console import knowledge
from app.core.rag import merge_ranked

ChatMode = Literal["normal", "prophecy", "soup"]
TEMPLATE_PLACEHOLDERS = {
    f"npc_chat_{mode}.md": ("persona", "context", "history", "question", "module_name")
    for mode in ("normal", "prophecy", "soup")
}
TEMPLATE_DIR = Path(__file__).parents[1] / "templates"
PERSONA_FIELDS = (
    "name", "description", "personality", "scenario", "system_prompt",
    "first_mes", "mes_example", "creator_notes", "post_history_instructions",
)
_PARAMS_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class NpcChatNotImplementedError(Exception):
    """普通 NPC 的物理隔离对话归 D7。"""


class HistoryMessage(BaseModel):
    model_config = _PARAMS_CONFIG
    role: Literal["user", "assistant"]
    content: str


class NpcChatRequest(BaseModel):
    model_config = _PARAMS_CONFIG
    npc_id: str = Field(min_length=1)
    mode: ChatMode
    query: str = Field(min_length=1, max_length=4000)
    history: list[HistoryMessage] = Field(default_factory=list, max_length=20)

    @field_validator("npc_id", "query")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空")
        return value

    @model_validator(mode="after")
    def bounded_history(self) -> NpcChatRequest:
        if sum(len(row.content) for row in self.history) > 8000:
            raise ValueError("history 内容合计不能超过 8000 字")
        return self


class NpcChatParams(NpcChatRequest):
    # 创建时覆盖为激活档案快照，runner 不再读取 active_profile。
    profile: str | None = None


def require_zero(profile: str, npc_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    roster, item = npc_roster.require_item(profile, npc_id)
    if item["characterId"] != candidates.ZERO_ITEM["id"]:
        raise NpcChatNotImplementedError("普通 NPC 对话将在开团后实装（D7）")
    return roster, item


def extract_persona(card: dict[str, Any]) -> str:
    data = card.get("data", card)
    if not isinstance(data, dict):
        raise ValueError("人物卡 data 必须是对象")
    return "\n".join(
        f"{name}: {data[name].strip()}" for name in PERSONA_FIELDS
        if isinstance(data.get(name), str) and data[name].strip()
    )


def load_template(mode: ChatMode) -> str:
    filename = f"npc_chat_{mode}.md"
    placeholders = TEMPLATE_PLACEHOLDERS[filename]
    template = (TEMPLATE_DIR / filename).read_text(encoding="utf-8")
    if set(re.findall(r"\{([a-z_]+)\}", template)) != set(placeholders):
        raise ValueError(f"NPC 对话模板占位符不符合契约：{filename}")
    return template


def render_prompt(mode: ChatMode, *, persona: str, context: str,
                  history: list[HistoryMessage], question: str, module_name: str) -> str:
    values = {
        "persona": persona, "context": context or knowledge.EMPTY_CONTEXT_PLACEHOLDER,
        "history": "\n".join(f"{row.role}: {row.content}" for row in history),
        "question": question, "module_name": module_name,
    }
    return re.sub(r"\{([a-z_]+)\}", lambda match: values[match.group(1)], load_template(mode))


def retrieve(query: str, *, profile: str, top_k: int = 8) -> tuple[str, list[dict[str, object]]]:
    # 两库独立访问；同 chunk id 在两库中也保持各自身份。RRF k=60 复用唯一实现。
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
