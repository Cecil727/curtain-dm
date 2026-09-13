"""《帷幕》后端 sidecar 入口（PyInstaller 打包入口）。

- dev：Rust 壳直接执行 `uv run uvicorn app.main:app --host 127.0.0.1 --port 8756`，不走本文件；
- prod：PyInstaller onedir 产物 `curtain-backend.exe` 由 Tauri externalBin 拉起，入口即本文件。

本文件只做「把 FastAPI app 跑在固定回环端口上」这一件事（架构文档 §2.1），不含业务逻辑。
"""

from __future__ import annotations

import multiprocessing

import uvicorn

from app.main import app

# 固定端口：仅回环，不对外；端口策略（占用即报错，不静默换端口）由 Rust 壳负责。
HOST = "127.0.0.1"
PORT = 8756


def main() -> None:
    """启动 uvicorn（单进程；日志走 stdout/stderr，由 Rust 壳重定向到日志文件）。"""
    # PyInstaller（Windows）下防止子进程重复拉起主程序（后续 faster-whisper 等多进程场景）
    multiprocessing.freeze_support()
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
