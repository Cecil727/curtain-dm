"""任务模块 router（``/api/tasks``）：统一长任务模型（架构文档 §2.2 / §4.4）。

职责边界
--------
- 本文件是 **HTTP 门面**：请求 / 响应契约、错误码映射、SSE 文本序列化、空闲心跳；
  任务本体一律走 ``app.core.tasks``（core 层 ⛔ 不含 HTTP 概念）。
- ``main.py`` 只做一行聚合注册（架构文档 §4.1）。
- 错误体沿用 R1 范式：**顶层** ``{errorCode, message}``（⛔ 不套 ``detail`` 外壳），
  路由类模式与 ``system.py`` / ``llm.py`` 同款——本文件内**复刻**小型路由类，
  ⛔ 不 import ``system.py`` 的私有成员；``ApiErrorResponse`` 是**响应契约模型**，
  与 ``llm.py`` 一样按契约复用（OpenAPI components 里因此只有一份同名 schema）。

四个端点
--------

| 方法 | 路径 | 契约 |
|---|---|---|
| POST | ``/api/tasks`` | ``{kind, params?}`` → ``{taskId, kind, status}``；kind / params 非法 → 422 ``TASK_INVALID`` |
| GET | ``/api/tasks/{id}`` | ``{taskId, kind, status, createdAt, finishedAt}``；内存 miss → business.db 回退；两处都 miss → 404 ``TASK_NOT_FOUND`` |
| GET | ``/api/tasks/{id}/events`` | SSE：先回放缓冲（支持 ``Last-Event-ID`` 续传）再实时 tail；每 15s 一条 ``:`` 注释心跳；终局事件写出后结束响应 |
| POST | ``/api/tasks/{id}/cancel`` | ``{taskId, status}``（幂等）；未知 → 404 ``TASK_NOT_FOUND`` |

SSE 序列化契约（与 ``app/core/llm/client.py`` 的模块 docstring **完全一致**）::

    event: {kind}
    id: {seq}
    data: {json.dumps(data, ensure_ascii=False)}

chat 任务的事件（thinking / token / done / error）**零转换**透传：事件名 = ``event_name``、
id = ``seq``、data 原样序列化，任务层**不改写不包装字段**（红线 4）。

其它口径
--------
- **客户端断连不取消任务**：SSE 生成器被关闭只是结束本响应；取消只走 ``POST /cancel``。
  执行体不受影响（client abort ≠ cancel）。
- **未知 id 的 events 请求返回 404 JSON**（不是 SSE 流）：把「任务不存在」与「流内错误
  事件」两类语义分开，前端不会把 404 当成流的一部分。
- **错误码只允许既有 12 码 + ``TASK_NOT_FOUND`` / ``TASK_INVALID`` + ``PROFILE_REQUIRED``**
  （``PROFILE_REQUIRED`` 为 D3-R3 拍板 #9 的唯一新增，架构 §4.6）：流内错误事件复用
  core/llm 的五码（chat 任务原样透传，**不再新增任务层错误码**）。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Final, Literal

from fastapi import APIRouter, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

# 契约模型复用 R1 声明的 ApiErrorResponse（同 llm.py：Architecture §4.1 禁的是
# 「模块间互相依赖**实现**」，而错误体形状必须全站唯一）
from app.api.modules.system import ERROR_CODE_CONFIG_INVALID, ApiErrorResponse
from app.core import config as config_core
from app.core import tasks as tasks_core
from app.core.tasks import TaskEvent, TaskManager, TaskSnapshot
from app.db.tasks_store import load_task_record

# ---------------------------------------------------------------------------
# 错误码与常量
# ---------------------------------------------------------------------------

#: 任务 id 不存在（404）
ERROR_CODE_TASK_NOT_FOUND: Final[str] = "TASK_NOT_FOUND"

#: 任务类型不在枚举内 / params 形状非法（422）
ERROR_CODE_TASK_INVALID: Final[str] = "TASK_INVALID"

#: 无激活模组档案（409；D3-R3 拍板 #9 本轮**唯一**新增错误码，架构 §4.6）
ERROR_CODE_PROFILE_REQUIRED: Final[str] = "PROFILE_REQUIRED"

#: SSE 空闲心跳间隔（秒）：防空闲断连（客户端自动忽略 ``:`` 注释行）
SSE_HEARTBEAT_SECONDS: Final[float] = 15.0

#: SSE 响应头（关掉中间层缓冲；本地 sidecar 直连时无影响，代理场景防粘连）
SSE_HEADERS: Final[dict[str, str]] = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}

_CAMEL_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

_API_PREFIX = "/api/tasks"

#: 请求体结构非法（kind 不在枚举 / 未知字段 / 字段类型错）时的错误码
_VALIDATION_ERROR_CODES: dict[str, str] = {_API_PREFIX: ERROR_CODE_TASK_INVALID}


class CreateTaskRequest(BaseModel):
    """``POST /api/tasks`` 请求体。

    ``params`` 是**按 kind 各自成形**的自由对象（本轮两种形态，校验在 core 层
    :func:`app.core.tasks.validate_task_params` 里做，⛔ 本模型不猜 kind 的形状）：

    - ``chat``：``{messages: [{role, content}]（非空）, page?: "play"|"prepare"（默认 play）}``
    - ``demo_progress``：``{durationMs?: int（clamp 100..120000，默认 10000）,
      intervalMs?: int（clamp 50..5000，默认 500）, stages?: [str]（非空，默认四段中文阶段名）}``
    - ``console_chat``：``{query: str（非空，≤4000 字）, topK?: int（1..20，默认 8）}；
      **创建时拍快照当前档案**（可为无，⛔ 不强制建档）；
      对外唯一入口 = ``POST /api/console/chat``（D4R1）
    - ``module_ingest``：``{filePaths: [本机绝对路径]（非空，文件或目录；直接罗列的文件
      仅限 .txt/.docx/.pdf）, moduleName?: str（省略 = 主文件名）}``；**创建时锁定激活档案**
      （无激活档案 → 409 ``PROFILE_REQUIRED``）
    """

    model_config = _CAMEL_CONFIG

    kind: Literal["chat", "demo_progress", "module_ingest", "console_chat"] = Field(
        description="任务类型：chat（LLM 流式对话，SSE 契约零转换转发）/ "
        "demo_progress（假长任务进度）/ module_ingest（模组文件投喂向量化，D3-R3）/ "
        "console_chat（总控台检索问答，D4R1；对外唯一入口 = POST /api/console/chat）"
    )
    params: dict[str, Any] | None = Field(
        default=None,
        description="任务参数（按 kind 的形状；省略 = 用默认值）。形状非法 → 422 TASK_INVALID",
    )


class CreateTaskResponse(BaseModel):
    """``POST /api/tasks`` 响应契约。"""

    model_config = _CAMEL_CONFIG

    task_id: str = Field(
        description="任务 id（uuid4 hex；事件流为进程内存态，终局快照可由单查从 db 回退审计）"
    )
    kind: str = Field(description="任务类型")
    status: str = Field(
        description="创建瞬间的状态：pending（已调度）/ running / completed / cancelled / failed"
    )


class TaskInfo(BaseModel):
    """``GET /api/tasks/{id}`` 响应契约。"""

    model_config = _CAMEL_CONFIG

    task_id: str
    kind: str
    status: Literal["pending", "running", "completed", "cancelled", "failed"] = Field(
        description="done.stop/length → completed；done.aborted → cancelled；error → failed"
    )
    created_at: str = Field(description="创建时间（ISO8601 UTC）")
    finished_at: str | None = Field(default=None, description="终局时间（ISO8601 UTC）；未终局为 null")


class CancelTaskResponse(BaseModel):
    """``POST /api/tasks/{id}/cancel`` 响应契约（幂等：重复取消返回同一现状）。"""

    model_config = _CAMEL_CONFIG

    task_id: str
    status: Literal["pending", "running", "completed", "cancelled", "failed"] = Field(
        description="取消后的状态（正常路径为 cancelled）"
    )


class _ApiError(Exception):
    """模块内业务错误：由 :class:`_TasksApiRoute` 统一转成 ``ApiErrorResponse``。"""

    def __init__(self, status_code: int, error_code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message


def _error_response(status_code: int, error_code: str, message: str) -> JSONResponse:
    """构造统一错误响应（顶层 ``errorCode`` / ``message``）。"""
    payload = ApiErrorResponse(error_code=error_code, message=message)
    return JSONResponse(status_code=status_code, content=payload.model_dump(by_alias=True))


def _describe_request_error(exc: RequestValidationError) -> str:
    """把框架 422 详情压成一行中文说明（只给字段路径 + 错误类型，不回显输入值）。"""
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ())) or "body"
        parts.append(f"{location}：{error.get('msg', '取值非法')}")
    return "请求体不符合契约（" + "；".join(parts) + "）" if parts else "请求体不符合契约"


class _TasksApiRoute(APIRoute):
    """本模块专用路由类：把框架 422 与模块内业务错误统一成 ``ApiErrorResponse``。

    与 ``system.py`` 的 ``_SystemApiRoute`` 同款（复刻而非 import：模块间不互相依赖内部
    实现，架构文档 §4.1）。
    """

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        """包一层处理器，把两类异常转成统一错误体。"""
        original_handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await original_handler(request)
            except _ApiError as exc:
                return _error_response(exc.status_code, exc.error_code, exc.message)
            except RequestValidationError as exc:
                error_code = _VALIDATION_ERROR_CODES.get(
                    request.url.path, ERROR_CODE_TASK_INVALID
                )
                return _error_response(422, error_code, _describe_request_error(exc))
            except config_core.ConfigCorruptError as exc:
                # 复盘 S7：module_ingest 创建时读 config 损坏同样统一成顶层错误体
                # （复用 CONFIG_INVALID，⛔ 不新增错误码，OpenAPI 零漂移）。
                return _error_response(
                    500,
                    ERROR_CODE_CONFIG_INVALID,
                    f"配置文件损坏或与当前版本不兼容，请检查数据目录下的 config.json（{exc}）",
                )

        return wrapped


router = APIRouter(prefix=_API_PREFIX, tags=["tasks"], route_class=_TasksApiRoute)


def _manager() -> TaskManager:
    """取进程内唯一任务管理器（**测试接缝**：monkeypatch 本函数注入独立实例）。"""
    return tasks_core.get_task_manager()


def _task_info(snapshot: TaskSnapshot) -> TaskInfo:
    """core 快照 → HTTP 契约（字段名与时间字符串原样透出）。"""
    return TaskInfo(
        task_id=snapshot.task_id,
        kind=snapshot.kind,
        status=snapshot.status,
        created_at=snapshot.created_at,
        finished_at=snapshot.finished_at,
    )


def _db_task_info(task_id: str) -> TaskInfo | None:
    """从业务库终局快照投影 HTTP 契约；无记录返回 ``None``。"""
    record = load_task_record(task_id)
    if record is None:
        return None
    return TaskInfo(
        task_id=record.task_id,
        kind=record.kind,
        status=record.status,  # type: ignore[arg-type] - 表内 CHECK 已限定五状态中的终局三态
        created_at=record.created_at,
        finished_at=record.finished_at,
    )


def _serialize_event(event: TaskEvent) -> str:
    """把一条 core 事件序列化成一整块 SSE 文本（``event`` / ``id`` / ``data`` 三行）。

    ``json.dumps(..., ensure_ascii=False)`` 与 core/llm 契约一致：中文原样输出（不转义）。
    """
    payload = json.dumps(dict(event.data), ensure_ascii=False)
    return f"event: {event.event}\nid: {event.id}\ndata: {payload}\n\n"


def _parse_last_event_id(raw: str | None) -> int | None:
    """解析 ``Last-Event-ID`` 续传游标（缺省 = ``None`` = 从头回放）。

    Raises:
        _ApiError: 头部存在但不是合法整数（422 ``TASK_INVALID``；⛔ 不静默当成 0）。
    """
    if raw is None or not raw.strip():
        return None
    try:
        return int(raw.strip())
    except ValueError:
        raise _ApiError(
            422,
            ERROR_CODE_TASK_INVALID,
            "Last-Event-ID 必须是整数（SSE 续传游标）",
        ) from None


async def _sse_body(
    manager: TaskManager, task_id: str, last_event_id: int | None
) -> AsyncIterator[str]:
    """SSE 响应体：先回放缓冲再实时 tail，空闲每 15s 一条注释心跳。

    - 游标语义 = ``id > last_event_id``（``None`` = 从头）；比缓冲头部更老的游标从头部回放；
    - 写出终局事件（``done`` / ``error``）后立即结束响应（前端据此 ``close()``，不被
      EventSource 的自动重连拖住）；
    - **客户端断连不取消任务**：本生成器被关闭时不做任何清理动作（取消只走 ``/cancel``）。
    """
    cursor = 0 if last_event_id is None else max(0, last_event_id)
    while True:
        try:
            batch = await manager.wait_for_events(
                task_id, last_event_id=cursor, timeout=SSE_HEARTBEAT_SECONDS
            )
        except tasks_core.TaskNotFoundError:
            # 任务记录被 32 上限 FIFO 逐出（或调用方拿到的是过期 id）→ 收流；
            # 客户端若要继续推进度只能重建任务（事件流不落盘，见 core docstring）
            return
        if batch.is_empty:
            if batch.terminal_reached:
                return
            yield ": heartbeat\n\n"
            continue
        for event in batch.events:
            cursor = event.id
            yield _serialize_event(event)
            if event.is_terminal:
                return


@router.post(
    "",
    response_model=CreateTaskResponse,
    summary="创建长任务",
    description=(
        "创建统一长任务（架构 §4.4）并立刻调度执行体：`chat`（LLM 流式对话，SSE 契约"
        "零转换转发；**LLM 未配置 / Key 无效不在创建阶段拒绝**，一律以流内 error 事件终局）、"
        "`demo_progress`（假长任务进度）与 `module_ingest`（模组文件投喂向量化，D3-R3："
        "**创建时锁定激活档案**，无激活档案 → 409 `PROFILE_REQUIRED`）。"
        "kind 不在枚举 / params 形状非法 → 422 `TASK_INVALID`。"
    ),
    responses={
        409: {
            "model": ApiErrorResponse,
            "description": "无激活模组档案（errorCode=PROFILE_REQUIRED；仅 module_ingest）",
        },
        422: {
            "model": ApiErrorResponse,
            "description": "kind 或 params 非法（errorCode=TASK_INVALID）",
        },
    },
)
async def create_task(payload: CreateTaskRequest) -> CreateTaskResponse:
    """``POST /api/tasks``：创建任务，返回 ``{taskId, kind, status}``。"""
    try:
        snapshot = _manager().create(payload.kind, payload.params)
    except tasks_core.TaskInvalidError as exc:
        raise _ApiError(422, ERROR_CODE_TASK_INVALID, str(exc)) from exc
    except config_core.ProfileRequiredError as exc:
        # D3-R3 拍板 #7/#9：module_ingest 创建时无激活档案 → 409（本轮唯一新增错误码）
        raise _ApiError(409, ERROR_CODE_PROFILE_REQUIRED, str(exc)) from exc
    return CreateTaskResponse(
        task_id=snapshot.task_id, kind=snapshot.kind, status=snapshot.status
    )


@router.get(
    "/{task_id}",
    response_model=TaskInfo,
    summary="查询任务状态",
    description=(
        "返回任务快照（含创建 / 终局时间，ISO8601 UTC）。进程内存未命中时回退查询业务库"
        "终局快照，因此任务被 FIFO 逐出或服务重启后仍可审计；两处均未命中 → 404 `TASK_NOT_FOUND`。"
    ),
    responses={
        404: {
            "model": ApiErrorResponse,
            "description": (
                "任务不存在（TASK_NOT_FOUND）；重启 / 逐出后的终局快照仍会先经 db 回退查询"
            ),
        }
    },
)
async def get_task(task_id: str) -> TaskInfo:
    """``GET /api/tasks/{id}``：内存优先、业务库终局快照回退。"""
    try:
        snapshot = _manager().get(task_id)
    except tasks_core.TaskNotFoundError:
        fallback = await asyncio.to_thread(_db_task_info, task_id)
        if fallback is None:
            raise _ApiError(
                404, ERROR_CODE_TASK_NOT_FOUND, f"任务不存在：{task_id}"
            ) from None
        return fallback
    return _task_info(snapshot)


@router.get(
    "/{task_id}/events",
    response_class=StreamingResponse,
    summary="订阅任务事件流（SSE）",
    description=(
        "`text/event-stream`：先回放事件缓冲（支持 `Last-Event-ID` 请求头续传）再实时 push；"
        "空闲每 15s 一条 `:` 注释心跳；写出终局事件（done / error）后结束响应。"
        "**客户端断连不取消任务**（取消只走 POST /cancel）。未知 id → 404 JSON（非 SSE）。"
    ),
    responses={
        200: {
            "description": "SSE 流（事件名 = thinking / token / progress / done / error）",
            "content": {"text/event-stream": {}},
        },
        404: {"model": ApiErrorResponse, "description": "任务不存在（TASK_NOT_FOUND）"},
        422: {"model": ApiErrorResponse, "description": "Last-Event-ID 非法（TASK_INVALID）"},
    },
)
async def stream_task_events(task_id: str, request: Request) -> StreamingResponse:
    """``GET /api/tasks/{id}/events``：SSE 事件流（回放 + 实时 tail + 心跳）。"""
    manager = _manager()
    try:
        manager.get(task_id)  # 未知 id 在开流前拦下 → 404 JSON（不是 SSE）
    except tasks_core.TaskNotFoundError as exc:
        raise _ApiError(404, ERROR_CODE_TASK_NOT_FOUND, str(exc)) from exc
    cursor = _parse_last_event_id(request.headers.get("last-event-id"))
    return StreamingResponse(
        _sse_body(manager, task_id, cursor),
        media_type="text/event-stream",
        headers=dict(SSE_HEADERS),
    )


@router.post(
    "/{task_id}/cancel",
    response_model=CancelTaskResponse,
    summary="取消任务（幂等）",
    description=(
        "取消执行中的任务：底层 `asyncio.Task.cancel()` → 执行体补 `done{finishReason:\"aborted\"}` "
        "→ 状态 `cancelled`。已终局 / 重复取消 = no-op（返回同一现状）。未知 id → 404。"
    ),
    responses={
        404: {"model": ApiErrorResponse, "description": "任务不存在（TASK_NOT_FOUND）"}
    },
)
async def cancel_task(task_id: str) -> CancelTaskResponse:
    """``POST /api/tasks/{id}/cancel``：取消任务（幂等）。"""
    try:
        snapshot = await _manager().cancel(task_id)
    except tasks_core.TaskNotFoundError as exc:
        raise _ApiError(404, ERROR_CODE_TASK_NOT_FOUND, str(exc)) from exc
    return CancelTaskResponse(task_id=snapshot.task_id, status=snapshot.status)


__all__ = [
    "ERROR_CODE_PROFILE_REQUIRED",
    "ERROR_CODE_TASK_INVALID",
    "ERROR_CODE_TASK_NOT_FOUND",
    "SSE_HEARTBEAT_SECONDS",
    "CancelTaskResponse",
    "CreateTaskRequest",
    "CreateTaskResponse",
    "TaskInfo",
    "cancel_task",
    "create_task",
    "get_task",
    "router",
    "stream_task_events",
]
