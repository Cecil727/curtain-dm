"""任务终局快照业务表访问（排期 D2-R4 拍板口径）。

内存态 :class:`app.core.tasks.TaskManager` 是任务运行真相；本表只是**审计副本**：
任务到终局时尝试写入一行，数据库不可用时只记录服务端错误，⛔ 不改变任务终局语义。
表内只存 task_id / kind / status / created_at / finished_at / error_code，
⛔ 不存 params、消息正文或任何凭据。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from app.db.connection import db_connect

_TERMINAL_STATUSES: Final[frozenset[str]] = frozenset(
    {"completed", "cancelled", "failed"}
)


@dataclass(frozen=True, slots=True)
class TaskRecord:
    """业务库中的任务终局快照（与内存 TaskSnapshot 字段一致，另带错误码）。"""

    task_id: str
    kind: str
    status: str
    created_at: str
    finished_at: str
    error_code: str | None


def save_task_record(record: TaskRecord) -> None:
    """写入或覆盖一条终局任务快照（同一 task_id 幂等 upsert）。"""
    if record.status not in _TERMINAL_STATUSES:
        raise ValueError("tasks 表只记录终局任务（completed / cancelled / failed）")
    with db_connect("business") as conn:
        conn.execute(
            """
            INSERT INTO tasks (
                task_id, kind, status, created_at, finished_at, error_code
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(task_id) DO UPDATE SET
                kind = excluded.kind,
                status = excluded.status,
                created_at = excluded.created_at,
                finished_at = excluded.finished_at,
                error_code = excluded.error_code
            """,
            (
                record.task_id,
                record.kind,
                record.status,
                record.created_at,
                record.finished_at,
                record.error_code,
            ),
        )


def load_task_record(task_id: str) -> TaskRecord | None:
    """按 id 读取终局快照；不存在返回 ``None``。"""
    with db_connect("business") as conn:
        row = conn.execute(
            """
            SELECT task_id, kind, status, created_at, finished_at, error_code
            FROM tasks
            WHERE task_id = ?
            """,
            (task_id,),
        ).fetchone()
    if row is None:
        return None
    return TaskRecord(
        task_id=str(row["task_id"]),
        kind=str(row["kind"]),
        status=str(row["status"]),
        created_at=str(row["created_at"]),
        finished_at=str(row["finished_at"]),
        error_code=None if row["error_code"] is None else str(row["error_code"]),
    )


__all__ = ["TaskRecord", "load_task_record", "save_task_record"]
