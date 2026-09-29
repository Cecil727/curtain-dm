"""总控台 HTTP 面（``/api/console``）：F-01-2 自由对话入口（排期 D4R1 拍板 #5）。

职责边界：

- 本文件是 **HTTP 门面**：只做任务创建（薄包装 ``TaskManager.create``）与契约校验；
  检索 / prompt / 流式生成全部在 ``app.core.console`` + 任务执行体里（core 层 ⛔ 无 HTTP）。
- SSE **复用既有** ``GET /api/tasks/{id}/events``（⛔ 不做第二套 SSE 面；四事件零转换）。
- 入参校验失败**复用既有** ``TASK_INVALID``（拍板 #4：console 面不新增错误码）。

端点：``POST /api/console/chat`` → 200 ``{taskId}``

- ``query`` 非空 ≤4000 字（PRD 待确认 #3 默认口径）；``topK`` 1..20（默认 8）；
- runner 链：检索（global 恒查 + 档案快照对应的模组库存在时并查）→ 跨库 RRF 合并 Top-8
  → small-to-big 上下文 → 模板 prompt → ``chat_stream``（端点 = 开团页既有 page 键，
  ``max_tokens`` = ``generation.consoleMaxTokens``）；
- **失败路径单一**：任何失败（检索 / 资产 / LLM 五码）都以流内 ``error`` 事件终局，
  ⛔ 创建后拒流（对齐 ``chat`` kind D2R3 口径）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Final

from fastapi import APIRouter, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from pydantic.alias_generators import to_camel

from app.api.modules.system import ERROR_CODE_CONFIG_INVALID, ApiErrorResponse

# 入参校验复用既有 TASK_INVALID（拍板 #4：console 面不新增错误码）
from app.api.modules.tasks import ERROR_CODE_PROFILE_REQUIRED, ERROR_CODE_TASK_INVALID
from app.core import config as config_core
from app.core import tasks as tasks_core
from app.core.console import session_store
from app.core.console.knowledge import DEFAULT_TOP_K, MAX_QUERY_CHARS, MAX_TOP_K, MIN_TOP_K
from app.core.tasks import TaskManager

_CAMEL_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

_API_PREFIX = "/api/console"

#: 本模块的任务 kind（三件套注册在 ``app.core.tasks``）
CONSOLE_CHAT_KIND: Final[str] = "console_chat"

_VALIDATION_ERROR_CODES: dict[str, str] = {
    f"{_API_PREFIX}/chat": ERROR_CODE_TASK_INVALID,
}


class ConsoleChatRequest(BaseModel):
    """``POST /api/console/chat`` 请求体。"""

    model_config = _CAMEL_CONFIG

    query: str = Field(
        min_length=1,
        max_length=MAX_QUERY_CHARS,
        description="主持人提问（非空，≤4000 字）",
    )
    top_k: int = Field(
        default=DEFAULT_TOP_K,
        ge=MIN_TOP_K,
        le=MAX_TOP_K,
        description="检索条数（1..20，默认 8）",
    )

    @field_validator("query")
    @classmethod
    def _reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空")
        return value


class ConsoleChatResponse(BaseModel):
    """``POST /api/console/chat`` 响应契约（SSE 走既有 ``/api/tasks/{id}/events``）。"""

    model_config = _CAMEL_CONFIG

    task_id: str = Field(description="任务 id；订阅 /api/tasks/{taskId}/events 取四事件流")


class ConsoleSessionReference(BaseModel):
    """session 历史里的知识库依据（done.result.references 的四键）。"""

    model_config = _CAMEL_CONFIG

    doc_id: str
    title_path: str | None = None
    score: float
    scope: str


class ConsoleSessionMessage(BaseModel):
    """``GET /api/console/session`` 的单条历史消息。"""

    model_config = _CAMEL_CONFIG

    role: str
    content: str = ""
    thinking: str | None = None
    references: list[ConsoleSessionReference] = Field(default_factory=list)
    intent: str | None = None
    placeholder: bool = False
    message: str | None = None
    finish_reason: str | None = None
    aborted: bool = False
    timestamp: str


class _ApiError(Exception):
    """模块内业务错误：由 :class:`_ConsoleApiRoute` 统一转成 ``ApiErrorResponse``。"""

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
    """把框架 422 详情压成一行中文说明（只给字段路径 + 错误类型，不回显提问正文）。"""
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ())) or "body"
        parts.append(f"{location}：{error.get('msg', '取值非法')}")
    return "请求体不符合契约（" + "；".join(parts) + "）" if parts else "请求体不符合契约"


class _ConsoleApiRoute(APIRoute):
    """本模块专用路由类：统一 422（TASK_INVALID）与 config 损坏（500 CONFIG_INVALID）。"""

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        """包一层处理器，把两类异常转成顶层错误体。"""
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
            except config_core.ProfileRequiredError as exc:
                return _error_response(409, ERROR_CODE_PROFILE_REQUIRED, str(exc))
            except session_store.SessionCorruptError as exc:
                # 语义申报（复盘 C5②）：复用 CONFIG_INVALID 表达「本地数据文件损坏」
                # （session.json）——不新增码红线下取最近似既有分类；message 本身
                # 是会话文案自释，前端不会误导向 API 配置。
                return _error_response(500, ERROR_CODE_CONFIG_INVALID, str(exc))
            except config_core.ConfigCorruptError as exc:
                return _error_response(
                    500,
                    ERROR_CODE_CONFIG_INVALID,
                    f"配置文件损坏或与当前版本不兼容，请检查数据目录下的 config.json（{exc}）",
                )

        return wrapped


def _manager() -> TaskManager:
    """取进程内唯一任务管理器（**测试接缝**：monkeypatch 本函数注入独立实例）。"""
    return tasks_core.get_task_manager()


router = APIRouter(prefix=_API_PREFIX, tags=["console"], route_class=_ConsoleApiRoute)


@router.post(
    "/chat",
    response_model=ConsoleChatResponse,
    summary="总控台自由对话（创建任务）",
    description=(
        "创建 `console_chat` 长任务：检索本机知识库（全局恒查 + 档案快照对应的模组库）→ "
        "拼 prompt → 流式问答。订阅 `/api/tasks/{taskId}/events` 取 "
        "thinking / token / done / error 四事件（⛔ 零转换）；终局 `done.result` 带 "
        "`intent` 与知识库依据。总控台属档案级功能，无激活档案 → 409 `PROFILE_REQUIRED`；"
        "**LLM 未配置 / Key 无效等不在创建阶段拒绝**，一律以流内 error 事件终局。"
        "请求体非法 → 422 `TASK_INVALID`（复用既有码）。"
    ),
    responses={
        409: {
            "model": ApiErrorResponse,
            "description": "无激活模组档案（PROFILE_REQUIRED）",
        },
        422: {"model": ApiErrorResponse, "description": "请求体非法（TASK_INVALID）"},
    },
)
async def console_chat(payload: ConsoleChatRequest) -> ConsoleChatResponse:
    """``POST /api/console/chat``：创建总控台问答任务（档案快照在 create 时读一次）。"""
    try:
        snapshot = _manager().create(
            CONSOLE_CHAT_KIND, {"query": payload.query, "topK": payload.top_k}
        )
    except tasks_core.TaskInvalidError as exc:
        raise _ApiError(422, ERROR_CODE_TASK_INVALID, str(exc)) from exc
    return ConsoleChatResponse(task_id=snapshot.task_id)


@router.get(
    "/session",
    response_model=list[ConsoleSessionMessage],
    summary="读取当前档案的总控台会话",
    description=(
        "经 require_active_profile() 读取 `save/<档案>/console/session.json`；"
        "文件不存在 → 200 空列表；无激活档案 → 409 PROFILE_REQUIRED。"
    ),
    responses={
        409: {
            "model": ApiErrorResponse,
            "description": "无激活模组档案（PROFILE_REQUIRED）",
        }
    },
)
async def get_console_session() -> list[ConsoleSessionMessage]:
    """``GET /api/console/session``：读取当前档案的历史消息（无文件 = 空列表）。"""
    profile = await asyncio.to_thread(config_core.require_active_profile)
    messages = await asyncio.to_thread(session_store.load_messages, profile)
    try:
        return [ConsoleSessionMessage.model_validate(item) for item in messages]
    except ValidationError as exc:
        # 复盘 D4-S3：session.json 消息与响应模型不合（手改 / 结构漂移）→ 归入
        # SessionCorruptError（500 顶层错误体），⛔ 不让 ResponseValidationError
        # 漏出框架裸 500。本处 model_validate 是「会话文件损坏」的**最终裁定**
        # （与契约模型同源零漂移；core 侧 _load_document 只做轻量预检提前定位）。
        raise session_store.SessionCorruptError(
            f"总控台会话文件消息结构与契约不符（{exc.error_count()} 处失败）"
        ) from None


__all__ = [
    "CONSOLE_CHAT_KIND",
    "ConsoleChatRequest",
    "ConsoleChatResponse",
    "ConsoleSessionMessage",
    "ConsoleSessionReference",
    "console_chat",
    "get_console_session",
    "router",
]