"""SQLite 短连接与 sqlite-vec 扩展加载（架构文档 §4.3，排期 D2-R4）。

连接策略
--------
每次操作使用一个**短连接**上下文，统一设置：

- ``PRAGMA journal_mode=WAL``：允许读写并发，写者之间由 SQLite 自身串行化；
- ``PRAGMA busy_timeout=5000``：锁冲突最多等待 5 秒，避免瞬时 ``database is locked``；
- ``PRAGMA foreign_keys=ON``：业务表启用外键约束；
- 仅向量库加载 ``sqlite-vec`` 扩展；普通业务库不加载。

访问层保持同步，异步调用方用 ``asyncio.to_thread`` 包裹。这样连接生命周期清晰，且不会在
事件循环线程里执行磁盘 I/O / SQLite 锁等待。

隔离红线
--------
连接建立后设置 SQLite authorizer，明确拒绝 ``ATTACH`` / ``DETACH``；本层不提供任何跨库
JOIN / ATTACH 入口，确保不同库文件之间物理与访问语义双重隔离（PRD F-03-7）。

扩展失败口径
------------
``sqlite-vec`` 导入、动态库加载或 ``vec_version()`` 初始化失败时抛出带中文诊断的
``RuntimeError``；⛔ 绝不静默降级成「无向量能力的普通 SQLite」。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

from app.db.paths import DB_KIND_BUSINESS, resolve_db_path

#: SQLite 连接 / busy_timeout（毫秒）
BUSY_TIMEOUT_MS: Final[int] = 5_000

#: sqlite3.connect 的 Python 侧超时（秒），与 busy_timeout 对齐
CONNECT_TIMEOUT_SECONDS: Final[float] = 5.0


def _load_vector_extension(conn: sqlite3.Connection) -> None:
    """加载 sqlite-vec 动态扩展；失败时抛出环境级中文诊断。"""
    try:
        import sqlite_vec

        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        version = conn.execute("SELECT vec_version()").fetchone()[0]
        if not isinstance(version, str) or not version:
            raise RuntimeError("sqlite-vec 加载后 vec_version() 未返回有效版本")
    except (ImportError, OSError, sqlite3.Error, RuntimeError) as exc:
        raise RuntimeError(
            "sqlite-vec 扩展加载失败，向量库不可用。请确认已安装 sqlite-vec、"
            "当前 Python / 平台有对应 wheel，且 Python 的 enable_load_extension 可用；"
            f"底层原因：{type(exc).__name__}"
        ) from exc
    finally:
        try:
            conn.enable_load_extension(False)
        except sqlite3.Error:
            # 已断开 / 已禁用时无需再次处理；原始加载失败仍由上面的 RuntimeError 保留。
            pass


def _deny_cross_database_attach(
    action: int,
    _arg1: str | None,
    _arg2: str | None,
    _database: str | None,
    _source: str | None,
) -> int:
    """SQLite authorizer：只拒绝 ATTACH / DETACH，其余操作放行。"""
    if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH):
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


def _configure_connection(conn: sqlite3.Connection, *, vector: bool) -> None:
    """应用统一的 PRAGMA、扩展与跨库隔离策略。"""
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys=ON")
    if vector:
        _load_vector_extension(conn)
    conn.set_authorizer(_deny_cross_database_attach)


@contextmanager
def db_connect(
    kind: str,
    *,
    profile: str | None = None,
    name: str | None = None,
) -> Iterator[sqlite3.Connection]:
    """打开一个短连接（成功提交 / 异常回滚 / 始终关闭）。

    Args:
        kind: :data:`app.db.paths.DB_KINDS` 之一。
        profile: 档案名（``module_kb`` / ``npc_memory`` 必填）。
        name: NPC 名（仅 ``npc_memory`` 使用）。

    Yields:
        配置好 WAL / busy_timeout / foreign_keys 与按需 vec 扩展的连接。

    Raises:
        ValueError: 库参数组合非法。
        ProfileNameInvalidError: 档案名 / NPC 名非法。
        RuntimeError: 向量库扩展加载失败（环境级致命，不静默降级）。
    """
    path: Path = resolve_db_path(kind, profile=profile, name=name)
    conn = sqlite3.connect(path, timeout=CONNECT_TIMEOUT_SECONDS)
    try:
        conn.row_factory = sqlite3.Row
        _configure_connection(conn, vector=kind != DB_KIND_BUSINESS)
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


__all__ = ["BUSY_TIMEOUT_MS", "CONNECT_TIMEOUT_SECONDS", "db_connect"]
