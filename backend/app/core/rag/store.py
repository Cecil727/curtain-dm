"""
RAG 三表联动入库原语（RAG 技术方案 §2/§3 / kb-spec §五，排期 D3-R1）。

数据流：干净文本 → :func:`app.core.rag.chunking.chunk_text` 切块 →
:func:`app.core.rag.embedding.embed_documents` 批量嵌入 → 同一事务写入三表：

- ``documents``（doc_id 主键 / title_path / text_len / 整页原文 / meta JSON）
  ——small-to-big 组装与 doc_id 幂等判重的依据（RAG 方案 §2 三表之外的 doc 级表，
  对应 kb-spec §四 doc 级元数据口径）；
- ``chunks``（id / doc_id / ordinal / content / meta JSON / created_at）；
- ``vec_index``（vec0 虚表，dim=``EMBEDDING_DIM``，经 :func:`app.db.ensure_vector_table`）；
- ``fts_index``（FTS5 虚表，jieba 预分词，经 :func:`app.db.ensure_fts_table`）。

**rowid 对齐不变量**（申报）：``chunks.id``、``vec_index.rowid``、``fts_index.rowid``
三者一致。保证方式 = 唯一写入路径（本函数逐块「先 chunks 后 vec/fts」追加）+
幂等语义为**跳过**（除 purge_documents 外永不删除，不做重建），追加 rowid 不复用。
检索层据此把 KNN / FTS 的 rowid 直接回联 chunks。

幂等语义（申报，二选一已拍板为**跳过**）：``doc_id`` 已存在时整篇跳过、返回
``skipped=True``。内容变更必须换 doc_id——R2 corpus 口径 doc_id =
sha1(corpus_version + rel_path)，版本 / 路径变化天然产生新 doc_id；
``ingest_jobs`` 断点续传状态表留 R2，本层的 doc_id 判重即其接入点。

分批提交（复盘 S2 修正）：**commit 点只落在文档边界**——单篇文档的全部块写完才
``conn.commit()``；``commit_every``（默认 100）语义降级为「累计 ≥N 块**且**到达文档
边界」时才提交（跨阈值文档整体一起提交）。任何时刻磁盘上都不存在「半截已提交
文档」：中途崩溃 → 该文档整体回滚（``db_connect`` 异常回滚未提交事务），下次重投
由 ``_doc_exists`` 幂等判重兜住并整篇重新入库。

库作用域：``db_kind`` + ``profile`` / ``name`` 参数化（全局库 / 模组库 / NPC 库同形
复用）；连接只经 :func:`app.db.db_connect`，⛔ 不裸 sqlite3.connect、⛔ 不自拼路径。
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import struct
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from app.core.rag.chunking import DEFAULT_CHUNK_SIZE, DEFAULT_OVERLAP, Chunk, chunk_text
from app.core.rag import embedding
from app.core.rag.embedding import EMBEDDING_DIM, embed_documents
from app.db import (
    DB_KIND_MODULE_KB,
    db_connect,
    ensure_fts_table,
    ensure_vector_table,
    insert_fts,
    insert_vectors,
    resolve_db_path,
)
from app.db.vectors import VECTOR_COLUMN

#: 表名单点定义（三表 + doc 级表）
DOCS_TABLE: Final[str] = "documents"
CHUNKS_TABLE: Final[str] = "chunks"
VEC_TABLE: Final[str] = "vec_index"
FTS_TABLE: Final[str] = "fts_index"

#: 默认分批提交粒度（块）
DEFAULT_COMMIT_EVERY: Final[int] = 100
_PARSE_KEY = "json_extract(meta, '$.parse_key')"
_VECTOR_KEY = "json_extract(meta, '$.embedding_key')"
_LOGGER = logging.getLogger(f"uvicorn.error.{__name__}")


@dataclass(frozen=True, slots=True)
class DocumentInput:
    """一篇待入库文档（干净 UTF-8 文本；doc 级元数据见 kb-spec §四）。"""

    doc_id: str
    text: str
    title_path: str | None = None
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class IngestResult:
    """单篇入库结果（``skipped=True`` 表示 doc_id 幂等跳过）。"""

    doc_id: str
    chunk_count: int
    skipped: bool


def _ensure_tables(conn: sqlite3.Connection) -> None:
    """建 doc 级表 + chunks 表（vec / fts 虚表经 db 层 helper，维度恒引常量）。"""
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {DOCS_TABLE} (
            doc_id     TEXT PRIMARY KEY,
            title_path TEXT,
            text_len   INTEGER NOT NULL,
            content    TEXT NOT NULL,
            meta       TEXT,
            created_at INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {CHUNKS_TABLE} (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id     TEXT NOT NULL,
            ordinal    INTEGER NOT NULL,
            content    TEXT NOT NULL,
            meta       TEXT,
            created_at INTEGER NOT NULL
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{CHUNKS_TABLE}_doc "
        f"ON {CHUNKS_TABLE}(doc_id, ordinal)"
    )
    ensure_vector_table(conn, VEC_TABLE, EMBEDDING_DIM)
    ensure_fts_table(conn, FTS_TABLE)


def _doc_exists(conn: sqlite3.Connection, doc_id: str) -> int | None:
    """doc_id 幂等判重：已存在返回其块数，否则返回 None。"""
    row = conn.execute(
        f"SELECT COUNT(*) FROM {CHUNKS_TABLE} WHERE doc_id = ?", (doc_id,)
    ).fetchone()
    doc_row = conn.execute(
        f"SELECT 1 FROM {DOCS_TABLE} WHERE doc_id = ?", (doc_id,)
    ).fetchone()
    if doc_row is None:
        return None
    return int(row[0])


def _embedding_text(chunk: Chunk) -> str:
    """embedding 文本 = 标题路径 + 换行 + 正文（kb-spec §四存储口径）。"""
    if chunk.title_path:
        return f"{chunk.title_path}\n{chunk.content}"
    return chunk.content


def find_module_document(profile: str, doc_id: str, legacy_ids: tuple[str, ...],
                         parse_key: str) -> IngestResult | DocumentInput | None:
    """查已入库文件，或复用同档案内同字节、同解析器版本的正文。"""
    if not resolve_db_path(DB_KIND_MODULE_KB, profile=profile).is_file():
        return None
    with db_connect(DB_KIND_MODULE_KB, profile=profile) as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (DOCS_TABLE,)).fetchone() is None:
            return None
        for candidate_id in dict.fromkeys((doc_id, *legacy_ids)):
            count = _doc_exists(conn, candidate_id)
            if count is not None:
                return IngestResult(candidate_id, count, skipped=True)
        row = conn.execute(
            f"SELECT doc_id, content, meta FROM {DOCS_TABLE} WHERE {_PARSE_KEY} = ? LIMIT 1", (parse_key,),
        ).fetchone()
        if row is None:
            return None
        return DocumentInput(row["doc_id"], row["content"], meta=json.loads(row["meta"]))


def _reuse_module_vectors(conn: sqlite3.Connection, texts: list[str]) -> tuple[list[Sequence[float]], list[str], int]:
    keys = [hashlib.sha256(f"{embedding.DOCUMENT_EMBEDDING_REVISION}\0{text}".encode()).hexdigest() for text in texts]
    missing = dict(zip(keys, texts, strict=True))
    vectors: dict[str, Sequence[float]] = {}
    unique = list(missing)
    for start in range(0, len(unique), 500):
        batch = unique[start:start + 500]
        placeholders = ",".join("?" for _ in batch)
        rows = conn.execute(
            f"SELECT {_VECTOR_KEY}, MIN(id) FROM {CHUNKS_TABLE} "
            f"WHERE {_VECTOR_KEY} IN ({placeholders}) GROUP BY {_VECTOR_KEY}", batch,
        ).fetchall()
        for key, rowid in rows:
            vector_row = conn.execute(f"SELECT {VECTOR_COLUMN} FROM {VEC_TABLE} WHERE rowid=?", (rowid,)).fetchone()
            if vector_row is not None:
                vectors[key] = struct.unpack(f"<{EMBEDDING_DIM}f", vector_row[0])
                del missing[key]
    computed = embed_documents(list(missing.values())) if missing else []
    vectors.update(zip(missing, computed, strict=True))
    return [vectors[key] for key in keys], keys, len(texts) - len(missing)


def register_documents(
    documents: Iterable[DocumentInput],
    *,
    db_kind: str,
    profile: str | None = None,
    name: str | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
    commit_every: int = DEFAULT_COMMIT_EVERY,
) -> list[IngestResult]:
    """批量入库：切块 → 嵌入 → 三表联动写入（doc_id 幂等跳过，分批 commit）。

    除 :func:`purge_documents` 外永不删除；删除后追加仍遵守 rowid 对齐不变量。

    Args:
        documents: 待入库文档（干净 UTF-8 文本，空白文本视为空壳拒绝）。
        db_kind: :data:`app.db.DB_KINDS` 之一（单库作用域）。
        profile / name: 档案名 / NPC 名（``module_kb`` / ``npc_memory`` 按 db 层规则）。
        chunk_size / overlap: 切块参数（定案默认值见 chunking）。
        commit_every: 文档边界提交的累计块阈值（默认 100）：某篇文档全部块写完后
            累计块数 ≥ 此值才提交（复盘 S2：commit 点只落在文档边界）。

    Returns:
        每篇一个 :class:`IngestResult`（含幂等跳过标记）。

    Raises:
        ValueError: 文档 ``doc_id`` 为空或正文为空白（空壳过滤，kb-spec §六.2）。
    """
    inputs = list(documents)
    for doc in inputs:
        if not isinstance(doc.doc_id, str) or not doc.doc_id.strip():
            raise ValueError("doc_id 不能为空")
        if not isinstance(doc.text, str) or not doc.text.strip():
            raise ValueError(f"文档正文为空白（空壳不入库）：doc_id={doc.doc_id!r}")

    results: list[IngestResult] = []
    with db_connect(db_kind, profile=profile, name=name) as conn:
        _ensure_tables(conn)
        module_index = db_kind == DB_KIND_MODULE_KB
        if module_index:
            conn.execute(f"CREATE INDEX IF NOT EXISTS idx_module_parse_key ON {DOCS_TABLE}({_PARSE_KEY}) WHERE {_PARSE_KEY} IS NOT NULL")
            conn.execute(f"CREATE INDEX IF NOT EXISTS idx_module_embedding_key ON {CHUNKS_TABLE}({_VECTOR_KEY}) WHERE {_VECTOR_KEY} IS NOT NULL")
        pending = 0
        for doc in inputs:
            existing = _doc_exists(conn, doc.doc_id)
            if existing is not None:
                results.append(
                    IngestResult(doc_id=doc.doc_id, chunk_count=existing, skipped=True)
                )
                continue

            started = time.perf_counter()
            chunks = chunk_text(
                doc.text, chunk_size=chunk_size, overlap=overlap, title_path=doc.title_path
            )
            texts = [_embedding_text(chunk) for chunk in chunks]
            chunked_at = time.perf_counter()
            if module_index:
                vectors, keys, reused = _reuse_module_vectors(conn, texts)
            else:
                vectors, keys, reused = embed_documents(texts), [None] * len(chunks), 0
            embedded_at = time.perf_counter()
            now = int(time.time())

            conn.execute(
                f"INSERT INTO {DOCS_TABLE}(doc_id, title_path, text_len, content, meta, created_at) "
                f"VALUES (?, ?, ?, ?, ?, ?)",
                (
                    doc.doc_id,
                    doc.title_path,
                    len(doc.text.strip()),
                    doc.text.strip(),
                    json.dumps(doc.meta, ensure_ascii=False) if doc.meta else None,
                    now,
                ),
            )
            for chunk, vector, key, text in zip(chunks, vectors, keys, texts, strict=True):
                meta = {"doc_id": doc.doc_id, **chunk.meta}
                if key is not None:
                    meta["embedding_key"] = key
                cursor = conn.execute(
                    f"INSERT INTO {CHUNKS_TABLE}(doc_id, ordinal, content, meta, created_at) "
                    f"VALUES (?, ?, ?, ?, ?)",
                    (
                        doc.doc_id,
                        chunk.ordinal,
                        chunk.content,
                        json.dumps(meta, ensure_ascii=False),
                        now,
                    ),
                )
                chunk_id = int(cursor.lastrowid)
                # rowid 对齐不变量：chunks.id == vec_index.rowid == fts_index.rowid
                # （复盘 S8：把不变量变成可执行契约——vec 侧 rowid 不一致当场炸；
                # 异常经 db_connect 整库回滚，不留半截数据）
                vec_rowids = insert_vectors(conn, VEC_TABLE, [vector])
                if vec_rowids != [chunk_id]:
                    raise RuntimeError(
                        f"rowid 对齐不变量被破坏：chunks.id={chunk_id} 但 "
                        f"{VEC_TABLE}.rowid={vec_rowids}"
                    )
                insert_fts(conn, FTS_TABLE, [(chunk_id, text)])
                pending += 1
            # 复盘 S2：commit 点只落在文档边界——循环内零提交，整篇写完后才判阈值
            # （中途崩溃 → 该文档全部块随事务回滚，磁盘上永无「半截已提交文档」）。
            if module_index:
                _LOGGER.info("模组索引：chunk_ms=%.0f vector_ms=%.0f write_ms=%.0f reused_vectors=%s total_vectors=%s",
                             (chunked_at - started) * 1000, (embedded_at - chunked_at) * 1000,
                             (time.perf_counter() - embedded_at) * 1000, reused, len(chunks))
            if pending >= commit_every:
                commit_started = time.perf_counter()
                conn.commit()
                pending = 0
                if module_index:
                    _LOGGER.info("模组索引提交：elapsed_ms=%.0f", (time.perf_counter() - commit_started) * 1000)
            results.append(
                IngestResult(doc_id=doc.doc_id, chunk_count=len(chunks), skipped=False)
            )
        if module_index and pending:
            commit_started = time.perf_counter()
            conn.commit()
            _LOGGER.info("模组索引提交：elapsed_ms=%.0f", (time.perf_counter() - commit_started) * 1000)
    return results


def purge_documents(
    doc_ids: Sequence[str], *, db_kind: str, profile: str | None = None, name: str | None = None
) -> int:
    """按 doc_id 整篇删除（documents + chunks + vec_index + fts_index 四表，单事务）。

    D7R0.5 包B B1c：模组重投喂的旧版本清理唯一原语。每 doc 先取 chunk id，
    依次删除 vec / fts / chunks / documents；同事务删净，不留孤儿 vec / fts 行。
    空序列为合法 no-op 返回 0；返回实际删除的 documents 行数，不存在的 id 静默不计。
    """
    if not doc_ids:
        return 0
    deleted = 0
    with db_connect(db_kind, profile=profile, name=name) as conn:
        for doc_id in doc_ids:
            chunk_ids = [int(row[0]) for row in conn.execute(
                f"SELECT id FROM {CHUNKS_TABLE} WHERE doc_id = ?", (doc_id,)
            ).fetchall()]
            if chunk_ids:
                placeholders = ", ".join("?" for _ in chunk_ids)
                conn.execute(f"DELETE FROM {VEC_TABLE} WHERE rowid IN ({placeholders})", chunk_ids)
                conn.execute(f"DELETE FROM {FTS_TABLE} WHERE rowid IN ({placeholders})", chunk_ids)
            conn.execute(f"DELETE FROM {CHUNKS_TABLE} WHERE doc_id = ?", (doc_id,))
            deleted += conn.execute(
                f"DELETE FROM {DOCS_TABLE} WHERE doc_id = ?", (doc_id,)
            ).rowcount
    return deleted


def list_module_chunks(profile: str, module_id: str) -> list[tuple[str | None, str]]:
    """只读枚举模组全部块，按文档标题、文档 id、块序排列。"""
    with db_connect("module_kb", profile=profile) as conn:
        rows = conn.execute(
            f"SELECT d.title_path, c.content FROM {CHUNKS_TABLE} AS c "
            f"JOIN {DOCS_TABLE} AS d ON d.doc_id = c.doc_id "
            "WHERE json_extract(d.meta, '$.module_id') = ? "
            "ORDER BY d.title_path, c.doc_id, c.ordinal",
            (module_id,),
        ).fetchall()
    return [(row[0], row[1]) for row in rows]

__all__ = [
    "CHUNKS_TABLE",
    "DEFAULT_COMMIT_EVERY",
    "DOCS_TABLE",
    "FTS_TABLE",
    "VEC_TABLE",
    "DocumentInput",
    "IngestResult",
    "register_documents",
    "purge_documents",
    "list_module_chunks",
]
