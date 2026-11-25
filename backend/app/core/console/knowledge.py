"""检索编排：单 scope 检索（端点面）+ 总控台跨库检索（console_chat 面）。

契约出处：架构文档 §4.3（RAG 检索管线 / RRF k=60 单点）+ §4.6（档案路由）+ PRD
F-01-2（自由对话）+ F-02-1（叙事化检索）+ 监督方 D4R1 拍板 #3/#5。

红线：

- **单次调用单 scope 单库**；跨库只在**应用层**做 rank-based RRF 合并
  （:func:`app.core.rag.merge_ranked`），⛔ 不 ATTACH / ⛔ 不跨库 JOIN（F-03-7 不串台）；
- ⛔ 本模块不 import fastapi、不含 HTTP 状态码；错误类型由 api 层映射；
- 两处 D4R2 检索侧增强（RAG 方案 §5.5 消费口径 1/2/3）：:func:`search_console_knowledge`
  先走 **alias 精确命中通道**（:mod:`app.core.console.entities`：实体归一 → 目标块直取，
  与 BM25∪KNN 结果同源 RRF 合并）；:func:`search_spell_listing` 走 **spell_meta 列举型
  SQL 分支**（「法师三环有哪些法术」类结构化列举；跳过向量检索、references 为单条表来源）。
- 合法空态**四处**（⛔ 不静默回退）：``scope=module`` 且模组库文件不存在 → 空命中；
  检索零命中 → 空命中；库内无 ``alias_table`` / ``corpus_meta`` → alias 通道空命中；
  法术列举筛选零行 → 显式「没有任何命中」上下文（⛔ 不返回空串）。
  资产缺失 / 打不开 / 表缺失一律显式报 :class:`CorpusUnavailableError`。
"""

from __future__ import annotations

import sqlite3
import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from app.core.console.class_facts import find_class_facts
from app.core.console.evidence import requires_full_evidence, select_evidence
from app.core.console.entities import (
    EntityMatch,
    alias_channel_hits,
    resolve_entities,
    reuse_alias_catalogues,
)
from app.core.console.intent import SpellFilter, parse_retrieval_queries
from app.core.rag.retrieval import RRF_K, reuse_query_vectors
from app.core.rag import (
    CONTEXT_HEADER,
    SearchHit,
    build_context,
    merge_ranked,
    search,
)
from app.db import (
    DB_KIND_GLOBAL_CORPUS,
    DB_KIND_MODULE_KB,
    SPELL_META_TABLE,
    db_connect,
    resolve_db_target,
)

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
_LOGGER = logging.getLogger(__name__)


#: 元术语 → DND 规范词扩展表（D7R0.5 包B B2；触发词 casefold 子串命中即扩展，
#: 扩展词只喂 FTS 第二名单——OR 连接只增召回，BM25 负责精排）
META_TERM_EXPANSIONS: Final[tuple[tuple[tuple[str, ...], str], ...]] = (
    (("怪物面板", "怪物数据", "生物数据", "数据面板", "属性面板", "完整面板", "面板"),
     "生物数据 护甲等级 AC 生命值 HP 挑战等级 属性值 豁免"),
    (("stat block", "statblock"),
     "生物数据 护甲等级 AC 生命值 HP 挑战等级"),
)


def expand_meta_terms(query: str) -> str | None:
    """元术语扩展（纯函数）：casefold 子串命中触发词 → 收集对应组扩展词
    （多组命中合并去重保序，空格连接）；零命中 → None。"""
    folded = query.casefold()
    words: dict[str, None] = {}
    for triggers, expansion in META_TERM_EXPANSIONS:
        if any(trigger.casefold() in folded for trigger in triggers):
            words.update(dict.fromkeys(expansion.split()))
    return " ".join(words) if words else None


#: 跨库 tier 软优先权重（D7R0.5 包B B3；塞西尔 2026-10-12 拍板④：
#: 模组知识＞PHB2024＞官方拓展规则＞三方模组规则；旧核心降半档 = 监督方 2026-10-13 定案）
TIER_WEIGHT_ALIAS: Final[float] = 1.00
TIER_WEIGHT_MODULE: Final[float] = 1.00
TIER_WEIGHT_CORE_2024: Final[float] = 0.95
TIER_WEIGHT_CORE_LEGACY: Final[float] = 0.90
TIER_WEIGHT_OFFICIAL: Final[float] = 0.85
TIER_WEIGHT_THIRD_PARTY: Final[float] = 0.70

CORE_2024_BOOKS: Final[frozenset[str]] = frozenset({"玩家手册2024", "城主指南2024", "怪物图鉴2025"})
CORE_LEGACY_BOOKS: Final[frozenset[str]] = frozenset({"玩家手册", "城主指南", "怪物图鉴"})
THIRD_PARTY_BOOKS: Final[frozenset[str]] = frozenset(
    {"第三方", "模组", "DNDBeyond", "其他", "空白页模板", "template", "template2"}
)


def tier_weight_for(*, scope: str, title_path: str | None, is_alias: bool) -> float:
    """tier 软优先权重（纯函数）：is_alias → 1.00（精确通道强语义保留）；
    scope=module → 1.00；scope=global：书名 = title_path 按 " > " 取首段
    （无分隔取全串），CORE_2024 → 0.95，CORE_LEGACY → 0.90，THIRD_PARTY → 0.70，
    其余（含 title_path None / 未知书目）→ 0.85。"""
    if is_alias:
        return TIER_WEIGHT_ALIAS
    if scope == SCOPE_MODULE:
        return TIER_WEIGHT_MODULE
    book = title_path.split(" > ", 1)[0] if title_path is not None else None
    if book in CORE_2024_BOOKS:
        return TIER_WEIGHT_CORE_2024
    if book in CORE_LEGACY_BOOKS:
        return TIER_WEIGHT_CORE_LEGACY
    if book in THIRD_PARTY_BOOKS:
        return TIER_WEIGHT_THIRD_PARTY
    return TIER_WEIGHT_OFFICIAL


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
    #: 同一已选来源页内，按职业等级直取的上下文；不扩大最终来源名额。
    focused_contexts: tuple[tuple[str, str], ...] = ()

    def references(self) -> list[dict[str, object]]:
        """``done.result.references`` 载荷（四键；顺序与最终上下文选中结果一致）。"""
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


def _sqlite_failure(exc: BaseException) -> sqlite3.Error | None:
    """取出 sqlite 故障本体；兼容 db 连接层对扩展初始化失败的 RuntimeError 包装。

    只读全局库在 sqlite-vec 初始化阶段遇到损坏文件时，底层的
    ``sqlite3.DatabaseError`` 会被连接层包成 ``RuntimeError``；这里沿 ``__cause__``
    识别出真实故障，⛔ 不把其它环境级 RuntimeError 误报成语料资产错误。
    """
    if isinstance(exc, sqlite3.Error):
        return exc
    if isinstance(exc, RuntimeError) and isinstance(exc.__cause__, sqlite3.Error):
        return exc.__cause__
    return None


def _has_table(conn: sqlite3.Connection, table_name: str) -> bool:
    """库内是否存在该表（结构化资产前置校验；⛔ 不建表、⛔ 不写入）。"""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name = ?", (table_name,)
    ).fetchone()
    return row is not None


def _search_global(query: str, *, top_k: int, fts_expansion: str | None = None) -> list[SearchHit]:
    """全局库单库检索（缺失 / 打不开 → :class:`CorpusUnavailableError`）。"""
    _require_global_corpus()
    try:
        return search(query, db_kind=DB_KIND_GLOBAL_CORPUS, top_k=top_k,
                      **({"fts_expansion": fts_expansion} if fts_expansion is not None else {}))
    except (sqlite3.Error, RuntimeError) as exc:
        failure = _sqlite_failure(exc)
        if failure is None:
            raise
        raise CorpusUnavailableError(
            f"全局知识库资产打不开（{type(failure).__name__}）：{global_corpus_path()}"
        ) from exc


def _unavailable_for_db(
    db_kind: str, profile: str | None, exc: sqlite3.Error
) -> CorpusUnavailableError:
    """sqlite 失败 → 按库别构造资产错误（复盘 D4-S1：检索与组装段同源口径）。

    模组库损坏的处置是**重新投喂该模组**（用户可自助），全局语料损坏才是重装
    应用；两类文案必须分开，⛔ 不让模组库损坏误导用户去查 API / 重装。
    """
    if db_kind == DB_KIND_MODULE_KB and profile is not None:
        return CorpusUnavailableError(
            f"模组知识库不可用（{type(exc).__name__}）：{module_kb_path(profile)}。"
            "请重新投喂该模组"
        )
    return CorpusUnavailableError(
        f"全局知识库资产打不开（{type(exc).__name__}）：{global_corpus_path()}"
    )


def _search_module(query: str, *, profile: str, top_k: int,
                   fts_expansion: str | None = None) -> list[SearchHit]:
    """模组库单库检索；**库文件不存在 = 合法空态**（开团前未投喂模组）。

    文件存在但打不开 / 损坏 → :class:`CorpusUnavailableError`（复盘 D4-S1：与
    全局库同口径显式资产错误，⛔ 不让 sqlite3.Error 漏到 api 层成裸 500 /
    流内误导性上游错误）。
    """
    if not module_kb_path(profile).exists():
        return []
    try:
        return search(query, db_kind=DB_KIND_MODULE_KB, profile=profile, top_k=top_k,
                      **({"fts_expansion": fts_expansion} if fts_expansion is not None else {}))
    except (sqlite3.Error, RuntimeError) as exc:
        failure = _sqlite_failure(exc)
        if failure is None:
            raise
        raise _unavailable_for_db(DB_KIND_MODULE_KB, profile, failure) from exc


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
        CorpusUnavailableError: ``scope=global`` 随包资产缺失 / 打不开，或
            ``scope=module`` 模组库损坏（复盘 D4-S1，含上下文组装段）。
    """
    raw = _search_scope_raw(query, scope=scope, profile=profile, top_k=top_k)
    hits = tuple(_to_knowledge_hit(hit, scope=scope, score=hit.score) for hit in raw)
    context = ""
    if include_context and raw:
        db_kind = (
            DB_KIND_GLOBAL_CORPUS if scope == SCOPE_GLOBAL else DB_KIND_MODULE_KB
        )
        try:
            context = build_context(
                raw, db_kind=db_kind, profile=profile if scope == SCOPE_MODULE else None
            )
        except (sqlite3.Error, RuntimeError) as exc:
            # 复盘 D4-S1：small-to-big 组装段与检索访问同一库，损坏处置同源
            failure = _sqlite_failure(exc)
            if failure is None:
                raise
            raise _unavailable_for_db(
                db_kind, profile if scope == SCOPE_MODULE else None, failure
            ) from exc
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


def _search_console_once(
    query: str, *, profile: str | None, top_k: int = DEFAULT_TOP_K,
    focused: bool = False,
) -> ConsoleKnowledge:
    """总控台跨库检索（拍板 #5）：global 恒查；**存在**档案且模组库文件存在时并查 module。

    - ⛔ 不调用 ``require_active_profile()``：开团前未建档也应能查全局规则（产品语义）；
    - **alias 精确命中通道**（D4R2 拍板 #5）：查询先过实体归一（:mod:`app.core.console.entities`），
      命中实体的目标块直接进池（``channel="alias"``，⛔ 不依赖向量通道），再与 BM25∪KNN
      结果按名次合并——同块去重时保留 alias 出处；
    - 跨库合并 = 带 tier 乘法权重的 rank-based RRF（k=60 单点）；references score 含 tier 偏置；
    - 元术语确定性扩展只喂两库的 FTS 第二名单，alias 与向量保持原查询；
    - 全局资产缺失 → :class:`CorpusUnavailableError`（流内 error 事件终局）。

    Args:
        query: 查询文本。
        profile: **创建任务时锁定的档案快照**（``None`` = 无档案，只查全局）。
        top_k: 合并后保留条数。

    Returns:
        :class:`ConsoleKnowledge`：合并 Top-N + 逐库命中（供上下文组装）。
    """
    expansion = expand_meta_terms(query)
    expansion_args = {"fts_expansion": expansion} if expansion is not None else {}
    facts = None
    if focused:
        _require_global_corpus()
        try:
            facts = find_class_facts(query)
        except (sqlite3.Error, RuntimeError) as exc:
            failure = _sqlite_failure(exc)
            if failure is None:
                raise
            raise _unavailable_for_db(DB_KIND_GLOBAL_CORPUS, None, failure) from exc
    # 已确定为职业基础资料时，不能再让“生命”词干补全到生命灵光等法术。
    alias_hits = [facts.hit] if facts is not None else alias_channel_hits_for_query(query)
    alias_chunk_ids = {hit.chunk_id for hit in alias_hits}
    # 同一块若已被 alias 通道精确命中，混合通道不再重复计入（保留 alias 出处标记）
    global_hits = [
        hit
        for hit in _search_global(query, top_k=top_k, **expansion_args)
        if hit.chunk_id not in alias_chunk_ids
    ]

    groups: list[tuple[str, list[SearchHit]]] = []
    if alias_hits:
        groups.append((SCOPE_GLOBAL, alias_hits))
    groups.append((SCOPE_GLOBAL, global_hits))
    if profile is not None and module_kb_path(profile).exists():
        module_hits = _search_module(query, profile=profile, top_k=top_k, **expansion_args)
        if module_hits:
            groups.append((SCOPE_MODULE, module_hits))

    def weight_for(group_index: int, hit: SearchHit) -> float:
        return tier_weight_for(
            scope=groups[group_index][0], title_path=hit.title_path,
            is_alias=hit.channels == frozenset({"alias"}),
        )

    merged = merge_ranked([hits for _scope, hits in groups], top_k=top_k, weight_for=weight_for)
    hits = tuple(
        _to_knowledge_hit(
            item.hit, scope=groups[item.group_index][0], score=item.score
        )
        for item in merged
    )
    selected_global = tuple(
        item.hit for item in merged if groups[item.group_index][0] == SCOPE_GLOBAL
    )
    selected_module = tuple(
        item.hit for item in merged if groups[item.group_index][0] == SCOPE_MODULE
    )
    return ConsoleKnowledge(
        hits=hits, global_hits=selected_global, module_hits=selected_module,
        focused_contexts=((facts.hit.doc_id, facts.context),)
        if facts is not None and any(hit.doc_id == facts.hit.doc_id for hit in selected_global) else (),
    )


def merge_query_knowledge(
    results: Sequence[ConsoleKnowledge], *, top_k: int,
) -> ConsoleKnowledge:
    """原问题在首位；先保留各子问题的最佳命中，再按 RRF 补齐。

    同一块跨查询只出现一次；不同物理库的 chunk_id 即使相同也不能互相覆盖。
    子问题最佳命中相同时共享名额，不用次优无关块凑覆盖数。
    """
    scores: dict[tuple[str, int], float] = {}
    candidates: dict[tuple[str, int], KnowledgeHit] = {}
    raw_hits: dict[tuple[str, int], SearchHit] = {}
    for result in results:
        for scope, group in ((SCOPE_GLOBAL, result.global_hits),
                             (SCOPE_MODULE, result.module_hits)):
            for raw in group:
                raw_hits.setdefault((scope, raw.chunk_id), raw)
        seen: set[tuple[str, int]] = set()
        for rank, hit in enumerate(result.hits, 1):
            key = (hit.scope, hit.chunk_id)
            if key in seen:
                continue
            seen.add(key)
            scores[key] = scores.get(key, 0.0) + 1.0 / (RRF_K + rank)
            candidates.setdefault(key, hit)

    selected: dict[tuple[str, int], None] = {}
    for result in results[1:]:
        if result.hits:
            hit = result.hits[0]
            selected.setdefault((hit.scope, hit.chunk_id), None)
        if len(selected) >= top_k:
            break
    for key in sorted(scores, key=lambda item: scores[item], reverse=True):
        if len(selected) >= top_k:
            break
        selected.setdefault(key, None)
    return ConsoleKnowledge(
        hits=tuple(replace(candidates[key], score=scores[key]) for key in selected),
        global_hits=tuple(raw_hits[key] for key in selected if key[0] == SCOPE_GLOBAL),
        module_hits=tuple(raw_hits[key] for key in selected if key[0] == SCOPE_MODULE),
        focused_contexts=tuple(dict(
            (doc_id, context) for result in results for doc_id, context in result.focused_contexts
            if any(candidates[key].doc_id == doc_id and key[0] == SCOPE_GLOBAL for key in selected)
        ).items()),
    )


def search_console_knowledge(
    query: str, *, profile: str | None, top_k: int = DEFAULT_TOP_K,
    queries: Sequence[str] = (),
) -> ConsoleKnowledge:
    """有界多问题检索；所有分查共用创建时的档案快照，最终仍只注入 Top-K。

    无有效计划时完全复用原单问题链路。保留原问题防止规划遗漏；任一资产
    错误照常传播，不以其它查询的局部成功掩盖故障。
    """
    top_k = max(MIN_TOP_K, min(top_k, MAX_TOP_K))
    focused = tuple(item for item in parse_retrieval_queries(list(queries))
                    if item.casefold() != query.strip().casefold())
    with reuse_query_vectors(), reuse_alias_catalogues():
        original = _search_console_once(query, profile=profile, top_k=top_k)
        if not focused:
            return original
        results = [original, *(_search_console_once(item, profile=profile, top_k=top_k, focused=True)
                               for item in focused)]
    return merge_query_knowledge(results, top_k=top_k)


def alias_channel_hits_for_query(query: str) -> list[SearchHit]:
    """alias 精确命中通道（D4R2 拍板 #5）：实体归一 → 目标块直取（全局库）。

    - 归一：:func:`app.core.console.entities.resolve_entities`（``alias_table`` 子串
      匹配，「酸液飞溅」/「Acid Splash」→ 同一目标 + 锚点）；
    - 取块：:func:`app.core.console.entities.alias_channel_hits`（含锚点标题的块优先，
      ``channels={\"alias\"}``）；
    - 库内无别名资产 → 空列表（合法空态，见模块 docstring）；读失败 → 资产错误（显式）。
    """
    # 资产存在性前置校验必须先于任何连接：⛔ 不让「连一个不存在的库」静默造出空库
    _require_global_corpus()
    try:
        entities: list[EntityMatch] = resolve_entities(query)
        return alias_channel_hits(entities)
    except (sqlite3.Error, RuntimeError) as exc:
        failure = _sqlite_failure(exc)
        if failure is None:
            raise
        raise CorpusUnavailableError(
            f"全局知识库别名资产不可用（{type(failure).__name__}）：{global_corpus_path()}"
        ) from exc


#: 学派写法后缀（分类器可能给「塑能系」/「塑能学派」；``spell_meta.school`` 存裸名）
SCHOOL_SUFFIXES: Final[tuple[str, ...]] = ("学派", "系", "派")

#: 环阶整数 → ``spell_meta.level`` 取值（真库实测形态 = 中文「三环」「戏法」，非数字）
SPELL_LEVEL_LABELS: Final[tuple[str, ...]] = (
    "戏法", "一环", "二环", "三环", "四环", "五环", "六环", "七环", "八环", "九环",
)

#: 职业中文名 → ``spell_meta.classes`` 单字缩写（真库 DISTINCT 实测十值：法术诗德锁牧软械帕无）
SPELL_CLASS_ABBREVIATIONS: Final[dict[str, str]] = {
    "吟游诗人": "诗",
    "诗人": "诗",
    "诗": "诗",
    "牧师": "牧",
    "牧": "牧",
    "德鲁伊": "德",
    "德": "德",
    "圣武士": "帕",
    "圣骑士": "帕",
    "帕": "帕",
    "游侠": "软",
    "软": "软",
    "术士": "术",
    "术": "术",
    "法师": "法",
    "巫师": "法",
    "法": "法",
    "邪术师": "锁",
    "魔契师": "锁",
    "锁": "锁",
    "奇械师": "械",
    "械": "械",
}

#: 列举分支单次最多注入的表行数（真库最大单条件集 = 三环+法师 121 行；超出显式记截断）
MAX_SPELL_LISTING_ROWS: Final[int] = 150

#: 结构化列举来自整张 ``spell_meta`` 表而非分块文档，故使用稳定的合成来源 id。
SPELL_LISTING_DOC_ID: Final[str] = "spell_meta"

#: 确定性 SQL 列举没有检索融合分；1.0 仅为来源面板的固定展示值，非检索得分。
SPELL_LISTING_SCORE: Final[float] = 1.0


@dataclass(frozen=True, slots=True)
class SpellListingRow:
    """``spell_meta`` 一行（列举分支的注入素材；字段 = 真库勘察实测列）。"""

    zh_name: str
    en_name: str | None
    level: str | None
    school: str | None
    classes: str | None
    casting_time: str | None
    source_book: str | None


@dataclass(frozen=True, slots=True)
class SpellListing:
    """法术列举分支结果（列表上下文；references 恒为单条结构化表来源）。

    Attributes:
        context: 注入 prompt 的「背景知识」段（含来源与筛选条件；零行 = 显式无命中说明）。
        total: 该筛选条件下的总行数（截断前）。
        shown: 实际列出的行数（超过上限时截断）。
        filter_text: 人类可读筛选条件（供上下文头与自检脚本对账）。
        rows: 实际列出的结构化行（自检脚本逐行核对字段用）。
    """

    context: str
    total: int
    shown: int
    filter_text: str
    rows: tuple[SpellListingRow, ...]

    def to_reference(self) -> dict[str, object]:
        """投影为四键依据；合成 docId 指向表来源，score=1.0 非检索得分。"""
        return {
            "docId": SPELL_LISTING_DOC_ID,
            "titlePath": f"《5E万法大全》法术属性表（筛选条件：{self.filter_text}）",
            "score": SPELL_LISTING_SCORE,
            "scope": SCOPE_GLOBAL,
        }


def _normalize_school(value: str) -> str:
    """归一学派写法（剥掉「学派 / 系 / 派」后缀；⛔ 不改字形本体）。"""
    school = value.strip()
    for suffix in SCHOOL_SUFFIXES:
        if school.endswith(suffix) and len(school) > len(suffix):
            school = school[: -len(suffix)]
    return school.strip()


def _spell_listing_plan(
    spell_filter: SpellFilter,
) -> tuple[str, list[object], str, str | None]:
    """拼装列举 SQL 的 WHERE 子句（非空字段才进 WHERE；返回值含非法条件说明）。

    Returns:
        ``(where 子句, 参数, 筛选用中文描述, 非法条件说明)``；非法说明非 ``None`` =
        该筛选条件无法映射到表取值（显式零命中，⛔ 不静默忽略用户的约束）。
    """
    clauses: list[str] = []
    params: list[object] = []
    noted: list[str] = []

    if spell_filter.level is not None:
        level_index = spell_filter.level
        if not 0 <= level_index < len(SPELL_LEVEL_LABELS):
            return "", [], "", f"环阶 {level_index} 不在支持范围（0~9）"
        clauses.append("level = ?")
        params.append(SPELL_LEVEL_LABELS[level_index])
        noted.append(f"环阶={SPELL_LEVEL_LABELS[level_index]}")

    if spell_filter.class_name is not None:
        abbreviation = SPELL_CLASS_ABBREVIATIONS.get(spell_filter.class_name)
        if abbreviation is None:
            return "", [], "", f"职业「{spell_filter.class_name}」不在已知职业表内"
        # classes 是空格分隔的缩写序列（'术 法 锁' / '法'）→ 前后补空格做整词匹配
        clauses.append("(' ' || classes || ' ') LIKE ?")
        params.append(f"% {abbreviation} %")
        noted.append(f"职业={spell_filter.class_name}")

    if spell_filter.school is not None:
        school = _normalize_school(spell_filter.school)
        if not school:
            return "", [], "", "学派取值为空"
        clauses.append("school = ?")
        params.append(school)
        noted.append(f"学派={school}")

    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    return where, params, "、".join(noted) if noted else "无筛选条件（全表）", None


def _spell_listing_line(index: int, row: SpellListingRow) -> str:
    """一行 markdown 列表项（法术名 / 环阶 / 学派 / 施法时间 / 来源书代码）。"""
    name = f"{row.zh_name}（{row.en_name}）" if row.en_name else row.zh_name
    return (
        f"{index}. {name} — {row.level or '未标注环阶'} · {row.school or '未标注学派'}"
        f" · 施法时间：{row.casting_time or '未标注'} · 来源书：{row.source_book or '未标注'}"
    )


def _spell_listing_row(raw: object) -> SpellListingRow:
    """sqlite3.Row → :class:`SpellListingRow`（缺列一律 None，⛔ 不编造）。"""

    def _text(key: str) -> str | None:
        value = raw[key]  # type: ignore[index]
        return None if value is None else str(value)

    return SpellListingRow(
        zh_name=str(raw["zh_name"]),  # type: ignore[index]
        en_name=_text("en_name"),
        level=_text("level"),
        school=_text("school"),
        classes=_text("classes"),
        casting_time=_text("casting_time"),
        source_book=_text("source_book"),
    )


def search_spell_listing(
    spell_filter: SpellFilter, *, limit: int = MAX_SPELL_LISTING_ROWS,
    source_book: str | None = None,
) -> SpellListing:
    """``spell_meta`` 一条 SQL 的列举型查询（「法师三环有哪些法术」；⛔ 不含向量检索）。

    该分支的答案完全来自结构化表：调用方据此**跳过向量检索**，
    ``references`` 填一条表来源（含筛选条件；正常、零行、无法执行均相同）。

    Args:
        spell_filter: 分类产出的筛选（仅 dictionary 路可能非空）。
        limit: 最多列出条数（默认 :data:`MAX_SPELL_LISTING_ROWS`）。
        source_book: 法术属性表的来源书代码，为空时包含所有来源。

    Returns:
        :class:`SpellListing`（零行 = 显式「没有任何命中」上下文，⛔ 不返回空串）。

    Raises:
        CorpusUnavailableError: 全局资产缺失 / 打不开 / ``spell_meta`` 表缺失。
    """
    _require_global_corpus()
    where, params, filter_text, invalid = _spell_listing_plan(spell_filter)
    if invalid is not None:
        return SpellListing(
            context=(
                f"{CONTEXT_HEADER}\n（来源：《5E万法大全》法术属性表；"
                f"筛选条件无法执行：{invalid}）"
            ),
            total=0,
            shown=0,
            filter_text=filter_text or invalid,
            rows=(),
        )
    if source_book is not None:
        where += " AND source_book = ?" if where else " WHERE source_book = ?"
        params.append(source_book)
        filter_text = f"来源书={source_book}、{filter_text}" if not spell_filter.is_empty else f"来源书={source_book}"

    try:
        with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
            if not _has_table(conn, SPELL_META_TABLE):
                raise CorpusUnavailableError(
                    f"全局知识库缺少法术属性表（{SPELL_META_TABLE}）：{global_corpus_path()}"
                )
            total = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM {SPELL_META_TABLE}{where}", params
                ).fetchone()[0]
            )
            raw_rows = conn.execute(
                f"SELECT zh_name, en_name, level, school, classes, casting_time, source_book"
                f" FROM {SPELL_META_TABLE}{where} ORDER BY id LIMIT ?",
                [*params, limit],
            ).fetchall()
    except (sqlite3.Error, RuntimeError) as exc:
        failure = _sqlite_failure(exc)
        if failure is None:
            raise
        raise CorpusUnavailableError(
            f"全局知识库法术属性表打不开（{type(failure).__name__}）：{global_corpus_path()}"
        ) from exc

    rows = tuple(_spell_listing_row(row) for row in raw_rows)
    header = f"（来源：《5E万法大全》法术属性表；筛选条件：{filter_text}；共 {total} 条"
    if rows and len(rows) < total:
        header += f"，下列前 {len(rows)} 条（已截断）"
    header += "）"
    if not rows:
        context = f"{CONTEXT_HEADER}\n{header[:-1]}：没有任何命中）"
    else:
        lines = [
            _spell_listing_line(index, row) for index, row in enumerate(rows, start=1)
        ]
        context = f"{CONTEXT_HEADER}\n{header}\n" + "\n".join(lines)
    return SpellListing(
        context=context,
        total=total,
        shown=len(rows),
        filter_text=filter_text,
        rows=rows,
    )


def build_console_context(
    knowledge: ConsoleKnowledge, *, profile: str | None, query: str | None = None,
) -> str:
    """把跨库命中组装成 single-to-big 上下文（每段带来源行；⛔ 无命中返回 ``""``）。

    每个库各自调 :func:`app.core.rag.build_context`（含来源行），拼接时去掉重复的
    :data:`app.core.rag.CONTEXT_HEADER`（只保留一个头）。

    Raises:
        CorpusUnavailableError: 任一库在组装段损坏（复盘 D4-S1：console 流内
            终局为 ``CORPUS_NOT_FOUND`` error 事件，文案按库别分开）。
    """
    if query is not None:
        return _build_compact_console_context(knowledge, profile=profile, query=query)
    parts: list[str] = []
    focused = dict(knowledge.focused_contexts)
    selected_docs = {hit.doc_id for hit in knowledge.global_hits}
    for doc_id, context in focused.items():
        if doc_id in selected_docs:
            parts.append(context)
    for db_kind, group_profile, group in (
        (DB_KIND_GLOBAL_CORPUS, None, knowledge.global_hits),
        (DB_KIND_MODULE_KB, profile, knowledge.module_hits),
    ):
        if db_kind == DB_KIND_GLOBAL_CORPUS:
            group = tuple(hit for hit in group if hit.doc_id not in focused)
        if not group:
            continue
        try:
            text = build_context(list(group), db_kind=db_kind, profile=group_profile)
        except (sqlite3.Error, RuntimeError) as exc:
            failure = _sqlite_failure(exc)
            if failure is None:
                raise
            raise _unavailable_for_db(db_kind, group_profile, failure) from exc
        if not text:
            continue
        if parts and text.startswith(CONTEXT_HEADER):
            text = text[len(CONTEXT_HEADER) :].lstrip("\n")
        parts.append(text)
    context = "\n\n".join(parts)
    return f"{CONTEXT_HEADER}\n{context}" if context and not context.startswith(CONTEXT_HEADER) else context


def _build_compact_console_context(
    knowledge: ConsoleKnowledge, *, profile: str | None, query: str,
) -> str:
    """仅总控台使用的原文区间取证；保留来源身份、版本及每个已选对象。"""
    full = requires_full_evidence(query)
    focused = dict(knowledge.focused_contexts) if not full else {}
    texts: dict[tuple[str, str], str] = {}
    before = after = 0
    for scope, db_kind, group_profile, group in (
        (SCOPE_GLOBAL, DB_KIND_GLOBAL_CORPUS, None, knowledge.global_hits),
        (SCOPE_MODULE, DB_KIND_MODULE_KB, profile, knowledge.module_hits),
    ):
        if not group:
            continue
        try:
            with db_connect(db_kind, profile=group_profile) as conn:
                for doc_id in dict.fromkeys(hit.doc_id for hit in group):
                    key = (scope, doc_id)
                    if scope == SCOPE_GLOBAL and doc_id in focused:
                        text = focused[doc_id]
                        texts[key] = text
                        before += len(text)
                        after += len(text)
                        continue
                    row = conn.execute(
                        "SELECT title_path, content FROM documents WHERE doc_id=?", (doc_id,),
                    ).fetchone()
                    if row is None:
                        continue
                    rows = conn.execute(
                        "SELECT ordinal, content FROM chunks WHERE doc_id=? ORDER BY ordinal", (doc_id,),
                    ).fetchall()
                    chosen = select_evidence(str(row["content"]),
                        [(int(item["ordinal"]), str(item["content"])) for item in rows],
                        {hit.ordinal for hit in group if hit.doc_id == doc_id}, full=full)
                    source = str(row["title_path"] or doc_id)
                    # 模组与全局同名、不同版本原文均独立保留，不能按相似文本合并。
                    detail = "原文完整页" if chosen.mode in {"full", "dependency-full"} else "原文节选"
                    texts[key] = f"（来源：{source}；范围：{scope}；{detail}）\n{chosen.text}"
                    before += chosen.baseline_characters
                    after += len(chosen.text)
        except (sqlite3.Error, RuntimeError) as exc:
            failure = _sqlite_failure(exc)
            if failure is None:
                raise
            raise _unavailable_for_db(db_kind, group_profile, failure) from exc
    ordered = dict.fromkeys((hit.scope, hit.doc_id) for hit in knowledge.hits)
    # 兼容只有逐库 raw 命中的内部调用；正常路径保持最终检索排名。
    ordered.update(dict.fromkeys(texts))
    parts = [texts[key] for key in ordered if key in texts]
    _LOGGER.info("总控台本地证据：sources=%d before_chars=%d after_chars=%d full=%s",
                 len(parts), before, after, full)
    return f"{CONTEXT_HEADER}\n" + "\n\n".join(parts) if parts else ""


__all__ = [
    "CHANNEL_HYBRID",
    "DEFAULT_TOP_K",
    "EMPTY_CONTEXT_PLACEHOLDER",
    "MAX_QUERY_CHARS",
    "MAX_REWRITE_CHARS",
    "MAX_SPELL_LISTING_ROWS",
    "MAX_TOP_K",
    "MIN_TOP_K",
    "SCHOOL_SUFFIXES",
    "SCOPES",
    "SCOPES_IMPLEMENTED",
    "SCOPE_GLOBAL",
    "SCOPE_MODULE",
    "SCOPE_NPC",
    "SPELL_CLASS_ABBREVIATIONS",
    "SPELL_LEVEL_LABELS",
    "SPELL_LISTING_DOC_ID",
    "SPELL_LISTING_SCORE",
    "ConsoleKnowledge",
    "CorpusUnavailableError",
    "KnowledgeHit",
    "ScopeNotImplementedError",
    "ScopeSearchResult",
    "SpellListing",
    "SpellListingRow",
    "alias_channel_hits_for_query",
    "build_console_context",
    "channel_of",
    "global_corpus_path",
    "module_kb_path",
    "merge_query_knowledge",
    "search_console_knowledge",
    "search_scope",
    "search_scope_result",
    "search_spell_listing",
    "expand_meta_terms",
    "tier_weight_for",
]
