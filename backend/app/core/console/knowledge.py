"""检索编排：单 scope 检索（端点面）+ 总控台跨库检索（console_chat 面）。

契约出处：架构文档 §4.3（RAG 检索管线 / RRF k=60 单点）+ §4.6（档案路由）+ PRD
F-01-2（自由对话）+ F-02-1（叙事化检索）+ 监督方 D4R1 拍板 #3/#5。

红线：

- **单次调用单 scope 单库**；跨库只在**应用层**做 rank-based RRF 合并
  （:func:`app.core.rag.merge_ranked`），⛔ 不 ATTACH / ⛔ 不跨库 JOIN（F-03-7 不串台）；
- ⛔ 本模块不 import fastapi、不含 HTTP 状态码；错误类型由 api 层映射；
- 合法空态**只有两处**（⛔ 不静默回退）：``scope=module`` 且模组库文件不存在 → 空命中；
  检索零命中 → 空命中。资产缺失 / 打不开一律显式报 :class:`CorpusUnavailableError`。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from app.core.rag import (
    CONTEXT_HEADER,
    SearchHit,
    build_context,
    merge_ranked,
    search,
)
from app.db import DB_KIND_GLOBAL_CORPUS, DB_KIND_MODULE_KB, resolve_db_target

#: 检索范围标识（HTTP 契约 ``scope`` 的取值集合）
SCOPE_GLOBAL: Final[str] = "global"
SCOPE_MODULE: Final[str] = "module"
SCOPE_NPC: Final[str] = "npc"

#: 全部合法 scope（防漂移测试的对照表）
SCOPES: Final[tuple[str, str, str]] = (SCOPE_GLOBAL, SCOPE_MODULE, SCOPE_NPC)

#: 本轮结构化占位的 scope（NPC 记忆点库 Day 6 才有，拍板 #3）
SCOPES_IMPLEMENTED: Final[tuple[str, str]] = (SCOPE_GLOBAL, SCOPE_MODULE)

#: topK 默认值与区间（拍板 #3：默认 8，合法 1..20）
DEFAULT_TOP_K: Final[int] = 8
MIN_TOP_K: Final[int] = 1
MAX_TOP_K: Final[int] = 20

#: query 字数上限（PRD 待确认 #3 默认口径，拍板 #3：「≤4000 字」）
MAX_QUERY_CHARS: Final[int] = 4000

#: 叙事化重写 text 字数上限（拍板 #6）
MAX_REWRITE_CHARS: Final[int] = 8000

#: 命中通道取值（``fts`` / ``vec`` 双通道命中 → ``hybrid``）
CHANNEL_HYBRID: Final[str] = "hybrid"

#: 无检索结果时喂给 prompt 的显式占位（⛔ 不是静默空串）
EMPTY_CONTEXT_PLACEHOLDER: Final[str] = "（本次检索没有任何命中）"


class CorpusUnavailableError(Exception):
    """全局语料资产缺失 / 打不开（api 层映射 500 ``CORPUS_NOT_FOUND``）。"""


class ScopeNotImplementedError(Exception):
    """``scope=npc`` 结构化占位（api 层映射 501 ``NOT_IMPLEMENTED``）。"""


@dataclass(frozen=True, slots=True)
class KnowledgeHit:
    """一条对外检索命中（HTTP 契约 ``hits[]`` 的数据源，camelCase 由 api 层投影）。"""

    doc_id: str
    title_path: str | None
    score: float
    channel: str
    scope: str
    chunk_id: int

    def to_payload(self) -> dict[str, object]:
        """投影成 camelCase 载荷（``/api/retrieval/search`` 的 ``hits[]``）。"""
        return {
            "docId": self.doc_id,
            "titlePath": self.title_path,
            "score": self.score,
            "channel": self.channel,
            "scope": self.scope,
        }

    def to_reference(self) -> dict[str, object]:
        """投影成「知识库依据」载荷（``done.result.references[]``，拍板 #5 四键）。"""
        return {
            "docId": self.doc_id,
            "titlePath": self.title_path,
            "score": self.score,
            "scope": self.scope,
        }


@dataclass(frozen=True, slots=True)
class ConsoleKnowledge:
    """总控台检索结果：跨库合并后的 Top-N + 逐库命中（供 small-to-big 组装）。"""

    hits: tuple[KnowledgeHit, ...]
    global_hits: tuple[SearchHit, ...]
    module_hits: tuple[SearchHit, ...]

    def references(self) -> list[dict[str, object]]:
        """``done.result.references`` 载荷（四键；顺序 = 融合分降序）。"""
        return [hit.to_reference() for hit in self.hits]


def channel_of(channels: frozenset[str]) -> str:
    """把单库命中的通道集合折成契约取值（单通道直言其名，双通道 = ``hybrid``）。"""
    if len(channels) == 1:
        return next(iter(channels))
    return CHANNEL_HYBRID


def _to_knowledge_hit(hit: SearchHit, *, scope: str, score: float) -> KnowledgeHit:
    return KnowledgeHit(
        doc_id=hit.doc_id,
        title_path=hit.title_path,
        score=score,
        channel=channel_of(hit.channels),
        scope=scope,
        chunk_id=hit.chunk_id,
    )


def module_kb_path(profile: str) -> Path:
    """模组知识库路径（只计算不建目录；不存在是**合法空态**）。"""
    return resolve_db_target(DB_KIND_MODULE_KB, profile=profile).path


def global_corpus_path() -> Path:
    """全局语料库路径（随包只读资产；缺失 → 调用方显式报错）。"""
    return resolve_db_target(DB_KIND_GLOBAL_CORPUS).path


def _require_global_corpus() -> None:
    """全局语料库**存在性**前置校验（缺失 = 显式资产错误，⛔ 不静默空态）。"""
    path = global_corpus_path()
    if not path.exists():
        raise CorpusUnavailableError(f"全局知识库资产缺失：找不到 {path}")
    if not path.is_file():
        raise CorpusUnavailableError(f"全局知识库资产不是文件：{path}")


def _search_global(query: str, *, top_k: int) -> list[SearchHit]:
    """全局库单库检索（缺失 / 打不开 → :class:`CorpusUnavailableError`）。"""
    _require_global_corpus()
    try:
        return search(query, db_kind=DB_KIND_GLOBAL_CORPUS, top_k=top_k)
    except sqlite3.Error as exc:
        raise CorpusUnavailableError(
            f"全局知识库资产打不开（{type(exc).__name__}）：{global_corpus_path()}"
        ) from exc


def _search_module(query: str, *, profile: str, top_k: int) -> list[SearchHit]:
    """模组库单库检索；**库文件不存在 = 合法空态**（开团前未投喂模组）。"""
    if not module_kb_path(profile).exists():
        return []
    return search(query, db_kind=DB_KIND_MODULE_KB, profile=profile, top_k=top_k)


@dataclass(frozen=True, slots=True)
class ScopeSearchResult:
    """单 scope 检索结果（命中 + 可选的 small-to-big 上下文）。

    ``context`` 仅在调用方要求（``include_context=True``）且**有命中**时组装；
    零命中 = 空串（合法空态：库存在但没查到东西）。
    """

    hits: tuple[KnowledgeHit, ...]
    context: str


def _search_scope_raw(
    query: str, *, scope: str, profile: str | None, top_k: int
) -> list[SearchHit]:
    """按 scope 分派到单库检索（⛔ 单次调用单库）。"""
    if scope == SCOPE_NPC:
        raise ScopeNotImplementedError(
            "NPC 记忆点库检索尚未实现（Day 6 交付），本轮契约保留该枚举"
        )
    if scope == SCOPE_GLOBAL:
        return _search_global(query, top_k=top_k)
    if scope == SCOPE_MODULE:
        if profile is None:
            raise ValueError("scope=module 必须提供档案名")
        return _search_module(query, profile=profile, top_k=top_k)
    raise ValueError(f"未知检索范围：{scope}")


def search_scope_result(
    query: str,
    *,
    scope: str,
    profile: str | None = None,
    top_k: int = DEFAULT_TOP_K,
    include_context: bool = False,
) -> ScopeSearchResult:
    """**单 scope 单库**检索（``POST /api/retrieval/search`` 的唯一实现）。

    Args:
        query: 查询文本（非空；长度上限由 api 层按契约校验）。
        scope: :data:`SCOPES` 之一。
        profile: 档案名（``scope=module`` 必填，由 api 层经 ``require_active_profile()`` 取）。
        top_k: 返回条数（调用方已按 1..20 校验）。
        include_context: 是否附 small-to-big 组装上下文（含来源行）。

    Returns:
        :class:`ScopeSearchResult`（命中降序；``context`` 见该类 docstring）。

    Raises:
        ScopeNotImplementedError: ``scope=npc``（结构化占位）。
        CorpusUnavailableError: ``scope=global`` 且随包资产缺失 / 打不开。
    """
    raw = _search_scope_raw(query, scope=scope, profile=profile, top_k=top_k)
    hits = tuple(_to_knowledge_hit(hit, scope=scope, score=hit.score) for hit in raw)
    context = ""
    if include_context and raw:
        db_kind = (
            DB_KIND_GLOBAL_CORPUS if scope == SCOPE_GLOBAL else DB_KIND_MODULE_KB
        )
        context = build_context(
            raw, db_kind=db_kind, profile=profile if scope == SCOPE_MODULE else None
        )
    return ScopeSearchResult(hits=hits, context=context)


def search_scope(
    query: str,
    *,
    scope: str,
    profile: str | None = None,
    top_k: int = DEFAULT_TOP_K,
) -> list[KnowledgeHit]:
    """单 scope 单库检索（只取命中列表的薄包装，见 :func:`search_scope_result`）。"""
    return list(
        search_scope_result(query, scope=scope, profile=profile, top_k=top_k).hits
    )


def search_console_knowledge(
    query: str, *, profile: str | None, top_k: int = DEFAULT_TOP_K
) -> ConsoleKnowledge:
    """总控台跨库检索（拍板 #5）：global 恒查；**存在**档案且模组库文件存在时并查 module。

    - ⛔ 不调用 ``require_active_profile()``：开团前未建档也应能查全局规则（产品语义）；
    - 跨库合并 = rank-based RRF（:func:`app.core.rag.merge_ranked`，k=60 单点）；
    - 全局资产缺失 → :class:`CorpusUnavailableError`（流内 error 事件终局）。

    Args:
        query: 查询文本。
        profile: **创建任务时锁定的档案快照**（``None`` = 无档案，只查全局）。
        top_k: 合并后保留条数。

    Returns:
        :class:`ConsoleKnowledge`：合并 Top-N + 逐库命中（供上下文组装）。
    """
    scopes: list[str] = [SCOPE_GLOBAL]
    global_hits = _search_global(query, top_k=top_k)
    groups: list[list[SearchHit]] = [global_hits]
    module_hits: list[SearchHit] = []
    if profile is not None and module_kb_path(profile).exists():
        module_hits = _search_module(query, profile=profile, top_k=top_k)
        if module_hits:
            scopes.append(SCOPE_MODULE)
            groups.append(module_hits)

    merged = merge_ranked(groups, top_k=top_k)
    hits = tuple(
        _to_knowledge_hit(
            item.hit, scope=scopes[item.group_index], score=item.score
        )
        for item in merged
    )
    selected_global = tuple(item.hit for item in merged if item.group_index == 0)
    selected_module = tuple(
        item.hit for item in merged if item.group_index == 1
    )
    return ConsoleKnowledge(
        hits=hits, global_hits=selected_global, module_hits=selected_module
    )


def build_console_context(knowledge: ConsoleKnowledge, *, profile: str | None) -> str:
    """把跨库命中组装成 single-to-big 上下文（每段带来源行；⛔ 无命中返回 ``""``）。

    每个库各自调 :func:`app.core.rag.build_context`（含来源行），拼接时去掉重复的
    :data:`app.core.rag.CONTEXT_HEADER`（只保留一个头）。
    """
    parts: list[str] = []
    for db_kind, group_profile, group in (
        (DB_KIND_GLOBAL_CORPUS, None, knowledge.global_hits),
        (DB_KIND_MODULE_KB, profile, knowledge.module_hits),
    ):
        if not group:
            continue
        text = build_context(list(group), db_kind=db_kind, profile=group_profile)
        if not text:
            continue
        if parts and text.startswith(CONTEXT_HEADER):
            text = text[len(CONTEXT_HEADER) :].lstrip("\n")
        parts.append(text)
    return "\n\n".join(parts)


    "ScopeSearchResult",
__all__ = [
    "CHANNEL_HYBRID",
    "DEFAULT_TOP_K",
    "EMPTY_CONTEXT_PLACEHOLDER",
    "MAX_QUERY_CHARS",
    "MAX_REWRITE_CHARS",
    "MAX_TOP_K",
    "MIN_TOP_K",
    "SCOPES",
    "SCOPES_IMPLEMENTED",
    "SCOPE_GLOBAL",
    "SCOPE_MODULE",
    "SCOPE_NPC",
    "ConsoleKnowledge",
    "CorpusUnavailableError",
    "KnowledgeHit",
    "ScopeNotImplementedError",
    "build_console_context",
    "channel_of",
    "global_corpus_path",
    "module_kb_path",
    "search_scope_result",
    "search_console_knowledge",
    "search_scope",
]