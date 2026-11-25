"""
单库混合检索与 small-to-big 上下文组装（RAG 技术方案 §3 阶段二 / §5，排期 D3-R1）。

检索口径（拍板）：

- **混合双通道**：FTS5 BM25（jieba 预分词，:func:`app.db.fts_search`）∪
  sqlite-vec KNN（:func:`app.db.knn_query`，查询经 ``embed_query`` 内置前缀）；
- **合并去重 = RRF**（Reciprocal Rank Fusion，k=60）：两通道各自排名折算
  ``1/(60+rank)`` 累加，同 chunk 命中双通道自动加分且去重；⛔ 不做 reranker（V2）；
- **单库作用域**：``db_kind`` + ``profile`` / ``name`` 参数化；「全局 + 模组 + NPC
  三库分查、应用层合并」是 Day 4+ 口径——应用层对各库分别调用 :func:`search`，
  再按 ``score`` 归并（或再套一层 RRF）即可，本层接口形状已为此预留，
  ⛔ 本层不提供跨库查询（PRD F-03-7 不串台）；
- **small-to-big 组装**（:func:`build_context`）：doc 正文 ≤4000 字回传整页，
  >4000 字回传命中块 ± 邻块；每段带来源行（RAG 方案 §5 提示模板形态）。

空库口径（申报）：未建过索引的库（三表不存在）= 合法零命中，返回空列表——
这是「库还没入库任何文档」的显式语义，⛔ 不是对错误的静默回退；
连接 / 扩展 / 模型层的真实失败仍按各自通道炸出。
"""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Final

from app.core.rag.chunking import BIG_DOC_THRESHOLD
from app.core.rag.embedding import embed_query
from app.core.rag.store import CHUNKS_TABLE, DOCS_TABLE, FTS_TABLE, VEC_TABLE
from app.db import db_connect, fts_search, knn_query
from app.db.fts import tokenize_for_fts

#: RRF 融合常数（经验定值 60）
RRF_K: Final[int] = 60

#: 命中通道标识
CHANNEL_FTS: Final[str] = "fts"
CHANNEL_VEC: Final[str] = "vec"

#: 上下文头（:func:`build_context` 输出前缀；跨库拼接时用于避免重复头，D4R1）
CONTEXT_HEADER: Final[str] = "[背景知识]"

_QUERY_VECTORS: ContextVar[dict[str, list[float]] | None] = ContextVar(
    "rag_query_vectors", default=None,
)


@contextmanager
def reuse_query_vectors() -> Iterator[None]:
    """同一次多库检索复用查询向量，库、关键词和排名仍然分开处理。"""
    token = _QUERY_VECTORS.set({})
    try:
        yield
    finally:
        _QUERY_VECTORS.reset(token)


@dataclass(frozen=True, slots=True)
class SearchHit:
    """一条混合检索命中（``score`` 为 RRF 融合分，**越大越相关**）。"""

    chunk_id: int
    doc_id: str
    ordinal: int
    content: str
    title_path: str | None
    score: float
    channels: frozenset[str]


def _has_index_tables(conn: sqlite3.Connection) -> bool:
    """三表是否都已建立（未建索引的库 = 合法零命中，见模块 docstring）。"""
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE name IN (?, ?, ?)",
        (CHUNKS_TABLE, VEC_TABLE, FTS_TABLE),
    ).fetchall()
    return len(rows) == 3


def search(
    query: str,
    *,
    db_kind: str,
    profile: str | None = None,
    name: str | None = None,
    top_k: int = 8,
    fts_expansion: str | None = None,
    fts_query: str | None = None,
) -> list[SearchHit]:
    """单库混合检索：BM25 ∪ KNN，RRF 合并去重，按融合分降序返回至多 ``top_k`` 条。

    fts_expansion 非空且有可用 token 时追加 FTS 第二名单；向量只嵌入原查询。
    默认 None 保持双名单行为；三名单 RRF 累加，FTS 通道标记不变。
    fts_query 可单独指定关键词通道的文本，向量仍使用原查询。

    多库合并（Day 4 应用层）：对每个库分别调本函数，把各库返回的
    :class:`SearchHit` 列表按 ``score`` 归并即可（RRF 分跨库可比性差时可在
    应用层对每库结果先按名次再套一层 RRF）。

    Raises:
        ValueError: ``top_k`` 非正整数，或查询为空（``embed_query`` 拒绝）。
    """
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k <= 0:
        raise ValueError("top_k 必须是正整数")

    with db_connect(db_kind, profile=profile, name=name) as conn:
        if not _has_index_tables(conn):
            return []

        fts_hits = fts_search(conn, FTS_TABLE, query if fts_query is None else fts_query, top_k)
        expansion_hits = (
            fts_search(conn, FTS_TABLE, fts_expansion, top_k)
            if fts_expansion is not None and tokenize_for_fts(fts_expansion) else ()
        )
        vectors = _QUERY_VECTORS.get()
        if vectors is None:
            query_vector = embed_query(query)
        else:
            if query not in vectors:
                vectors[query] = embed_query(query)
            query_vector = vectors[query]
        vec_hits = knn_query(conn, VEC_TABLE, query_vector, top_k)

        scores: dict[int, float] = {}
        channels: dict[int, set[str]] = {}
        for rank, hit in enumerate(fts_hits, start=1):
            scores[hit.rowid] = scores.get(hit.rowid, 0.0) + 1.0 / (RRF_K + rank)
            channels.setdefault(hit.rowid, set()).add(CHANNEL_FTS)
        for rank, hit in enumerate(expansion_hits, start=1):
            scores[hit.rowid] = scores.get(hit.rowid, 0.0) + 1.0 / (RRF_K + rank)
            channels.setdefault(hit.rowid, set()).add(CHANNEL_FTS)
        for rank, hit in enumerate(vec_hits, start=1):
            scores[hit.rowid] = scores.get(hit.rowid, 0.0) + 1.0 / (RRF_K + rank)
            channels.setdefault(hit.rowid, set()).add(CHANNEL_VEC)
        if not scores:
            return []

        ranked_ids = sorted(scores, key=lambda cid: scores[cid], reverse=True)[:top_k]
        placeholders = ", ".join("?" for _ in ranked_ids)
        rows = conn.execute(
            f"SELECT c.id, c.doc_id, c.ordinal, c.content, " "COALESCE(json_extract(c.meta, '$.heading_path'), d.title_path) AS title_path "
            f"FROM {CHUNKS_TABLE} c JOIN {DOCS_TABLE} d ON d.doc_id = c.doc_id "
            f"WHERE c.id IN ({placeholders})",
            ranked_ids,
        ).fetchall()

    by_id = {int(row["id"]): row for row in rows}
    return [
        SearchHit(
            chunk_id=cid,
            doc_id=str(by_id[cid]["doc_id"]),
            ordinal=int(by_id[cid]["ordinal"]),
            content=str(by_id[cid]["content"]),
            title_path=by_id[cid]["title_path"],
            score=scores[cid],
            channels=frozenset(channels[cid]),
        )
        for cid in ranked_ids
        if cid in by_id
    ]


@dataclass(frozen=True, slots=True)
class FusedHit:
    """跨库 RRF 合并后的一条命中。

    Attributes:
        group_index: 该命中来自输入 ``groups`` 的第几个库（调用方据此回贴 scope）。
        hit: 原始单库命中（:class:`SearchHit`）。
        score: 跨库 RRF 融合分（``1/(RRF_K+rank)`` 累加；越大越相关）。
    """

    group_index: int
    hit: SearchHit
    score: float


def merge_ranked(
    groups: Sequence[Sequence[SearchHit]], *, top_k: int,
    weight_for: Callable[[int, SearchHit], float] | None = None
) -> list[FusedHit]:
    """**跨库 RRF 合并纯函数**（D4R1 拍板 #5；多库分查 + 应用层合并，F-03-7 不串台红线）。

    输入 = 各库**各自已排序**的命中列表（每库单查，见 :func:`search`），输出 = 按
    ``sum(1/(RRF_K + rank))`` 降序的融合结果。口径：

    - **rank-based**：只用各库内的名次，不用各库原始分（跨库分不可比）；
    - **去重键 = (库下标, chunk_id)**：不同库的 ``chunk_id`` 各自从 1 起，⛔ 不能跨库
      按 id 去重（否则两库首块会被误判为同一条命中）；
    - **单点常数**：复用本模块 :data:`RRF_K`（⛔ 不散落新数字）；
    - ⛔ 不做 reranker、⛔ 不查库、⛔ 不 ATTACH（纯函数，无 I/O）。

    Args:
        groups: 各库的命中列表（库内已按相关度降序；空列表合法 = 该库零命中）。
        top_k: 融合后保留条数（正整数）。
        weight_for: 正且有限的乘法权重；None 恒为 1.0。软优先保持低 tier 命中参与排序。

    Returns:
        至多 ``top_k`` 条 :class:`FusedHit`（按融合分降序）。

    Raises:
        ValueError: ``top_k`` 非正整数，或权重非正 / 非有限。
    """
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k <= 0:
        raise ValueError("top_k 必须是正整数")

    scores: dict[tuple[int, int], float] = {}
    lookup: dict[tuple[int, int], SearchHit] = {}
    for group_index, group in enumerate(groups):
        for rank, hit in enumerate(group, start=1):
            key = (group_index, hit.chunk_id)
            lookup[key] = hit
            weight = 1.0 if weight_for is None else weight_for(group_index, hit)
            if weight <= 0 or not math.isfinite(weight):
                raise ValueError("weight_for 必须返回正且有限的权重")
            scores[key] = scores.get(key, 0.0) + weight * 1.0 / (RRF_K + rank)
    if not scores:
        return []
    ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)[:top_k]
    return [
        FusedHit(group_index=group_index, hit=lookup[(group_index, chunk_id)], score=score)
        for (group_index, chunk_id), score in ordered
    ]


def build_context(
    hits: list[SearchHit],
    *,
    db_kind: str,
    profile: str | None = None,
    name: str | None = None,
) -> str:
    """small-to-big 组装 LLM 知识上下文（含来源行，RAG 方案 §5 模板形态）。

    - doc 正文 ≤4000 字：回传**整页**（保证词条完整性）；
    - doc 正文 >4000 字：回传命中块 ± 邻块（同 doc 多命中取序号最小/最大外扩一块）；
    - 同一 doc 只出一段（按命中最高分排序）。
    """
    if not hits:
        return ""

    best_by_doc: dict[str, SearchHit] = {}
    for hit in hits:
        current = best_by_doc.get(hit.doc_id)
        if current is None or hit.score > current.score:
            best_by_doc[hit.doc_id] = hit
    doc_ids = [hit.doc_id for hit in hits if best_by_doc[hit.doc_id] is hit]
    # 保持命中分降序
    ordered = sorted(doc_ids, key=lambda did: best_by_doc[did].score, reverse=True)

    segments: list[str] = []
    with db_connect(db_kind, profile=profile, name=name) as conn:
        for index, doc_id in enumerate(ordered, start=1):
            doc_row = conn.execute(
                f"SELECT title_path, text_len, content FROM {DOCS_TABLE} WHERE doc_id = ?",
                (doc_id,),
            ).fetchone()
            if doc_row is None:
                continue
            source = doc_row["title_path"] or doc_id
            if int(doc_row["text_len"]) <= BIG_DOC_THRESHOLD:
                body = str(doc_row["content"])
            else:
                ordinals = [h.ordinal for h in hits if h.doc_id == doc_id]
                low, high = max(0, min(ordinals) - 1), max(ordinals) + 1
                rows = conn.execute(
                    f"SELECT content FROM {CHUNKS_TABLE} "
                    f"WHERE doc_id = ? AND ordinal BETWEEN ? AND ? ORDER BY ordinal",
                    (doc_id, low, high),
                ).fetchall()
                body = "\n\n".join(str(row["content"]) for row in rows)
            segments.append(f"{index}.（来源：{source}）\n{body}")

    if not segments:
        return ""
    return f"{CONTEXT_HEADER}\n" + "\n\n".join(segments)


__all__ = [
    "CHANNEL_FTS",
    "CHANNEL_VEC",
    "CONTEXT_HEADER",
    "RRF_K",
    "FusedHit",
    "SearchHit",
    "build_context",
    "merge_ranked",
    "search",
]
