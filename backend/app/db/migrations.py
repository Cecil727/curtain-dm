"""业务库轻量迁移（``PRAGMA user_version``，架构文档 §4.3 / 排期 D2-R4）。

迁移表按顺序只追加，启动时幂等执行：当前版本低于目标版本时，从下一版本依次应用并立即
提交；已执行过的版本不会重复运行。向量库没有固定业务 schema，其 ``vec0`` 虚表由
:mod:`app.db.vectors` 的 helper 按需创建，因此不纳入本迁移表。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from app.db.connection import db_connect


def _migration_1_create_tasks(conn: sqlite3.Connection) -> None:
    """v1：任务终局审计表（只存元数据，⛔ 不存 params / API Key / 消息正文）。"""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,
            status TEXT NOT NULL
                CHECK (status IN ('completed', 'cancelled', 'failed')),
            created_at TEXT NOT NULL,
            finished_at TEXT NOT NULL,
            error_code TEXT
        )
        """
    )


#: 顺序迁移函数表；索引 + 1 = ``user_version``。只允许在末尾追加。
_MIGRATIONS: list[Callable[[sqlite3.Connection], None]] = [
    _migration_1_create_tasks,
]


def get_schema_version(conn: sqlite3.Connection) -> int:
    """读取业务库当前 ``user_version``。"""
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row is not None else 0


def initialize_business_db() -> None:
    """幂等执行全部业务库迁移（FastAPI 启动时调用；失败由调用方 fail fast）。"""
    with db_connect("business") as conn:
        current = get_schema_version(conn)
        for version, migration in enumerate(_MIGRATIONS, start=1):
            if version <= current:
                continue
            migration(conn)
            conn.execute(f"PRAGMA user_version = {version}")
            conn.commit()
            current = version


__all__ = ["get_schema_version", "initialize_business_db"]
