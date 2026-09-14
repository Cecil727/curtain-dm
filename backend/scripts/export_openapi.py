"""导出后端 OpenAPI schema → ``backend/openapi.json``（**不启动服务**）。

本文件是 ``scripts/gen-api.ps1`` 的**第一环**，全链路：

    1. ``uv run scripts/export_openapi.py``                       ← 本文件：Pydantic → openapi.json
    2. ``pnpm.cmd --dir frontend run gen-api``                    → openapi-typescript → schema.d.ts
    3. gen-api.ps1 校验 schema.d.ts 已刷新（mtime / 生成器标记）

设计要点：

- **不起 uvicorn、不占端口**：直接 ``import app.main`` 拿 ``app.openapi()``，
  避免构建期派生常驻进程（架构文档 §2.1 的固定端口 8756 留给运行时）。
- 显式 ``sys.path`` 注入 backend 目录：``uv run scripts/xxx.py`` 的 ``sys.path[0]`` 是
  ``backend/scripts/`` 而非 cwd，不注入则 ``import app.main`` 必失败；
  注入后本脚本与 cwd 无关，从仓库根或 backend/ 调用结果一致。
- 落盘 ``encoding="utf-8"``、无 BOM（Windows 编码红线，架构文档 §五）。

用法（cwd = ``backend/``）::

    uv run scripts/export_openapi.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

#: backend/ 目录（本文件位于 backend/scripts/ 下）；同时用作 import 根与产物落点。
BACKEND_DIR = Path(__file__).resolve().parent.parent

#: 产物路径：契约中间件，供 openapi-typescript 消费，入库（⛔ 只由本脚本产生，禁手改）。
OUTPUT_PATH = BACKEND_DIR / "openapi.json"


def export_openapi() -> Path:
    """把 ``app.openapi()`` 结果写入 ``backend/openapi.json``，返回写入路径。

    Returns:
        实际写入的文件路径。

    Raises:
        ImportError: ``app.main`` 无法导入（例如缺少依赖，需先 ``uv sync``）。
        OSError: 产物写入失败。
    """
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    from app.main import app  # 延迟导入：先补齐 sys.path，再触碰应用包

    schema = app.openapi()
    # ensure_ascii=False：中文 summary/description 原样落盘，便于人工 review 契约 diff
    payload = json.dumps(schema, ensure_ascii=False, indent=2) + "\n"
    OUTPUT_PATH.write_text(payload, encoding="utf-8", newline="\n")
    return OUTPUT_PATH


def main() -> int:
    """CLI 入口：导出 schema 并打印单行自检信息（供 gen-api.ps1 与人工核对）。"""
    # Windows 控制台默认 cp936：显式把 stdout 固定为 UTF-8，避免脚本链日志出现乱码
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    try:
        path = export_openapi()
    except Exception as exc:  # noqa: BLE001 - CLI 边界：任何失败都以退出码 1 报给脚本链
        print(f"[export_openapi] 失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    size = path.stat().st_size
    print(f"[export_openapi] OK -> {path} ({size} bytes, UTF-8 no BOM, 未启动服务)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
