"""SQLite 短连接与 sqlite-vec 扩展加载（架构文档 §4.3，排期 D2-R4；D4R1 增只读分支）。

连接策略
--------
每次操作使用一个**短连接**上下文，统一设置：

- ``PRAGMA journal_mode=WAL``：允许读写并发，写者之间由 SQLite 自身串行化；
- ``PRAGMA busy_timeout=5000``：锁冲突最多等待 5 秒，避免瞬时 ``database is locked``；
- ``PRAGMA foreign_keys=ON``：业务表启用外键约束；
- 仅向量库加载 ``sqlite-vec`` 扩展；普通业务库不加载。

访问层保持同步，异步调用方用 ``asyncio.to_thread`` 包裹。这样连接生命周期清晰，且不会在
事件循环线程里执行磁盘 I/O / SQLite 锁等待。

全局语料库只读分支（D4R1 拍板 #31 方案 A「就地只读」）
----------------------------------------------------
:func:`app.db.paths.resolve_db_target` 对 ``DB_KIND_GLOBAL_CORPUS`` 的**随包资产分支**
返回 ``readonly=True``，本层据此：

- 以 ``sqlite3.connect("file:<abs>?immutable=1", uri=True)`` 打开（immutable 只读 URI）；
- **不执行** ``PRAGMA journal_mode=WAL``（WAL 需改写文件头，immutable 下必失败）；
- **零写路径**：authorizer 直接拒绝 INSERT / UPDATE / DELETE / CREATE* / DROP* /
  ALTER / REINDEX / ANALYZE 等写动作；immutable 模式本身也拒绝落盘，双保险；
- 写 helper 误用（``ensure_vector_table`` / ``insert_vectors`` / ``insert_fts`` /
  ``set_corpus_meta`` / ``upsert_ingest_job`` …）→ **中文 ``RuntimeError``**（见
  :func:`_raise_write_misuse`），⛔ 不静默降级、⛔ 不把随包资产当可写库用；
- **构建期 staging 例外仍可写**：``CURTAIN_DATA_DIR`` 显式注入（``corpus.cli --out``）
  时 ``resolve_db_target`` 给出可写目标，不全书重建管线零改动（审计结论见 D4R1 总结）。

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

from app.db.paths import DB_KIND_BUSINESS, resolve_db_target

#: SQLite 连接 / busy_timeout（毫秒）
BUSY_TIMEOUT_MS: Final[int] = 5_000

#: sqlite3.connect 的 Python 侧超时（秒），与 busy_timeout 对齐
CONNECT_TIMEOUT_SECONDS: Final[float] = 5.0

#: 只读随包资产的 URI 查询参数（方案 A「就地只读」，形态不可走样）
READONLY_URI_QUERY: Final[str] = "immutable=1"

#: 只读连接上被 authorizer 直接拒绝的写动作（含建/删表、写行、事务性 DDL）
_DENIED_WRITE_ACTIONS: Final[frozenset[int]] = frozenset(
    {
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
        sqlite3.SQLITE_CREATE_INDEX,
        sqlite3.SQLITE_CREATE_TABLE,
        sqlite3.SQLITE_CREATE_TEMP_INDEX,
        sqlite3.SQLITE_CREATE_TEMP_TABLE,
        sqlite3.SQLITE_CREATE_TEMP_TRIGGER,
        sqlite3.SQLITE_CREATE_TEMP_VIEW,
        sqlite3.SQLITE_CREATE_TRIGGER,
        sqlite3.SQLITE_CREATE_VIEW,
        sqlite3.SQLITE_DROP_INDEX,
        sqlite3.SQLITE_DROP_TABLE,
        sqlite3.SQLITE_DROP_TEMP_INDEX,
        sqlite3.SQLITE_DROP_TEMP_TABLE,
        sqlite3.SQLITE_DROP_TEMP_TRIGGER,
        sqlite3.SQLITE_DROP_TEMP_VIEW,
        sqlite3.SQLITE_DROP_TRIGGER,
        sqlite3.SQLITE_DROP_VIEW,
        sqlite3.SQLITE_ALTER_TABLE,
        sqlite3.SQLITE_REINDEX,
        sqlite3.SQLITE_ANALYZE,
    }
)

#: 「写被拒」上游错误摘要关键字（immutable 落盘拒 / authorizer 拒）
_WRITE_DENIED_MARKERS: Final[tuple[str, ...]] = ("readonly", "not authorized")

#: 写 helper 误用的中文诊断（⛔ 不含任何用户数据）
_WRITE_MISUSE_MESSAGE: Final[str] = (
    "全局语料库是随包只读资产（immutable）：不支持任何写入"
    "（建表 / 插入 / 更新 / 删除类写 helper），也不支持 ATTACH / DETACH"
    "（跨库隔离红线）；该类调用即编程错误。"
    "如需重建语料库请走构建期管线（corpus.cli --out，经 CURTAIN_DATA_DIR staging）。"
)


def build_readonly_uri(path: Path) -> str:
    """把绝对路径转成 immutable 只读 SQLite URI（``file:<posix>?immutable=1``）。

    ⛔ 只做字符串拼接：不解析、不校验存在性（存在性由调用方按契约显式处理）。
    """
    return f"file:{path.as_posix()}?{READONLY_URI_QUERY}"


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


def _make_authorizer(*, readonly: bool) -> object:
    """构造 SQLite authorizer：恒拒 ATTACH / DETACH；只读连接额外拒全部写动作。"""

    def _authorizer(
        action: int,
        _arg1: str | None,
        _arg2: str | None,
        _database: str | None,
        _source: str | None,
    ) -> int:
        if action in (sqlite3.SQLITE_ATTACH, sqlite3.SQLITE_DETACH):
            return sqlite3.SQLITE_DENY
        if readonly and action in _DENIED_WRITE_ACTIONS:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    return _authorizer


def _configure_connection(
    conn: sqlite3.Connection, *, vector: bool, readonly: bool = False
) -> None:
    """应用统一的 PRAGMA、扩展与跨库隔离策略（只读连接跳过 WAL）。"""
    if not readonly:
        conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys=ON")
    if vector:
        _load_vector_extension(conn)
    conn.set_authorizer(_make_authorizer(readonly=readonly))


def _raise_write_misuse(exc: BaseException) -> None:
    """只读库上的写被拒 → 显式中文 ``RuntimeError``（⛔ 不静默降级）。"""
    if isinstance(exc, sqlite3.Error):
        summary = str(exc).casefold()
        if any(marker in summary for marker in _WRITE_DENIED_MARKERS):
            raise RuntimeError(_WRITE_MISUSE_MESSAGE) from exc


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
        配置好 WAL / busy_timeout / foreign_keys 与按需 vec 扩展的连接；全局语料库的
        随包资产分支改为 immutable 只读连接（无 WAL、零写路径）。

    Raises:
        ValueError: 库参数组合非法。
        ProfileNameInvalidError: 档案名 / NPC 名非法。
        RuntimeError: 向量库扩展加载失败（环境级致命），或对只读随包资产调用写 helper。
    """
    target = resolve_db_target(kind, profile=profile, name=name)
    vector = kind != DB_KIND_BUSINESS
    if target.readonly:
        conn = sqlite3.connect(
            build_readonly_uri(target.path),
            uri=True,
            timeout=CONNECT_TIMEOUT_SECONDS,
        )
        try:
            conn.row_factory = sqlite3.Row
            _configure_connection(conn, vector=vector, readonly=True)
            yield conn
        except BaseException as exc:  # noqa: BLE001 - 只读分支只做「写误用」翻译，其余原样上抛
            _raise_write_misuse(exc)
            raise
        finally:
            conn.close()
        return

    path: Path = target.path
    conn = sqlite3.connect(path, timeout=CONNECT_TIMEOUT_SECONDS)
    try:
        conn.row_factory = sqlite3.Row
        _configure_connection(conn, vector=vector)
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


__all__ = [
    "BUSY_TIMEOUT_MS",
    "CONNECT_TIMEOUT_SECONDS",
    "READONLY_URI_QUERY",
    "build_readonly_uri",
    "db_connect",
]