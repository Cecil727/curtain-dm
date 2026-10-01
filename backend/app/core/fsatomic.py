"""core 层文件系统公共设施（复盘 M1/M2 归一单点）。

工具集此前在 ``config.py`` / ``tasks.py`` / ``console/session_store.py`` 各自
持有同形私有实现（``_utc_now_iso`` 三份、``_atomic_write_text`` 两份），本模块是
唯一出处：

- :func:`utc_now_iso`：UTC ISO8601 时间戳（含微秒，同一秒内多条记录排序稳定）；
- :func:`atomic_write_text`：同目录临时文件 + ``fsync`` + ``os.replace`` 原子写
  （任何时刻磁盘上要么是旧内容、要么是完整新内容；统一 UTF-8 无 BOM、``\\n`` 换行，
  架构文档 §五 编码红线）。
- :func:`atomic_write_bytes`：与文本版同口径的**二进制**原子写（D5R1 预设库立绘落盘用；
  ⛔ 调用方不得在别处复刻 ``mkstemp`` + ``os.replace`` 第二份实现）。

⛔ 本模块不 import fastapi、不含 HTTP 概念、不依赖 app 内其它模块（放在 core 而非
db：这是文件系统原语，与 SQLite 无关；任何 core/api 模块都可安全引用，无循环风险）。
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def utc_now_iso() -> str:
    """当前 UTC 时间的 ISO8601 字符串（含微秒，保证同一秒内多条记录排序稳定）。"""
    return datetime.now(timezone.utc).isoformat()


def atomic_write_text(path: Path, text: str) -> None:
    """原子写文本：同目录临时文件 + ``fsync`` + ``os.replace``。

    保证任何时刻磁盘上要么是旧内容、要么是完整新内容（进程被杀也不留半个文件）；
    失败时清理临时文件、目标文件原样保留。统一 ``utf-8`` 无 BOM、``\\n`` 换行。
    """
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


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """原子写二进制：同目录临时文件 + ``fsync`` + ``os.replace``。

    与 :func:`atomic_write_text` 同口径（失败清理临时文件、目标文件原样保留），
    区别只在以 ``wb`` 打开、不做任何编码 / 换行转换——立绘等二进制资产必须走本函数
    （⛔ 绝不用文本原子写承载二进制，那会经 UTF-8 编码把字节改坏）。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    handle_fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(handle_fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


__all__ = ["atomic_write_bytes", "atomic_write_text", "utc_now_iso"]
