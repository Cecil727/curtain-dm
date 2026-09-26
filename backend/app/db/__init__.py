"""SQLite 业务库与 sqlite-vec 向量库访问层（架构文档 §三 / §4.3，排期 D2-R4）。

本包是用户数据目录下全部 SQLite 库的**唯一公共访问层**：

- 业务库、全局不全书库、曲库、模组知识库与 NPC 记忆点库均**一库一文件**；
- 路径解析只经 :mod:`app.core.config`，本层不自行拼接 ``save/`` 路径；
- 物理隔离由不同文件天然保证，并额外拒绝 SQLite ``ATTACH`` / ``DETACH``，⛔ 不提供
  跨库 JOIN / ATTACH 能力（PRD F-03-7：NPC 检索绝不串台）；
- 本层是纯 Python 公共层：⛔ 不 import fastapi、无 HTTP 状态码 / 错误码概念。

Day 2 起所有新功能必须经本包访问 SQLite；业务模块 ⛔ 不得在用户数据目录下直接
``sqlite3.connect``。向量扩展加载失败属于环境级致命错误，本层直接抛出带中文诊断的
``RuntimeError``，⛔ 不静默降级成普通 SQLite。

并发口径：访问层保持同步短连接；异步调用方使用 ``asyncio.to_thread`` 包裹数据库操作，
避免阻塞事件循环（详见 :mod:`app.db.connection`）。
"""

from app.db.bootstrap import business_lifespan
from app.db.connection import READONLY_URI_QUERY, build_readonly_uri, db_connect
from app.db.corpus_tables import (
    ALIAS_TABLE,
    CORPUS_META_TABLE,
    INGEST_JOBS_TABLE,
    JOB_KIND_DECODE_FAILED,
    JOB_KIND_EMPTY,
    JOB_KIND_FAILED,
    JOB_KIND_HYBRID,
    JOB_KIND_NAV,
    JOB_KIND_VECTOR,
    JOB_STATUS_DONE,
    JOB_STATUS_FAILED,
    NAV_EDGES_TABLE,
    SPELL_META_TABLE,
    AliasEntry,
    IngestJobEntry,
    NavEdgeEntry,
    SpellMetaEntry,
    ensure_corpus_asset_tables,
    get_corpus_meta,
    insert_aliases,
    insert_nav_edges,
    insert_spell_meta,
    load_ingest_jobs,
    set_corpus_meta,
    upsert_ingest_job,
)
from app.db.fts import FtsMatch, ensure_fts_table, fts_search, insert_fts, tokenize_for_fts
from app.db.migrations import initialize_business_db
from app.db.paths import (
    CORPUS_GLOBAL_DB_FILENAME,
    DB_KIND_AUDIO,
    DB_KIND_BUSINESS,
    DB_KIND_GLOBAL_CORPUS,
    DB_KIND_MODULE_KB,
    DB_KIND_NPC_MEMORY,
    DB_KINDS,
    DbTarget,
    resolve_db_path,
    resolve_db_target,
)
from app.db.tasks_store import TaskRecord, load_task_record, save_task_record
from app.db.vectors import (
    VECTOR_COLUMN,
    VectorMatch,
    ensure_vector_table,
    insert_vectors,
    knn_query,
)

__all__ = [
    "ALIAS_TABLE",
    "CORPUS_GLOBAL_DB_FILENAME",
    "CORPUS_META_TABLE",
    "DB_KIND_AUDIO",
    "DB_KIND_BUSINESS",
    "DB_KIND_GLOBAL_CORPUS",
    "DB_KIND_MODULE_KB",
    "DB_KIND_NPC_MEMORY",
    "DB_KINDS",
    "DbTarget",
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
    "VECTOR_COLUMN",
    "AliasEntry",
    "FtsMatch",
    "IngestJobEntry",
    "NavEdgeEntry",
    "SpellMetaEntry",
    "TaskRecord",
    "VectorMatch",
    "business_lifespan",
    "db_connect",
    "ensure_corpus_asset_tables",
    "ensure_fts_table",
    "ensure_vector_table",
    "fts_search",
    "get_corpus_meta",
    "initialize_business_db",
    "insert_aliases",
    "insert_fts",
    "insert_nav_edges",
    "insert_spell_meta",
    "insert_vectors",
    "knn_query",
    "load_ingest_jobs",
    "load_task_record",
    "resolve_db_path",
    "READONLY_URI_QUERY",
    "build_readonly_uri",
    "resolve_db_target",
    "save_task_record",
    "set_corpus_meta",
    "tokenize_for_fts",
    "upsert_ingest_job",
]
