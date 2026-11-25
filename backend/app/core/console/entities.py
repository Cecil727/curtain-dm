"""alias 精确命中通道：查询实体归一 + 目标块直取（RAG 方案 §5.5 检索侧消费 1/2；D4R2）。

数据源 = 全局语料库 ``alias_table``（D3-R2 产物，真库 5002 行；只读 immutable 连接）。
本模块提供三级能力：

- :func:`rank_alias_rows`：**纯函数**排序（不碰 DB，离线可断言）；
- :func:`resolve_entities`：查 ``alias_table`` → 归一为 :class:`EntityMatch`（含目标 doc_id）；
- :func:`alias_channel_hits`：按目标取该 doc 的块（**含锚点标题的块优先**），
  ``channels={"alias"}`` → 检索契约 ``channel="alias"``（``channel`` 是 str，
  ⛔ 零 schema 漂移）。

匹配口径（D4R2 拍板 #5「子串匹配 + 最长优先 + 上限 3 个实体」+ 一处词干补全）：

1. **直接包含**（主规则）：alias 的中文名（或英文名，大小写不敏感）出现在 query 中，
   匹配长度 = 该名长度，取中英文中较长的一支；
2. **词干补全**（次规则，**仅当主规则在整次查询上零命中**才启用）：query 的 jieba 词
   （≥2 字，与 FTS 通道同源分词 :func:`app.db.tokenize_for_fts`）是 alias 中文名的
   **前缀**，且附加字数 ≤ :data:`MAX_STEM_EXTRA`——解决「扔火球的射程有多远」这类
   只给词干的问法（D4R1 WARN 观察项本轮销账）；主规则有命中时**绝不**掺入词干候选，
   避免精确问法被「火球项链」这类邻近词条稀释；
3. 排序键 = 匹配长度降序 → 别名长度升序（同长度取最精炼词条）→ 行 id 升序（确定性）；
4. 同目标去重（``target_rel_path + anchor``），上限 :data:`MAX_ENTITIES` 个实体；
5. 长度 1 的别名（如「猿」「猫」）不入通道：单字命中噪声远大于收益。

⛔ 只读：查询一律经 :func:`app.db.db_connect`（全局库 = immutable 只读分支），
本模块零写路径、零副产物；⛔ 不 import fastapi、无 HTTP 概念。

合法空态（申报，与 :mod:`app.core.rag.retrieval` 的「未建索引库 = 合法零命中」同口径）：
库内无 ``alias_table`` / ``corpus_meta``（如合成测试库、模组库、未纳入导航资产的库）
→ 返回空列表；**全局资产本身缺失**由调用方在混合检索前显式报
:class:`app.core.console.knowledge.CorpusUnavailableError`，⛔ 不在此处兜底。
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Final

from app.core.rag.retrieval import SearchHit
from app.db import (
    ALIAS_TABLE,
    CORPUS_META_TABLE,
    DB_KIND_GLOBAL_CORPUS,
    db_connect,
    get_corpus_meta,
    tokenize_for_fts,
)

#: 本模块 logger（别名资产不一致等**数据层异常**的服务端留痕）
_LOGGER = logging.getLogger(__name__)

#: 别名最小长度（单字别名不入通道，见模块 docstring 第 5 条）
MIN_ALIAS_LEN: Final[int] = 2

#: 单次查询最多归一出的实体数（拍板 #5：上限 3）
MAX_ENTITIES: Final[int] = 3

#: 词干补全允许的附加字数（「火球」→「火球术」+1、「火球项链」+2；≥3 视为噪声）
MAX_STEM_EXTRA: Final[int] = 2

#: alias 通道标识（``SearchHit.channels`` / 检索契约 ``channel``）
ALIAS_CHANNEL: Final[str] = "alias"

#: alias 通道块的占位分值：本通道是**精确命中**，不产出相关度分；
#: 真实排序由跨库 RRF（:func:`app.core.rag.merge_ranked`）按名次给出。
ALIAS_CHANNEL_SCORE: Final[float] = 1.0

#: 块内元数据键（``chunks.meta`` JSON；D3-R2 实测结构）
_META_HEADING_PATH: Final[str] = "heading_path"

#: 块匹配优先级（0 最优：标题路径命中 = 锚点级直达）
_BLOCK_RANK_HEADING: Final[int] = 0
_BLOCK_RANK_HEAD: Final[int] = 1
_BLOCK_RANK_BODY: Final[int] = 2


@dataclass(frozen=True, slots=True)
class AliasRow:
    """``alias_table`` 一行（列名与取值形态 = D4R2 真库勘察实测）。"""

    id: int
    zh_name: str
    en_name: str | None
    school: str | None
    source_book: str | None
    target_rel_path: str
    anchor: str | None


@dataclass(frozen=True, slots=True)
class EntityMatch:
    """一条归一后的查询实体（目标 doc + 锚点级块直取依据）。"""

    alias: str
    zh_name: str
    en_name: str | None
    school: str | None
    target_rel_path: str
    anchor: str | None
    doc_id: str

    @property
    def target_key(self) -> tuple[str, str]:
        """归一目标键（``rel_path + anchor``）：中英文问法归一到**同一目标**的判据。"""
        return (self.target_rel_path, self.anchor or "")


def doc_id_for_rel_path(corpus_version: str, rel_path: str) -> str:
    """doc_id 口径（与 D3-R2/R3 单点一致）：``sha1(corpus_version + "\\n" + rel_path)``。

    实现内联在此以避免 core/console → core/ingest 的跨模块依赖；口径与
    :func:`app.core.ingest.pipeline.doc_id_for` 逐字节一致（测试锁死）。
    """
    return hashlib.sha1(f"{corpus_version}\n{rel_path}".encode("utf-8")).hexdigest()


def query_tokens(query: str) -> tuple[str, ...]:
    """query 的 jieba 分词词（与 FTS 通道同源），过滤掉长度 < :data:`MIN_ALIAS_LEN` 的词。"""
    tokenized = tokenize_for_fts(query)
    return tuple(
        token for token in tokenized.split(" ") if len(token) >= MIN_ALIAS_LEN
    )


def _contains(haystack: str, needle: str) -> bool:
    """大小写不敏感包含判断（中文无大小写，英文别名需要）。"""
    return needle.casefold() in haystack.casefold()


def _direct_match_length(row: AliasRow, query: str) -> int:
    """**主规则**匹配长度（0 = 未命中）：alias 的中文名 / 英文名出现在 query 中。"""
    best = 0
    for name in (row.zh_name, row.en_name):
        if not name or len(name) < MIN_ALIAS_LEN:
            continue
        if _contains(query, name):
            best = max(best, len(name))
    return best


def _stem_match_length(row: AliasRow, tokens: tuple[str, ...]) -> int:
    """**次规则**匹配长度（0 = 未命中）：query 词是别名中文名的前缀（词干补全）。"""
    best = 0
    for token in tokens:
        if row.zh_name.startswith(token) and len(row.zh_name) - len(token) <= MAX_STEM_EXTRA:
            best = max(best, len(token))
    return best


def rank_alias_rows(
    query: str, rows: list[AliasRow] | tuple[AliasRow, ...], *, limit: int = MAX_ENTITIES
) -> list[AliasRow]:
    """**纯函数**：按模块 docstring 的匹配 / 排序口径排出别名行（⛔ 不碰 DB）。

    Args:
        query: 主持人输入（原样）。
        rows: ``alias_table`` 全量行。
        limit: 最多返回条数（按目标去重后计数）。

    Returns:
        命中行列表（已按目标去重、按优先级降序）。
    """
    normalized = query.strip()
    if len(normalized) < MIN_ALIAS_LEN:
        return []
    tokens = query_tokens(normalized)
    scored: list[tuple[int, AliasRow]] = []
    for row in rows:
        length = _direct_match_length(row, normalized)
        if length >= MIN_ALIAS_LEN:
            scored.append((length, row))
    if not scored:
        # 次规则（词干补全）**只在主规则全局零命中时启用**：避免精确问法被邻近词条稀释
        for row in rows:
            length = _stem_match_length(row, tokens)
            if length >= MIN_ALIAS_LEN:
                scored.append((length, row))
    scored.sort(key=lambda item: (-item[0], len(item[1].zh_name), item[1].id))

    picked: list[AliasRow] = []
    seen: set[tuple[str, str]] = set()
    for _length, row in scored:
        key = (row.target_rel_path, row.anchor or "")
        if key in seen:
            continue
        seen.add(key)
        picked.append(row)
        if len(picked) >= limit:
            break
    return picked


def _has_alias_asset(conn: sqlite3.Connection) -> bool:
    """库内是否具备别名归一所需的两张表（``alias_table`` + ``corpus_meta``）。"""
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE name IN (?, ?)",
        (ALIAS_TABLE, CORPUS_META_TABLE),
    ).fetchall()
    return len(rows) == 2


def _load_alias_rows(conn: sqlite3.Connection) -> list[AliasRow]:
    """载入全量别名行（5002 行量级，一次性读入内存做匹配）。"""
    rows = conn.execute(
        f"SELECT id, zh_name, en_name, school, source_book, target_rel_path, anchor"
        f" FROM {ALIAS_TABLE} ORDER BY id"
    ).fetchall()
    return [
        AliasRow(
            id=int(row["id"]),
            zh_name=str(row["zh_name"]),
            en_name=row["en_name"],
            school=row["school"],
            source_book=row["source_book"],
            target_rel_path=str(row["target_rel_path"]),
            anchor=row["anchor"],
        )
        for row in rows
    ]


_ALIAS_CATALOGUES: ContextVar[dict[str, tuple[str, list[AliasRow]] | None] | None] = ContextVar(
    "console_alias_catalogues", default=None,
)


@contextmanager
def reuse_alias_catalogues() -> Iterator[None]:
    """同一检索计划的子问题共用别名表快照。"""
    token = _ALIAS_CATALOGUES.set({})
    try:
        yield
    finally:
        _ALIAS_CATALOGUES.reset(token)


def _alias_catalogue(db_kind: str) -> tuple[str, list[AliasRow]] | None:
    with db_connect(db_kind) as conn:
        if not _has_alias_asset(conn):
            return None
        version = get_corpus_meta(conn).get("corpus_version")
        if not version:
            return None
        return version, _load_alias_rows(conn)


def resolve_entities(
    query: str,
    *,
    db_kind: str = DB_KIND_GLOBAL_CORPUS,
    limit: int = MAX_ENTITIES,
) -> list[EntityMatch]:
    """查询 → 实体归一（``alias_table`` 子串匹配 → 目标 rel_path + 锚点 + doc_id）。

    Raises:
        sqlite3.Error: 库打不开 / 读失败（调用方按资产错误显式处理）。
    """
    catalogues = _ALIAS_CATALOGUES.get()
    if catalogues is None:
        catalogue = _alias_catalogue(db_kind)
    else:
        if db_kind not in catalogues:
            catalogues[db_kind] = _alias_catalogue(db_kind)
        catalogue = catalogues[db_kind]
    if catalogue is None:
        return []
    corpus_version, rows = catalogue

    return [
        EntityMatch(
            alias=row.zh_name if _contains(query, row.zh_name) else (row.en_name or row.zh_name),
            zh_name=row.zh_name,
            en_name=row.en_name,
            school=row.school,
            target_rel_path=row.target_rel_path,
            anchor=row.anchor,
            doc_id=doc_id_for_rel_path(corpus_version, row.target_rel_path),
        )
        for row in rank_alias_rows(query, rows, limit=limit)
    ]


def _chunk_meta_heading(meta: object) -> str:
    """解析 ``chunks.meta`` JSON 取标题路径；缺失 / 非法 JSON → 空串（⛔ 不抛）。"""
    if not isinstance(meta, str) or not meta.strip():
        return ""
    try:
        parsed = json.loads(meta)
    except ValueError:
        return ""
    if not isinstance(parsed, dict):
        return ""
    heading = parsed.get(_META_HEADING_PATH)
    return heading if isinstance(heading, str) else ""


def _block_rank(content: str, heading_path: str, entity: EntityMatch) -> int:
    """块的锚点匹配优先级（≤0 = 不匹配；越小越优）。"""
    names = [entity.zh_name]
    if entity.en_name:
        names.append(entity.en_name)
    for name in names:
        if name and heading_path and _contains(heading_path, name):
            return _BLOCK_RANK_HEADING
    for name in names:
        if name and content.startswith(name):
            return _BLOCK_RANK_HEAD
    for name in names:
        if name and _contains(content, name):
            return _BLOCK_RANK_BODY
    return -1


def _fetch_block(conn: sqlite3.Connection, entity: EntityMatch) -> SearchHit | None:
    """取该实体目标 doc 的块：**含锚点标题的块优先**，否则退该 doc 序号最小的块。

    退路是「目标页整体」语义（目标 doc 存在但块标题未带词条名，例如聚合页切块口径
    与锚点不一致）——仍以该 doc 的块作答，⛔ 不返回别的 doc。
    """
    doc_row = conn.execute(
        "SELECT title_path FROM documents WHERE doc_id = ?", (entity.doc_id,)
    ).fetchone()
    if doc_row is None:
        return None
    chunk_rows = conn.execute(
        "SELECT id, ordinal, content, meta FROM chunks WHERE doc_id = ? ORDER BY ordinal",
        (entity.doc_id,),
    ).fetchall()
    if not chunk_rows:
        return None

    best_rank = -1
    chosen = chunk_rows[0]
    best_heading = ""
    for row in chunk_rows:
        content = str(row["content"])
        heading = _chunk_meta_heading(row["meta"])
        rank = _block_rank(content, heading, entity)
        if rank > best_rank:
            best_rank = rank
            chosen = row
            best_heading = heading
        if best_rank == _BLOCK_RANK_HEADING:
            break  # 最优命中，首个（序号最小）即取
    title_path = best_heading or (
        str(doc_row["title_path"]) if doc_row["title_path"] is not None else None
    )
    return SearchHit(
        chunk_id=int(chosen["id"]),
        doc_id=entity.doc_id,
        ordinal=int(chosen["ordinal"]),
        content=str(chosen["content"]),
        title_path=title_path,
        score=ALIAS_CHANNEL_SCORE,
        channels=frozenset({ALIAS_CHANNEL}),
    )


def alias_channel_hits(
    entities: "list[EntityMatch] | tuple[EntityMatch, ...]",
    *,
    db_kind: str = DB_KIND_GLOBAL_CORPUS,
) -> list[SearchHit]:
    """把归一实体转成 alias 通道命中块（每实体至多一块，顺序 = 实体优先级）。

    目标 doc 在向量库里查无（语料资产不一致）→ **显式跳过并记 logger.warning**：
    这是数据层异常留痕，⛔ 不阻断混合检索、⛔ 不向用户抛错。
    """
    if not entities:
        return []
    hits: list[SearchHit] = []
    with db_connect(db_kind) as conn:
        for entity in entities:
            block = _fetch_block(conn, entity)
            if block is None:
                _LOGGER.warning(
                    "alias 目标块缺失（语料资产不一致）：docId=%s relPath=%s",
                    entity.doc_id,
                    entity.target_rel_path,
                )
                continue
            hits.append(block)
    return hits


__all__ = [
    "ALIAS_CHANNEL",
    "ALIAS_CHANNEL_SCORE",
    "MAX_ENTITIES",
    "MAX_STEM_EXTRA",
    "MIN_ALIAS_LEN",
    "AliasRow",
    "EntityMatch",
    "alias_channel_hits",
    "doc_id_for_rel_path",
    "query_tokens",
    "rank_alias_rows",
    "resolve_entities",
]
