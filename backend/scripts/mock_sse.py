"""R3 一次性 SSE mock 服务（独立 FastAPI app，绑定 127.0.0.1:8757）。

用途：给前端 SSE 封装（``frontend/src/api/client/sse.ts``）做有界冒烟——
``scripts/smoke-sse.mjs`` 连上来、收到 ≥2 条事件、主动关闭。

⛔ 边界（本轮硬约束，改动时别越界）：
- **不被 ``app.main`` 引用**：主契约（``backend/openapi.json``）里不存在本文件的路由；
- **不进 ``curtain-backend.spec``**：spec 只收 ``sidecar_entry.py`` + ``app`` 包；
- 端口固定 **8757**，与主服务 8756 分离，避免污染真实运行形态；
- 纯开发/验收工具，不承载任何业务逻辑。

端点：
- ``GET /mock/sse``：R3 起按 core/llm 的**四事件契约**推流——
  每 100ms 一条 ``event: thinking``（共 :data:`THINKING_COUNT` 条）→ 每 100ms 一条
  ``event: token``（共 :data:`TOKEN_COUNT` 条）→ 一条 ``event: done``（收尾并结束流）。
  每条事件都带递增 ``id:``（从 1 开始），与 ``app/core/llm/client.py`` 的 SSE 契约同形
  （``data`` 形状：thinking / token = ``{"delta": ...}``；done = ``{"finishReason", "usage"}``）。

  ⚠️ 本轮只做**静态扩展**（改文件、不实跑）：实跑需要常驻 mock 服务，按 R2/R4 的口径
  归监督方 L1；codex 侧只做静态直载断言（errors.ts / sse.ts / http.ts）。

用法（cwd = ``backend/``）::

    uv run scripts/mock_sse.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import AsyncIterator

import uvicorn
from fastapi import FastAPI
from fastapi.responses import StreamingResponse

#: 仅回环 + 独立端口（与主服务 8756 分离）
HOST = "127.0.0.1"
PORT = 8757

#: 思维链条数（冒烟脚本断言「thinking* 先于 token*」用；R3 · PRD v2.11）
THINKING_COUNT = 2

#: 正文条数（冒烟脚本要求「≥2 条事件」）
TOKEN_COUNT = 3

#: 每条事件之间的间隔（秒）
INTERVAL_SECONDS = 0.1

app = FastAPI(title="Curtain SSE Mock (dev only)", version="1.0.1")


async def _event_stream() -> AsyncIterator[str]:
    """按 ``text/event-stream`` 格式产出四事件契约流：thinking* → token* → done。"""
    seq = 0
    for index in range(1, THINKING_COUNT + 1):
        seq += 1
        payload = json.dumps({"delta": f"思考中-{index}"}, ensure_ascii=False)
        yield f"event: thinking\nid: {seq}\ndata: {payload}\n\n"
        await asyncio.sleep(INTERVAL_SECONDS)
    for index in range(1, TOKEN_COUNT + 1):
        seq += 1
        payload = json.dumps({"delta": f"正文-{index}"}, ensure_ascii=False)
        yield f"event: token\nid: {seq}\ndata: {payload}\n\n"
        await asyncio.sleep(INTERVAL_SECONDS)
    seq += 1
    yield f'event: done\nid: {seq}\ndata: {{"finishReason": "stop", "usage": null}}\n\n'


@app.get("/mock/sse", tags=["mock"])
async def mock_sse() -> StreamingResponse:
    """返回一条有限长度的 SSE 流（发完即结束，便于冒烟脚本有界退出）。"""
    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            # 关掉中间层缓冲（Vite/代理可能缓冲流；直连时无影响）
            "X-Accel-Buffering": "no",
        },
    )


def main() -> None:
    """启动 uvicorn（仅开发期使用；由冒烟命令在同一条命令内闭环杀树）。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    main()
