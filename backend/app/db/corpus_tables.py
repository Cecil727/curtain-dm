"""全局语料库结构化资产表与构建期元数据（kb-spec §五.3 / §六之二，排期 D3-R2）。

本模块是 ``corpus-global.db`` 中 RAG 三表（documents / chunks / vec_index /
fts_index，属 :mod:`app.core.rag.store`）之外的**结构化资产表**公共面：

- ``alias_table``：导航页链接文本解析出的别名索引（中文名 ↔ 英文名 ↔ 学派 ↔
  目标 rel_path + 锚点），Day 4 检索侧实体归一化的数据源；
- ``spell_meta``：万法大全 HTML 表格解析出的结构化法术属性（环级 / 学派 / 职业 /
  成分 / 来源书），结构化列举查询（「法师三环有哪些法术」）的数据源；
- ``nav_edges``：导航页 href 解析出的 doc→doc 跳转边（编者手工语义关联，V2
  agentic 导航的原料）；
- ``corpus_meta``：语料版本元数据（**构建期写入、运行时只读**，F-02-3 删除口径；
  F-02-2 版本信息展示的数据源）；
- ``ingest_jobs``：构建期断点续传状态（D3-R1 交接项）。跑批完成态全为 ``done``
  明确终态，作为构建审计留痕保留在产物库内（取舍已申报）。

⛔ 本模块只做 DDL 与最小读写 helper，不含解析 / 切块 / embedding 语义；连接一律
由调用方经 :func:`app.db.db_connect` 取得，本模块 ⛔ 不裸 sqlite3.connect。
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final

#: 表名单点定义
ALIAS_TABLE: Final[str] = "alias_table"
SPELL_META_TABLE: Final[str] = "spell_meta"
NAV_EDGES_TABLE: Final[str] = "nav_edges"
CORPUS_META_TABLE: Final[str] = "corpus_meta"
INGEST_JOBS_TABLE: Final[str] = "ingest_jobs"

#: ingest_jobs 状态取值（跑批正常收尾后应全部为 done 终态）
JOB_STATUS_DONE: Final[str] = "done"
JOB_STATUS_FAILED: Final[str] = "failed"

#: ingest_jobs 处理类别
JOB_KIND_VECTOR: Final[str] = "vector"
JOB_KIND_NAV: Final[str] = "nav"
JOB_KIND_HYBRID: Final[str] = "hybrid"
JOB_KIND_EMPTY: Final[str] = "empty"
JOB_KIND_DECODE_FAILED: Final[str] = "decode_failed"
JOB_KIND_FAILED: Final[str] = "failed"


@dataclass(frozen=True, slots=True)
class AliasEntry:
    """一条别名记录（导航页链接文本的结构化解析）。"""

    zh_name: str
    en_name: str | None
    school: str | None
    source_book: str | None
    target_rel_path: str
    anchor: str | None
    source_rel_path: str


@dataclass(frozen=True, slots=True)
class SpellMetaEntry:
    """一条结构化法术属性（万法大全表格行）。"""

    zh_name: str
    en_name: str | None
    level: str | None
    school: str | None
    classes: str | None
    casting_time: str | None
    component_verbal: bool
    component_somatic: bool
    component_material: bool
    ritual: bool
    concentration: bool
    source_book: str | None
    target_rel_path: str | None
    anchor: str | None
    source_rel_path: str


@dataclass(frozen=True, slots=True)
class NavEdgeEntry:
    """一条 doc→doc 跳转边（导航页 href 解析）。"""

    source_rel_path: str
    target_rel_path: str
    anchor: str | None
    link_text: str | None
    reachable: bool


@dataclass(frozen=True, slots=True)
class IngestJobEntry:
    """一条断点续传状态记录（一文件一行，job_id + doc_id 主键）。"""

    job_id: str
    doc_id: str
    rel_path: str
    kind: str
    status: str
    chunk_count: int
    detail: str | None


def ensure_corpus_asset_tables(conn: sqlite3.Connection) -> None:
    """按需创建五张结构化资产 / 元数据表（重复调用幂等）。"""
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {ALIAS_TABLE} (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            zh_name         TEXT NOT NULL,
            en_name         TEXT,
            school          TEXT,
            source_book     TEXT,
            target_rel_path TEXT NOT NULL,
            anchor          TEXT,
            source_rel_path TEXT NOT NULL
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{ALIAS_TABLE}_zh ON {ALIAS_TABLE}(zh_name)"
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{ALIAS_TABLE}_en ON {ALIAS_TABLE}(en_name)"
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {SPELL_META_TABLE} (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            zh_name           TEXT NOT NULL,
            en_name           TEXT,
            level             TEXT,
            school            TEXT,
            classes           TEXT,
            casting_time      TEXT,
            component_verbal  INTEGER NOT NULL DEFAULT 0,
            component_somatic INTEGER NOT NULL DEFAULT 0,
            component_material INTEGER NOT NULL DEFAULT 0,
            ritual            INTEGER NOT NULL DEFAULT 0,
            concentration     INTEGER NOT NULL DEFAULT 0,
            source_book       TEXT,
            target_rel_path   TEXT,
            anchor            TEXT,
            source_rel_path   TEXT NOT NULL
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{SPELL_META_TABLE}_zh "
        f"ON {SPELL_META_TABLE}(zh_name)"
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{SPELL_META_TABLE}_level "
        f"ON {SPELL_META_TABLE}(level, school)"
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {NAV_EDGES_TABLE} (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            source_rel_path TEXT NOT NULL,
            target_rel_path TEXT NOT NULL,
            anchor          TEXT,
            link_text       TEXT,
            reachable       INTEGER NOT NULL DEFAULT 1
        )
        """
    )
    conn.execute(
        f"CREATE INDEX IF NOT EXISTS idx_{NAV_EDGES_TABLE}_src "
        f"ON {NAV_EDGES_TABLE}(source_rel_path)"
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {CORPUS_META_TABLE} (
            key   TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {INGEST_JOBS_TABLE} (
            job_id      TEXT NOT NULL,
            doc_id      TEXT NOT NULL,
            rel_path    TEXT NOT NULL,
            kind        TEXT NOT NULL,
            status      TEXT NOT NULL,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            detail      TEXT,
            updated_at  INTEGER NOT NULL,
            PRIMARY KEY (job_id, doc_id)
        )
        """
    )


def insert_aliases(conn: sqlite3.Connection, entries: Sequence[AliasEntry]) -> int:
    """写入若干别名记录，返回写入行数。空序列是合法 no-op。"""
    for entry in entries:
        if not entry.zh_name.strip() or not entry.target_rel_path.strip():
            raise ValueError("别名记录的中文名与目标路径不能为空")
    conn.executemany(
        f"INSERT INTO {ALIAS_TABLE}"
        f"(zh_name, en_name, school, source_book, target_rel_path, anchor, source_rel_path)"
        f" VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (
                e.zh_name,
                e.en_name,
                e.school,
                e.source_book,
                e.target_rel_path,
                e.anchor,
                e.source_rel_path,
            )
            for e in entries
        ],
    )
    return len(entries)


def set_corpus_meta(conn: sqlite3.Connection, values: Mapping[str, str]) -> None:
    """写入语料版本元数据（key 级覆盖 upsert；构建期唯一写入口）。"""
    for key, value in values.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("corpus_meta 的键不能为空")
        conn.execute(
            f"INSERT INTO {CORPUS_META_TABLE}(key, value) VALUES (?, ?) "
            f"ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )


def get_corpus_meta(conn: sqlite3.Connection) -> dict[str, str]:
    """读取全部语料版本元数据（运行时只读侧的唯一取数口）。"""
    rows = conn.execute(f"SELECT key, value FROM {CORPUS_META_TABLE}").fetchall()
    return {str(row[0]): str(row[1]) for row in rows}


def upsert_ingest_job(conn: sqlite3.Connection, entry: IngestJobEntry) -> None:
    """写入 / 更新一条断点续传状态（job_id + doc_id 主键冲突即覆盖）。"""
    conn.execute(
        f"INSERT INTO {INGEST_JOBS_TABLE}"
        f"(job_id, doc_id, rel_path, kind, status, chunk_count, detail, updated_at)"
        f" VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
        f"ON CONFLICT(job_id, doc_id) DO UPDATE SET"
        f" rel_path = excluded.rel_path, kind = excluded.kind,"
        f" status = excluded.status, chunk_count = excluded.chunk_count,"
        f" detail = excluded.detail, updated_at = excluded.updated_at",
        (
            entry.job_id,
            entry.doc_id,
            entry.rel_path,
            entry.kind,
            entry.status,
            entry.chunk_count,
            entry.detail,
            int(time.time()),
        ),
    )


def load_ingest_jobs(conn: sqlite3.Connection, job_id: str) -> dict[str, IngestJobEntry]:
    """载入某构建任务的全部状态记录（``doc_id → 记录``），断点判重的数据源。"""
    rows = conn.execute(
        f"SELECT job_id, doc_id, rel_path, kind, status, chunk_count, detail"
        f" FROM {INGEST_JOBS_TABLE} WHERE job_id = ?",
        (job_id,),
    ).fetchall()
    return {
        str(row[1]): IngestJobEntry(
            job_id=str(row[0]),
            doc_id=str(row[1]),
            rel_path=str(row[2]),
            kind=str(row[3]),
            status=str(row[4]),
            chunk_count=int(row[5]),
            detail=row[6],
        )
        for row in rows
    }


def insert_spell_meta(conn: sqlite3.Connection, entries: Sequence[SpellMetaEntry]) -> int:
    """写入若干结构化法术属性，返回写入行数。空序列是合法 no-op。"""
    for entry in entries:
        if not entry.zh_name.strip():
            raise ValueError("法术属性记录的中文名不能为空")
    conn.executemany(
        f"INSERT INTO {SPELL_META_TABLE}"
        f"(zh_name, en_name, level, school, classes, casting_time,"
        f" component_verbal, component_somatic, component_material,"
        f" ritual, concentration, source_book, target_rel_path, anchor, source_rel_path)"
        f" VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                e.zh_name,
                e.en_name,
                e.level,
                e.school,
                e.classes,
                e.casting_time,
                int(e.component_verbal),
                int(e.component_somatic),
                int(e.component_material),
                int(e.ritual),
                int(e.concentration),
                e.source_book,
                e.target_rel_path,
                e.anchor,
                e.source_rel_path,
            )
            for e in entries
        ],
    )
    return len(entries)


def insert_nav_edges(conn: sqlite3.Connection, entries: Sequence[NavEdgeEntry]) -> int:
    """写入若干跳转边，返回写入行数。空序列是合法 no-op。"""
    for entry in entries:
        if not entry.source_rel_path.strip() or not entry.target_rel_path.strip():
            raise ValueError("跳转边的源与目标路径不能为空")
    conn.executemany(
        f"INSERT INTO {NAV_EDGES_TABLE}"
        f"(source_rel_path, target_rel_path, anchor, link_text, reachable)"
        f" VALUES (?, ?, ?, ?, ?)",
        [
            (
                e.source_rel_path,
                e.target_rel_path,
                e.anchor,
                e.link_text,
                int(e.reachable),
            )
            for e in entries
        ],
    )
    return len(entries)


__all__ = [
    "ALIAS_TABLE",
    "CORPUS_META_TABLE",
    "INGEST_JOBS_TABLE",
    "JOB_KIND_DECODE_FAILED",
    "JOB_KIND_EMPTY",
    "JOB_KIND_FAILED",
    "JOB_KIND_HYBRID",
    "JOB_KIND_NAV",
    "JOB_KIND_VECTOR",
    "JOB_STATUS_DONE",
    "JOB_STATUS_FAILED",
    "NAV_EDGES_TABLE",
    "SPELL_META_TABLE",
    "AliasEntry",
    "IngestJobEntry",
    "NavEdgeEntry",
    "SpellMetaEntry",
    "ensure_corpus_asset_tables",
    "get_corpus_meta",
    "insert_aliases",
    "insert_nav_edges",
    "insert_spell_meta",
    "load_ingest_jobs",
    "set_corpus_meta",
    "upsert_ingest_job",
]
