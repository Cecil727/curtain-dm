"""总控台 session 持久化（D4R3；架构文档 §4.6 档案制）。

第一期只有一个 canonical 会话：

``<data_dir>/save/<档案>/console/session.json``

文件结构（版本化 JSON，正文全文落盘）::

    {
      "version": 1,
      "messages": [
        {
          "role": "user",
          "content": "……",
          "thinking": null,
          "references": [],
          "intent": null,
          "placeholder": false,
          "message": null,
          "finishReason": null,
          "aborted": false,
          "timestamp": "2026-09-27T00:00:00+00:00"
        },
        {
          "role": "assistant",
          "content": "……",
          "thinking": "……",
          "references": [],
          "intent": "fallback",
          "placeholder": false,
          "message": null,
          "finishReason": "stop",
          "aborted": false,
          "timestamp": "2026-09-27T00:00:01+00:00"
        }
      ]
    }

写入纪律：

- **按任务创建时的档案快照**解析路径（调用方传 ``params.profile``），⛔ 不读
  ``active_profile``；任务中途切换档案不会把本轮记录写进新档案。
- 每次追加都走「同目录临时文件 + fsync + ``os.replace``」原子写；写失败不会破坏旧文件。
- 本模块是 core 纯逻辑层：⛔ 不 import fastapi、无 HTTP 状态码。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Final

from app.core import config as config_core

#: session 目录与文件名（第一期单 canonical 会话，⛔ 不引入客户端 sessionId）
SESSION_DIRNAME: Final[str] = "console"
SESSION_FILENAME: Final[str] = "session.json"

#: 文件结构版本（结构变更时由读写两侧显式迁移，⛔ 不静默猜测旧结构）
SESSION_VERSION: Final[int] = 1

#: session 文件的读改写进程内串行锁（同一档案多任务完成时避免丢追加）
_LOCK: Final[threading.RLock] = threading.RLock()


class SessionCorruptError(RuntimeError):
    """session.json 存在但不是本模块可识别的结构。"""


def _utc_now_iso() -> str:
    """当前 UTC 时间（ISO8601，含微秒，便于历史恢复排序稳定）。"""
    return datetime.now(timezone.utc).isoformat()


def session_path(profile: str) -> Path:
    """解析档案 session 路径（复用 config 的档案校验与防穿越链）。"""
    return config_core.resolve_profile_path(profile, SESSION_DIRNAME, SESSION_FILENAME)


def user_message(content: str, *, timestamp: str | None = None) -> dict[str, object]:
    """构造一条 user 记录（字段与 assistant 记录对齐，缺省值显式为 null/[]）。"""
    return {
        "role": "user",
        "content": content,
        "thinking": None,
        "references": [],
        "intent": None,
        "placeholder": False,
        "message": None,
        "finishReason": None,
        "aborted": False,
        "timestamp": timestamp or _utc_now_iso(),
    }


def assistant_message(
    *,
    content: str = "",
    thinking: str = "",
    references: Sequence[Mapping[str, object]] = (),
    intent: str | None = None,
    placeholder: bool = False,
    message: str | None = None,
    finish_reason: str | None = None,
    aborted: bool = False,
    timestamp: str | None = None,
) -> dict[str, object]:
    """构造一条 assistant 记录（含完整正文 / 思维链 / 依据 / intent / 终局原因）。"""
    return {
        "role": "assistant",
        "content": content,
        "thinking": thinking or None,
        "references": [dict(item) for item in references],
        "intent": intent,
        "placeholder": placeholder,
        "message": message,
        "finishReason": finish_reason,
        "aborted": aborted,
        "timestamp": timestamp or _utc_now_iso(),
    }


def build_turn(
    query: str,
    *,
    content: str = "",
    thinking: str = "",
    references: Sequence[Mapping[str, object]] = (),
    intent: str | None = None,
    placeholder: bool = False,
    message: str | None = None,
    finish_reason: str | None = None,
    aborted: bool = False,
    timestamp: str | None = None,
) -> list[dict[str, object]]:
    """构造一轮的两条记录（user + assistant，时间戳共享）。"""
    turn_timestamp = timestamp or _utc_now_iso()
    return [
        user_message(query, timestamp=turn_timestamp),
        assistant_message(
            content=content,
            thinking=thinking,
            references=references,
            intent=intent,
            placeholder=placeholder,
            message=message,
            finish_reason=finish_reason,
            aborted=aborted,
            timestamp=turn_timestamp,
        ),
    ]


def _load_document(path: Path) -> dict[str, object]:
    """读取并校验 session 文档；不存在返回空文档（合法空态）。"""
    if not path.is_file():
        return {"version": SESSION_VERSION, "messages": []}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SessionCorruptError("总控台会话文件不是合法 JSON") from exc
    if not isinstance(raw, dict):
        raise SessionCorruptError("总控台会话文件顶层必须是对象")
    messages = raw.get("messages")
    if not isinstance(messages, list):
        raise SessionCorruptError("总控台会话文件的 messages 必须是数组")
    for index, item in enumerate(messages):
        if not isinstance(item, dict) or not isinstance(item.get("role"), str):
            raise SessionCorruptError(f"总控台会话文件第 {index + 1} 条消息结构非法")
    version = raw.get("version", SESSION_VERSION)
    if version != SESSION_VERSION:
        raise SessionCorruptError(f"总控台会话文件版本不支持：{version}")
    return {"version": SESSION_VERSION, "messages": list(messages)}


def _atomic_write_text(path: Path, text: str) -> None:
    """同目录临时文件 + ``fsync`` + ``os.replace``（与 config.json 同口径）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle_fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(handle_fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def load_messages(profile: str) -> list[dict[str, object]]:
    """读取档案 session 消息列表；文件不存在返回空列表。"""
    with _LOCK:
        document = _load_document(session_path(profile))
        return [dict(item) for item in document["messages"]]  # type: ignore[arg-type]


def append_messages(profile: str, messages: Sequence[Mapping[str, object]]) -> None:
    """原子追加若干消息记录；任何失败都不会破坏既有文件。"""
    if not messages:
        return
    with _LOCK:
        path = session_path(profile)
        document = _load_document(path)
        existing = document["messages"]
        assert isinstance(existing, list)
        existing.extend(dict(item) for item in messages)
        payload = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
        _atomic_write_text(path, payload)


__all__ = [
    "SESSION_DIRNAME",
    "SESSION_FILENAME",
    "SESSION_VERSION",
    "SessionCorruptError",
    "append_messages",
    "assistant_message",
    "build_turn",
    "load_messages",
    "session_path",
    "user_message",
]