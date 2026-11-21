"""NPC session 表与 user_version 迁移；短连接策略复用统一 db 层。"""
from __future__ import annotations

from pathlib import Path
from sqlite3 import Connection, Row

from app.core.fsatomic import utc_now_iso
from app.core.npc_scope import DEFAULT_NPC_SCOPE, NpcSessionScope
from app.db.connection import db_connect
from app.db.paths import DB_KIND_NPC_MEMORY, resolve_db_path


class SessionConflictError(ValueError):
    """目标已变化或没有完整问答。"""


def _session_name(npc_id: str, scope: NpcSessionScope) -> str:
    # 开团继续使用原文件名；备团使用独立数据库和归档水位。
    return f"{npc_id}-prepare" if scope == "prepare" else npc_id


def session_path(profile: str, npc_id: str, scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> Path:
    return resolve_db_path(DB_KIND_NPC_MEMORY, profile=profile, name=_session_name(npc_id, scope))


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
                   content: str, mode: str | None, scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> None:
    session_path(profile, npc_id, scope).parent.mkdir(parents=True, exist_ok=True)
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=_session_name(npc_id, scope)) as conn:
        _migrate(conn)
        conn.execute(
            "INSERT INTO session_messages(task_id, role, content, mode, created_at) VALUES (?, ?, ?, ?, ?)",
            (task_id, role, content, mode, utc_now_iso()),
        )


def read_session(profile: str, npc_id: str, scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> dict:
    if not session_path(profile, npc_id, scope).is_file():
        return {"exists": False, "items": []}
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=_session_name(npc_id, scope)) as conn:
        _migrate(conn)
        rows = conn.execute(
            "SELECT role, content, mode, created_at, task_id FROM session_messages ORDER BY id"
        ).fetchall()
    return {"exists": True, "items": [
        {"role": row["role"], "content": row["content"], "mode": row["mode"],
         "createdAt": row["created_at"], "taskId": row["task_id"]} for row in rows
    ]}


def read_messages_after(profile: str, npc_id: str, after_id: int,
                        scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> list[dict]:
    """归档内部读取；id 不进入 session HTTP 契约，不存在时不建库。"""
    if not session_path(profile, npc_id, scope).is_file():
        return []
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=_session_name(npc_id, scope)) as conn:
        rows = conn.execute(
            "SELECT id, role, content, mode, created_at FROM session_messages WHERE id > ? ORDER BY id",
            (after_id,),
        ).fetchall()
    return [{"id": row["id"], "role": row["role"], "content": row["content"],
             "mode": row["mode"], "createdAt": row["created_at"]} for row in rows]


def max_message_id(profile: str, npc_id: str, scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> int:
    if not session_path(profile, npc_id, scope).is_file():
        return 0
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=_session_name(npc_id, scope)) as conn:
        return conn.execute("SELECT COALESCE(MAX(id), 0) FROM session_messages").fetchone()[0]


def is_archive_invalidated(profile: str, npc_id: str, fingerprint: str,
                           scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> bool:
    if not session_path(profile, npc_id, scope).is_file():
        return False
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=_session_name(npc_id, scope)) as conn:
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'invalidated_archives'"
        ).fetchone() is None:
            return False
        return conn.execute(
            "SELECT 1 FROM invalidated_archives WHERE fingerprint = ?", (fingerprint,),
        ).fetchone() is not None


def _require_latest_turn(conn: Connection, task_id: str) -> tuple[Row, Row]:
    conflict = "这条回答已不再是最新完整问答，请重新打开 NPC 对话窗口。"
    latest = conn.execute(
        "SELECT task_id FROM session_messages WHERE role = 'assistant' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if latest is None or latest["task_id"] != task_id:
        raise SessionConflictError(conflict)
    rows = conn.execute(
        "SELECT id, role, content, mode FROM session_messages WHERE task_id = ? ORDER BY id", (task_id,),
    ).fetchall()
    if [row["role"] for row in rows] != ["user", "assistant"]:
        raise SessionConflictError(conflict)
    return rows[0], rows[1]


def _checked_question(question: Row, query: str) -> Row:
    if question["content"] != query:
        raise SessionConflictError("原问题已变化，请重新打开 NPC 对话窗口。")
    return question


def require_latest_question(profile: str, npc_id: str, task_id: str, query: str,
                            scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> Row:
    if not session_path(profile, npc_id, scope).is_file():
        raise SessionConflictError("找不到要重新生成的 NPC 问答。")
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=_session_name(npc_id, scope)) as conn:
        question, _ = _require_latest_turn(conn, task_id)
        return _checked_question(question, query)


def _invalidate_archive(conn: Connection, first_id: int, archive: tuple[int, str] | None) -> bool:
    if archive is None or first_id > archive[0]:
        return False
    conn.execute("CREATE TABLE IF NOT EXISTS invalidated_archives (fingerprint TEXT PRIMARY KEY)")
    conn.execute("INSERT OR IGNORE INTO invalidated_archives VALUES (?)", (archive[1],))
    return True


def replace_latest_answer(
    profile: str, npc_id: str, *, retry_of: str, task_id: str, query: str, content: str,
    mode: str, archive: tuple[int, str] | None, scope: NpcSessionScope = DEFAULT_NPC_SCOPE,
) -> bool:
    """保留问答的位置，原子更新任务标识、回答内容与受影响的归档。"""
    if not session_path(profile, npc_id, scope).is_file():
        raise SessionConflictError("找不到要重新生成的 NPC 问答。")
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=_session_name(npc_id, scope)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        question, answer = _require_latest_turn(conn, retry_of)
        _checked_question(question, query)
        invalidated = _invalidate_archive(conn, answer["id"], archive)
        conn.execute("UPDATE session_messages SET task_id = ? WHERE id = ?", (task_id, question["id"]))
        conn.execute(
            "UPDATE session_messages SET task_id = ?, content = ?, mode = ?, created_at = ? WHERE id = ?",
            (task_id, content, mode, utc_now_iso(), answer["id"]),
        )
        return invalidated


def delete_latest_turn(
    profile: str, npc_id: str, task_id: str, *, archive: tuple[int, str] | None,
    scope: NpcSessionScope = DEFAULT_NPC_SCOPE,
) -> bool:
    """同一事务删除问答并屏蔽覆盖该轮的旧归档。"""
    if not session_path(profile, npc_id, scope).is_file():
        raise SessionConflictError("找不到要删除的 NPC 问答。")
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=_session_name(npc_id, scope)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        question, _ = _require_latest_turn(conn, task_id)
        invalidated = _invalidate_archive(conn, question["id"], archive)
        conn.execute("PRAGMA secure_delete=ON")
        conn.execute("DELETE FROM session_messages WHERE task_id = ?", (task_id,))
        return invalidated


def read_recent_rounds(profile: str, npc_id: str, *, after_id: int = 0,
                      exclude_task_id: str, before_id: int | None = None,
                      scope: NpcSessionScope = DEFAULT_NPC_SCOPE) -> list[dict]:
    """最近20轮原文；悬空user计轮，无字符截断，不存在时不建库。"""
    if not session_path(profile, npc_id, scope).is_file():
        return []
    messages = []
    users = 0
    with db_connect(DB_KIND_NPC_MEMORY, profile=profile, name=_session_name(npc_id, scope)) as conn:
        sql = "SELECT role, content FROM session_messages WHERE id > ? AND task_id != ?"
        args = (after_id, exclude_task_id)
        if before_id is not None:
            sql += " AND id < ?"
            args += (before_id,)
        rows = conn.execute(sql + " ORDER BY id DESC", args)
        for row in rows:
            messages.append({"role": row["role"], "content": row["content"]})
            if row["role"] == "user":
                users += 1
                if users == 20:
                    break
    return list(reversed(messages))
