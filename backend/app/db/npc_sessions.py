"""NPC session 表与 user_version 迁移；短连接策略复用统一 db 层。"""
from __future__ import annotations

from pathlib import Path
from sqlite3 import Connection

from app.core.fsatomic import utc_now_iso
from app.db.connection import db_connect
from app.db.paths import DB_KIND_NPC_MEMORY, resolve_db_path


class SessionConflictError(ValueError):
    """删除目标已经变化或没有完整问答。"""


def session_path(profile: str, npc_id: str) -> Path:
    return resolve_db_path(DB_KIND_NPC_MEMORY, profile=profile, name=npc_id)


def _migrate(conn: Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version > 1:
        raise ValueError("NPC 会话库版本不兼容")
    if version < 1:
        conn.execute("""CREATE TABLE IF NOT EXISTS session_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
            content TEXT NOT NULL,
            mode TEXT,
            created_at TEXT NOT NULL
        )""")
        conn.execute("PRAGMA user_version=1")


def append_message(profile: str, npc_id: str, *, task_id: str, role: str,
                   content: str, mode: str | None) -> None:
    session_path(profile, npc_id).parent.mkdir(parents=True, exist_ok=True)
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=npc_id) as conn:
        _migrate(conn)
        conn.execute(
            "INSERT INTO session_messages(task_id, role, content, mode, created_at) VALUES (?, ?, ?, ?, ?)",
            (task_id, role, content, mode, utc_now_iso()),
        )


def read_session(profile: str, npc_id: str) -> dict:
    if not session_path(profile, npc_id).is_file():
        return {"exists": False, "items": []}
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=npc_id) as conn:
        _migrate(conn)
        rows = conn.execute(
            "SELECT role, content, mode, created_at, task_id FROM session_messages ORDER BY id"
        ).fetchall()
    return {"exists": True, "items": [
        {"role": row["role"], "content": row["content"], "mode": row["mode"],
         "createdAt": row["created_at"], "taskId": row["task_id"]} for row in rows
    ]}


def read_messages_after(profile: str, npc_id: str, after_id: int) -> list[dict]:
    """归档内部读取；id 不进入 session HTTP 契约，不存在时不建库。"""
    if not session_path(profile, npc_id).is_file():
        return []
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=npc_id) as conn:
        rows = conn.execute(
            "SELECT id, role, content, mode, created_at FROM session_messages WHERE id > ? ORDER BY id",
            (after_id,),
        ).fetchall()
    return [{"id": row["id"], "role": row["role"], "content": row["content"],
             "mode": row["mode"], "createdAt": row["created_at"]} for row in rows]


def max_message_id(profile: str, npc_id: str) -> int:
    if not session_path(profile, npc_id).is_file():
        return 0
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=npc_id) as conn:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM session_messages").fetchone()[0]


def is_archive_invalidated(profile: str, npc_id: str, fingerprint: str) -> bool:
    if not session_path(profile, npc_id).is_file():
        return False
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=npc_id) as conn:
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'invalidated_archives'"
        ).fetchone() is None:
            return False
        return conn.execute(
            "SELECT 1 FROM invalidated_archives WHERE fingerprint = ?", (fingerprint,),
        ).fetchone() is not None


def delete_latest_turn(
    profile: str, npc_id: str, task_id: str, *, archive: tuple[int, str] | None,
) -> bool:
    """同一事务删除问答并屏蔽覆盖该轮的旧归档。"""
    conflict = "这条回答已不再是最新完整问答，请重新打开 NPC 对话窗口。"
    if not session_path(profile, npc_id).is_file():
        raise SessionConflictError(conflict)
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=npc_id) as conn:
        conn.execute("BEGIN IMMEDIATE")
        latest = conn.execute(
            "SELECT task_id FROM session_messages WHERE role = 'assistant' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if latest is None or latest["task_id"] != task_id:
            raise SessionConflictError(conflict)
        rows = conn.execute(
            "SELECT id, role FROM session_messages WHERE task_id = ? ORDER BY id", (task_id,),
        ).fetchall()
        if [row["role"] for row in rows] != ["user", "assistant"]:
            raise SessionConflictError(conflict)
        invalidated = archive is not None and rows[0]["id"] <= archive[0]
        if invalidated and archive is not None:
            conn.execute("CREATE TABLE IF NOT EXISTS invalidated_archives (fingerprint TEXT PRIMARY KEY)")
            conn.execute("INSERT OR IGNORE INTO invalidated_archives VALUES (?)", (archive[1],))
        conn.execute("PRAGMA secure_delete=ON")
        conn.execute("DELETE FROM session_messages WHERE task_id = ?", (task_id,))
        return invalidated


def read_recent_rounds(profile: str, npc_id: str, *, after_id: int = 0,
                      exclude_task_id: str) -> list[dict]:
    """最近20轮原文；悬空user计轮，无字符截断，不存在时不建库。"""
    if not session_path(profile, npc_id).is_file():
        return []
    messages = []
    users = 0
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=npc_id) as conn:
        rows = conn.execute(
            "SELECT role, content FROM session_messages "
            "WHERE id > ? AND task_id != ? ORDER BY id DESC", (after_id, exclude_task_id),
        )
        for row in rows:
            messages.append({"role": row["role"], "content": row["content"]})
            if row["role"] == "user":
                users += 1
                if users == 20:
                    break
    return list(reversed(messages))
