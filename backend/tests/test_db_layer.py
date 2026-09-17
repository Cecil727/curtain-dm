"""``app.db`` 访问层测试（hermetic：所有库均落在 ``tmp_path``）。

覆盖排期 D2-R4 验收门：五类路径口径、迁移幂等、WAL / busy_timeout、vec 扩展加载、
vec0 建表 / 插入 / KNN、档案间物理隔离，以及多线程并发写。
"""

from __future__ import annotations

import random
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import sqlite_vec

from app.core import config as config_core
from app.db import connection as connection_module
from app.db import migrations as migrations_module
from app.db.connection import db_connect
from app.db.migrations import get_schema_version, initialize_business_db
from app.db.paths import resolve_db_path
from app.db.tasks_store import TaskRecord, load_task_record, save_task_record
from app.db.vectors import ensure_vector_table, insert_vectors, knn_query

pytestmark = pytest.mark.usefixtures("data_dir")


# ---------------------------------------------------------------------------
# 路径注册表
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "filename"),
    [
        ("business", "business.db"),
        ("global_corpus", "corpus-global.db"),
        ("audio", "audio.db"),
    ],
)
def test_global_db_paths_are_one_kind_one_file(
    data_dir: Path, kind: str, filename: str
) -> None:
    """三个全局库固定落在 ``<data_dir>/db/<文件名>``，并按需创建 db 目录。"""
    path = resolve_db_path(kind)
    assert path == data_dir / "db" / filename
    assert path.parent.is_dir()


def test_profile_db_paths_use_config_resolver(data_dir: Path) -> None:
    """模组知识库 / NPC 记忆点库均经 config 档案路径解析，路径形态固定。"""
    config_core.create_profile("档案A")

    module_path = resolve_db_path("module_kb", profile="档案A")
    npc_path = resolve_db_path("npc_memory", profile="档案A", name="沙尔")

    assert module_path == data_dir / "save" / "档案A" / "module-kb.db"
    assert npc_path == data_dir / "save" / "档案A" / "npc" / "沙尔.db"
    assert not module_path.exists()
    assert not npc_path.exists()


@pytest.mark.parametrize(
    ("kind", "profile", "name"),
    [
        ("unknown", None, None),
        ("business", "档案A", None),
        ("global_corpus", None, "沙尔"),
        ("module_kb", None, None),
        ("module_kb", "档案A", "沙尔"),
        ("npc_memory", None, "沙尔"),
        ("npc_memory", "档案A", None),
    ],
)
def test_invalid_db_arguments_are_rejected(
    kind: str, profile: str | None, name: str | None
) -> None:
    """kind / 参数组合非法 → ``ValueError``（⛔ 不新设 db 错误类型）。"""
    with pytest.raises((ValueError, config_core.ConfigError)):
        resolve_db_path(kind, profile=profile, name=name)


@pytest.mark.parametrize(
    ("profile", "name"),
    [
        ("../档案A", None),
        ("档案A", ""),
        ("档案A", ".."),
        ("档案A", "沙/尔"),
    ],
)
def test_path_traversal_attempts_reuse_config_exception(
    profile: str | None, name: str | None
) -> None:
    """档案名 / NPC 名含穿越或非法字符 → config 层既有异常（⛔ 不自拼成功）。"""
    if profile == "../档案A":
        with pytest.raises(config_core.ProfileNameInvalidError):
            resolve_db_path("module_kb", profile=profile)
        return
    config_core.create_profile("档案A")
    assert profile is not None
    with pytest.raises(config_core.ProfileNameInvalidError):
        resolve_db_path("npc_memory", profile=profile, name=name)


# ---------------------------------------------------------------------------
# 迁移与连接
# ---------------------------------------------------------------------------


def test_business_migration_is_idempotent_and_creates_tasks_table(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """迁移只按 ``user_version`` 顺序执行一次；重复启动不重复跑同一迁移。"""
    calls: list[int] = []

    def spy_migration(conn: sqlite3.Connection) -> None:
        calls.append(1)
        conn.execute(
            "CREATE TABLE IF NOT EXISTS migration_probe (id INTEGER PRIMARY KEY)"
        )

    monkeypatch.setattr(migrations_module, "_MIGRATIONS", [spy_migration])
    initialize_business_db()
    initialize_business_db()

    assert calls == [1]
    with db_connect("business") as conn:
        assert get_schema_version(conn) == 1
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='migration_probe'"
        ).fetchone()
        assert row is not None


def test_real_business_schema_has_tasks_table() -> None:
    """默认迁移建立 tasks 审计表，且 user_version 稳定为 1。"""
    initialize_business_db()
    with db_connect("business") as conn:
        assert get_schema_version(conn) == 1
        columns = {
            str(row["name"]) for row in conn.execute("PRAGMA table_info(tasks)").fetchall()
        }
    assert columns == {
        "task_id",
        "kind",
        "status",
        "created_at",
        "finished_at",
        "error_code",
    }


def test_connection_pragmas_and_attach_guard() -> None:
    """WAL / busy_timeout / foreign_keys 生效；跨库 ATTACH 被 authorizer 拒绝。"""
    initialize_business_db()
    with db_connect("business") as conn:
        assert str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) == 5_000
        assert int(conn.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
        with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
            conn.execute("ATTACH DATABASE ':memory:' AS other")


# ---------------------------------------------------------------------------
# sqlite-vec
# ---------------------------------------------------------------------------


def test_vector_extension_loads_and_reports_version() -> None:
    """向量库连接可加载 sqlite-vec，``vec_version()`` 非空。"""
    with db_connect("global_corpus") as conn:
        version = conn.execute("SELECT vec_version()").fetchone()[0]
    assert isinstance(version, str) and version.startswith("v")


def test_vector_extension_failure_is_fatal_with_chinese_diagnostic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """扩展加载失败 → 带中文诊断的 ``RuntimeError``，⛔ 不静默退回普通 SQLite。"""

    def broken_load(_conn: sqlite3.Connection) -> None:
        raise sqlite3.OperationalError("broken vec0")

    monkeypatch.setattr(sqlite_vec, "load", broken_load)
    with pytest.raises(RuntimeError, match="sqlite-vec 扩展加载失败"):
        with db_connect("global_corpus"):
            pytest.fail("加载失败时不应进入连接体")


def test_ensure_vector_table_is_idempotent_and_knn_finds_self() -> None:
    """vec0 建表可重复调用；随机 float32 向量插入后 top-1 命中自身。"""
    rng = random.Random(20260918)
    vectors = [[rng.uniform(-1.0, 1.0) for _ in range(16)] for _ in range(5)]

    with db_connect("global_corpus") as conn:
        ensure_vector_table(conn, "chunks_vec", 16)
        ensure_vector_table(conn, "chunks_vec", 16)
        table_count = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master "
            "WHERE type='table' AND name='chunks_vec'"
        ).fetchone()[0]
        rowids = insert_vectors(conn, "chunks_vec", vectors)
        matches = knn_query(conn, "chunks_vec", vectors[0], 3)
        row_count = conn.execute("SELECT COUNT(*) FROM chunks_vec").fetchone()[0]

    assert table_count == 1
    assert rowids == [1, 2, 3, 4, 5]
    assert row_count == 5
    assert matches[0].rowid == rowids[0]
    assert matches[0].distance == pytest.approx(0.0, abs=1e-6)


@pytest.mark.parametrize("table_name", ["bad-name", "1bad", "a" * 65, "x; DROP TABLE y"])
def test_vector_table_name_rejects_sql_injection_shapes(table_name: str) -> None:
    """虚表名严格标识符白名单，注入形态直接拒绝。"""
    with db_connect("global_corpus") as conn:
        with pytest.raises(ValueError):
            ensure_vector_table(conn, table_name, 8)


def test_two_profile_vector_databases_are_physically_isolated() -> None:
    """排期验收门：档案 A / B 各建 module_kb，A 插入后 B 零命中且文件独立。"""
    config_core.create_profile("档案A")
    config_core.create_profile("档案B")
    path_a = resolve_db_path("module_kb", profile="档案A")
    path_b = resolve_db_path("module_kb", profile="档案B")
    vector = [0.25] * 8

    with db_connect("module_kb", profile="档案A") as conn_a:
        ensure_vector_table(conn_a, "module_content", 8)
        insert_vectors(conn_a, "module_content", [vector])
        count_a = conn_a.execute("SELECT COUNT(*) FROM module_content").fetchone()[0]

    with db_connect("module_kb", profile="档案B") as conn_b:
        ensure_vector_table(conn_b, "module_content", 8)
        matches_b = knn_query(conn_b, "module_content", vector, 5)
        count_b = conn_b.execute("SELECT COUNT(*) FROM module_content").fetchone()[0]

    assert path_a != path_b
    assert path_a.is_file() and path_b.is_file()
    assert count_a == 1
    assert count_b == 0
    assert matches_b == ()


# ---------------------------------------------------------------------------
# 任务审计表与并发
# ---------------------------------------------------------------------------


def test_task_record_roundtrip_and_non_terminal_rejection() -> None:
    """tasks 表存取字段一致；非终局状态禁止写入审计表。"""
    initialize_business_db()
    record = TaskRecord(
        task_id="a" * 32,
        kind="demo_progress",
        status="completed",
        created_at="2026-09-18T00:00:00+00:00",
        finished_at="2026-09-18T00:00:01+00:00",
        error_code=None,
    )
    save_task_record(record)
    assert load_task_record(record.task_id) == record
    assert load_task_record("missing") is None

    with pytest.raises(ValueError):
        save_task_record(
            TaskRecord(
                task_id="b" * 32,
                kind="chat",
                status="running",
                created_at=record.created_at,
                finished_at=record.finished_at,
                error_code=None,
            )
        )


def test_concurrent_short_connections_write_without_lock_failure() -> None:
    """多线程短连接并发写业务库：WAL + busy_timeout 下全部成功、不炸锁。"""
    initialize_business_db()

    def write_one(index: int) -> None:
        save_task_record(
            TaskRecord(
                task_id=f"{index:032x}",
                kind="demo_progress",
                status="completed",
                created_at="2026-09-18T00:00:00+00:00",
                finished_at="2026-09-18T00:00:01+00:00",
                error_code=None,
            )
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(write_one, range(40)))

    with db_connect("business") as conn:
        count = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    assert count == 40


def test_connection_module_exposes_expected_busy_timeout() -> None:
    """测试基线与实现常量同源，防止 PRAGMA 口径悄悄漂移。"""
    assert connection_module.BUSY_TIMEOUT_MS == 5_000
