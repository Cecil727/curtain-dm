"""总控台 session 持久化（D4R3；架构文档 §4.6 档案制）。

第一期只有一个 canonical 会话：

``<data_dir>/save/<档案>/console/session.json``

文件结构（版本化 JSON，正文全文落盘）::

    {
      "version": 1,
      "truncatedBefore": 0,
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
- 保留最近 ``SESSION_MAX_TURNS``（100）轮：读取旧文件及每次写入时按轮截最老，被截条数累计进
  文档顶层 ``truncatedBefore``（int，缺省 0）；读侧 GET 面形状不变。
- 本模块是 core 纯逻辑层：⛔ 不 import fastapi、无 HTTP 状态码。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from app.core import config as config_core

# 复盘 M1/M2：时间戳与原子写归一 fsatomic 单点（保留私有别名，调用点零改动）
from app.core.fsatomic import atomic_write_text as _atomic_write_text
from app.core.fsatomic import utc_now_iso as _utc_now_iso

#: session 目录与文件名（第一期单 canonical 会话，⛔ 不引入客户端 sessionId）
SESSION_DIRNAME: Final[str] = "console"
SESSION_FILENAME: Final[str] = "session.json"

#: 文件结构版本（结构变更时由读写两侧显式迁移，⛔ 不静默猜测旧结构）
SESSION_VERSION: Final[int] = 1

#: 可查看、搜索的历史保留 100 轮；模型上下文仍独立使用最近 6 轮。
SESSION_MAX_TURNS: Final[int] = 100
SESSION_MAX_MESSAGES: Final[int] = SESSION_MAX_TURNS * 2

#: D9R6：按完整 user/assistant 轮裁剪，不改 settings 契约。
HISTORY_MAX_TURNS: Final[int] = 6
HISTORY_MAX_CHARACTERS: Final[int] = 6000

#: session 文件的读改写进程内串行锁（同一档案多任务完成时避免丢追加）
_LOCK: Final[threading.RLock] = threading.RLock()


class SessionCorruptError(RuntimeError):
    """session.json 存在但不是本模块可识别的结构。"""


class SessionConflictError(ValueError):
    """最新一轮已变化，拒绝用过期回答覆盖当前会话。"""


def _trim_document(document: dict[str, object]) -> bool:
    """按 user 起始边界保留最近 100 轮，禁止把一轮切成两半。"""
    messages = document["messages"]
    assert isinstance(messages, list)
    starts = [index for index, item in enumerate(messages) if item.get("role") == "user"]
    cutoff = starts[-SESSION_MAX_TURNS] if len(starts) > SESSION_MAX_TURNS else 0
    if cutoff == 0:
        return False
    del messages[:cutoff]
    document["truncatedBefore"] = int(document["truncatedBefore"]) + cutoff
    return True


def _write_document(path: Path, document: dict[str, object]) -> None:
    _atomic_write_text(path, json.dumps(document, ensure_ascii=False, indent=2) + "\n")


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
        return {"version": SESSION_VERSION, "messages": [], "truncatedBefore": 0}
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
        # 复盘 D4-S3：轻量预检与响应模型（api 层 ConsoleSessionMessage）对齐——
        # timestamp 必有、常见字段类型正确；防「半合法」文件穿透 core 层后在
        # api 层触发 ResponseValidationError 裸 500。**最终裁定** = api/console.py
        # 的 model_validate（与契约模型同源、零漂移），本处只把错误定位提前。
        timestamp = item.get("timestamp")
        if not isinstance(timestamp, str) or not timestamp:
            raise SessionCorruptError(
                f"总控台会话文件第 {index + 1} 条消息缺少合法 timestamp"
            )
        content = item.get("content")
        if content is not None and not isinstance(content, str):
            raise SessionCorruptError(
                f"总控台会话文件第 {index + 1} 条消息正文类型非法"
            )
        references = item.get("references")
        if references is not None and not isinstance(references, list):
            raise SessionCorruptError(
                f"总控台会话文件第 {index + 1} 条消息 references 类型非法"
            )
    version = raw.get("version", SESSION_VERSION)
    if version != SESSION_VERSION:
        raise SessionCorruptError(f"总控台会话文件版本不支持：{version}")
    # 申报（复盘 C5③ + 幕间包 H 改写）：写回只保留 version/messages/truncatedBefore
    # 三个顶层键——v1 写入方只产这三键（消息条数上限 SESSION_MAX_MESSAGES，被截最老
    # 条数累计进 truncatedBefore），丢弃其它未知顶层键是**有意归一**；结构演进由版本
    # 闸口显式迁移（⛔ 不静默猜测）。
    truncated_before = raw.get("truncatedBefore", 0)
    if (
        isinstance(truncated_before, bool)
        or not isinstance(truncated_before, int)
        or truncated_before < 0
    ):
        raise SessionCorruptError("总控台会话文件 truncatedBefore 必须是非负整数")
    return {
        "version": SESSION_VERSION,
        "messages": list(messages),
        "truncatedBefore": truncated_before,
    }


def load_messages(profile: str) -> list[dict[str, object]]:
    """读取档案 session 消息列表；文件不存在返回空列表。"""
    with _LOCK:
        path = session_path(profile)
        document = _load_document(path)
        if _trim_document(document):
            _write_document(path, document)
        return [dict(item) for item in document["messages"]]  # type: ignore[arg-type]


def load_history(
    profile: str | None,
    *,
    max_turns: int = HISTORY_MAX_TURNS,
    max_characters: int = HISTORY_MAX_CHARACTERS,
    exclude_task_id: str | None = None,
    exclude_last_timestamp: str | None = None,
) -> list[dict[str, str]]:
    """读取任务档案的最近完整轮，仅投影 role/content；不缓存、不读 activeProfile。

    当前 session 无 taskId，runner 必须在本轮任何落盘之前调用；若记录带
    taskId，调用方也可显式排除该任务。残缺轮不与其它轮拼接。字符预算仅计
    历史正文的 Python len，不含模板、思维链与依据；超限从最旧整轮丢弃。
    """
    if profile is None or max_turns <= 0 or max_characters <= 0:
        return []
    meta = config_core.resolve_profile_path(profile, config_core.PROFILE_META_FILENAME)
    with _LOCK:
        if not meta.is_file():
            return []
        records = load_messages(profile)
    turns: list[list[dict[str, str]]] = []
    pending: dict[str, object] | None = None
    for record in records:
        if record.get("role") == "user":
            pending = record
            continue
        user, pending = pending, None
        if user is None or record.get("role") != "assistant":
            continue
        if exclude_last_timestamp is not None and record.get("timestamp") == exclude_last_timestamp:
            continue
        if exclude_task_id is not None and any(
            item.get("taskId") == exclude_task_id for item in (user, record)
        ):
            continue
        if not all(isinstance(item.get("content"), str) for item in (user, record)):
            continue
        turns.append([
            {"role": str(item["role"]), "content": str(item["content"])}
            for item in (user, record)
        ])
    turns = turns[-max_turns:]
    characters = sum(len(item["content"]) for turn in turns for item in turn)
    while turns and characters > max_characters:
        characters -= sum(len(item["content"]) for item in turns.pop(0))
    return [item for turn in turns for item in turn]


def append_messages(profile: str, messages: Sequence[Mapping[str, object]]) -> None:
    """原子追加若干消息记录；任何失败都不会破坏既有文件。

    追加后超过 :data:`SESSION_MAX_TURNS` 时整轮截最老，被截消息条数
    累计进文档顶层 ``truncatedBefore``。
    """
    if not messages:
        return
    with _LOCK:
        path = session_path(profile)
        document = _load_document(path)
        existing = document["messages"]
        assert isinstance(existing, list)
        existing.extend(dict(item) for item in messages)
        _trim_document(document)
        _write_document(path, document)


def require_latest_turn(profile: str, query: str, timestamp: str) -> None:
    """验证刷新目标仍是最新完整轮；同时校验提问，避免串轮覆盖。"""
    with _LOCK:
        messages = load_messages(profile)
        if (len(messages) < 2 or messages[-2].get("role") != "user"
                or messages[-1].get("role") != "assistant"
                or messages[-2].get("content") != query
                or messages[-1].get("timestamp") != timestamp):
            raise SessionConflictError("会话已更新，请重新读取后再刷新最新回答。")


def replace_latest_turn(
    profile: str, timestamp: str, messages: Sequence[Mapping[str, object]],
) -> None:
    """成功后原子替换最新回答；保留原提问，不追加第二轮。"""
    if len(messages) != 2:
        raise ValueError("替换回答必须提供完整的一轮")
    with _LOCK:
        require_latest_turn(profile, str(messages[0]["content"]), timestamp)
        path = session_path(profile)
        document = _load_document(path)
        existing = document["messages"]
        assert isinstance(existing, list)
        existing[-1] = dict(messages[-1])
        _write_document(path, document)


def delete_latest_turn(profile: str, timestamp: str) -> None:
    """按回答标识删除最新完整轮，保留之后可能存在的未配对输入。"""
    with _LOCK:
        path = session_path(profile)
        document = _load_document(path)
        messages = document["messages"]
        assert isinstance(messages, list)
        for index in range(len(messages) - 1, 0, -1):
            answer = messages[index]
            if answer.get("role") != "assistant":
                continue
            if answer.get("timestamp") == timestamp and messages[index - 1].get("role") == "user":
                del messages[index - 1:index + 1]
                _write_document(path, document)
                return
            break
        raise SessionConflictError("这条回答已不再是最新完整问答，请重新读取会话。")


__all__ = [
    "SESSION_DIRNAME",
    "SESSION_FILENAME",
    "SESSION_MAX_MESSAGES",
    "SESSION_MAX_TURNS",
    "HISTORY_MAX_TURNS",
    "HISTORY_MAX_CHARACTERS",
    "SESSION_VERSION",
    "SessionCorruptError",
    "SessionConflictError",
    "require_latest_turn",
    "replace_latest_turn",
    "delete_latest_turn",
    "append_messages",
    "assistant_message",
    "build_turn",
    "load_messages",
    "load_history",
    "session_path",
    "user_message",
]
