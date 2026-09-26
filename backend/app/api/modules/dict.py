"""资源字典 HTTP 面（``/api/dict``）：F-02-1 叙事化重写（排期 D4R1 拍板 #6）。

职责边界与错误体范式同 ``system.py`` / ``tasks.py``（顶层 ``{errorCode, message}``）。

端点：``POST /api/dict/rewrite``（**同步、非流式** ``chat()`` 单次调用）

- 入参 ``{text: 非空 ≤8000 字, hint?: str}``；出参 ``{narrative, dmReminder}``；
- ``narrative`` = 可念给玩家的叙事化文本（**规则语义与数值不得改变**）；
  ``dmReminder`` = 主持人视角提醒；⛔ **不回显原文**；
- 端点配置 = 开团页既有 page 键（``play``，PRD F-01-4 双模式）；
  ``max_tokens`` = ``generation.consoleMaxTokens``（⛔ 不新增第三个配置键）；
- **LLM 错误 → 五码顶层错误体**（同步形态）。HTTP 状态映射（本轮申报口径，
  按上游语义取最近似状态；前端 ``errors.ts`` 按 ``errorCode`` 分支，不依赖状态码）：

  ========================= ========
  code                      HTTP
  ========================= ========
  ``LLM_NOT_CONFIGURED``    409
  ``LLM_INVALID_KEY``       401
  ``LLM_INSUFFICIENT_BALANCE`` 402
  ``LLM_NETWORK_ERROR``     502
  ``LLM_UPSTREAM_ERROR``    502
  ========================= ========

  模型输出不符合 ``{narrative, dmReminder}`` JSON 契约同样归 ``LLM_UPSTREAM_ERROR``（502，
  ⛔ 不静默把整段文本当 narrative）。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Final

from fastapi import APIRouter, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.api.modules.system import ERROR_CODE_CONFIG_INVALID, ApiErrorResponse
from app.core import config as config_core
from app.core.console import rewrite as rewrite_core
from app.core.console.error_codes import ERROR_CODE_DICT_INVALID
from app.core.console.knowledge import MAX_REWRITE_CHARS
from app.core.llm import (
    ERROR_CODE_INSUFFICIENT_BALANCE,
    ERROR_CODE_INVALID_KEY,
    ERROR_CODE_NETWORK_ERROR,
    ERROR_CODE_NOT_CONFIGURED,
    ERROR_CODE_UPSTREAM_ERROR,
    LlmClient,
    LlmError,
    sanitize_message,
)

_CAMEL_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

_API_PREFIX = "/api/dict"

#: 叙事化重写使用的页面端点键（开团页既有键）
DICT_REWRITE_PAGE: Final[str] = "play"

_VALIDATION_ERROR_CODES: dict[str, str] = {
    f"{_API_PREFIX}/rewrite": ERROR_CODE_DICT_INVALID,
}

#: 五码 → HTTP 状态（见模块 docstring 的申报口径）
_HTTP_STATUS_BY_LLM_CODE: Final[dict[str, int]] = {
    ERROR_CODE_NOT_CONFIGURED: 409,
    ERROR_CODE_INVALID_KEY: 401,
    ERROR_CODE_INSUFFICIENT_BALANCE: 402,
    ERROR_CODE_NETWORK_ERROR: 502,
    ERROR_CODE_UPSTREAM_ERROR: 502,
}


class DictRewriteRequest(BaseModel):
    """``POST /api/dict/rewrite`` 请求体。"""

    model_config = _CAMEL_CONFIG

    text: str = Field(
        min_length=1,
        max_length=MAX_REWRITE_CHARS,
        description="待叙事化的条文 / 法术 / 物品说明（非空，≤8000 字）",
    )
    hint: str | None = Field(
        default=None,
        description="主持人附加提示（可选；空白串按未提供处理）",
    )

    @field_validator("text")
    @classmethod
    def _reject_blank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空")
        return value

    @field_validator("hint")
    @classmethod
    def _normalize_hint(cls, value: str | None) -> str | None:
        """空白 hint 归一成未提供（⛔ 不把它当有效提示塞进 prompt）。"""
        if value is None:
            return None
        return value if value.strip() else None


class DictRewriteResponse(BaseModel):
    """``POST /api/dict/rewrite`` 响应契约（⛔ 不回显原文）。"""

    model_config = _CAMEL_CONFIG

    narrative: str = Field(description="可念给玩家的叙事化文本（规则语义与数值不变）")
    dm_reminder: str = Field(description="主持人视角提醒（判定要点 / 易错点）")


class _ApiError(Exception):
    """模块内业务错误：由 :class:`_DictApiRoute` 统一转成 ``ApiErrorResponse``。"""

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
    """把框架 422 详情压成一行中文说明（只给字段路径 + 错误类型，不回显正文）。"""
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ())) or "body"
        parts.append(f"{location}：{error.get('msg', '取值非法')}")
    return "请求体不符合契约（" + "；".join(parts) + "）" if parts else "请求体不符合契约"


class _DictApiRoute(APIRoute):
    """本模块专用路由类：统一 422（DICT_INVALID）与 config 损坏（500 CONFIG_INVALID）。"""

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
                    request.url.path, ERROR_CODE_DICT_INVALID
                )
                return _error_response(422, error_code, _describe_request_error(exc))
            except config_core.ConfigCorruptError as exc:
                return _error_response(
                    500,
                    ERROR_CODE_CONFIG_INVALID,
                    f"配置文件损坏或与当前版本不兼容，请检查数据目录下的 config.json（{exc}）",
                )

        return wrapped


def _build_client(
    endpoint: config_core.LlmEndpointConfig | None, page: str
) -> LlmClient:
    """LLM 客户端工厂（**测试接缝**：monkeypatch 本函数注入 MockTransport / 假客户端）。"""
    return LlmClient(endpoint, page=page)


router = APIRouter(prefix=_API_PREFIX, tags=["dict"], route_class=_DictApiRoute)


@router.post(
    "/rewrite",
    response_model=DictRewriteResponse,
    summary="叙事化重写（F-02-1）",
    description=(
        "把规则条文重写成「可直接念给玩家」的叙事化文本 + 主持人视角提醒（非流式单次调用）。"
        "规则语义与数值不变，⛔ 不回显原文。请求体非法 → 422 `DICT_INVALID`；"
        "LLM 失败 → 五码顶层错误体（`LLM_NOT_CONFIGURED` / `LLM_INVALID_KEY` / "
        "`LLM_INSUFFICIENT_BALANCE` / `LLM_NETWORK_ERROR` / `LLM_UPSTREAM_ERROR`）。"
    ),
    responses={
        401: {"model": ApiErrorResponse, "description": "Key 无效（LLM_INVALID_KEY）"},
        402: {"model": ApiErrorResponse, "description": "余额不足（LLM_INSUFFICIENT_BALANCE）"},
        409: {"model": ApiErrorResponse, "description": "端点未配置（LLM_NOT_CONFIGURED）"},
        422: {"model": ApiErrorResponse, "description": "请求体非法（DICT_INVALID）"},
        502: {"model": ApiErrorResponse, "description": "网络 / 上游错误（LLM_NETWORK_ERROR / LLM_UPSTREAM_ERROR）"},
    },
)
async def rewrite(payload: DictRewriteRequest) -> DictRewriteResponse:
    """``POST /api/dict/rewrite``：叙事化重写（同步单次 ``chat()`` 调用）。"""
    endpoint = await asyncio.to_thread(
        config_core.resolve_endpoint_config, DICT_REWRITE_PAGE
    )
    app_config = await asyncio.to_thread(config_core.load_config)
    max_tokens = app_config.generation.console_max_tokens
    client = _build_client(endpoint, DICT_REWRITE_PAGE)
    messages = rewrite_core.build_rewrite_messages(payload.text, payload.hint)
    try:
        outcome = await client.chat(messages, max_tokens=max_tokens)  # type: ignore[arg-type]
    except LlmError as exc:
        raise _ApiError(
            _HTTP_STATUS_BY_LLM_CODE.get(exc.code, 502), exc.code, exc.message
        ) from exc
    try:
        parsed = rewrite_core.parse_rewrite_answer(outcome.content)
    except rewrite_core.RewriteFormatError as exc:
        raise _ApiError(
            502,
            ERROR_CODE_UPSTREAM_ERROR,
            sanitize_message(str(exc)) or "上游返回结构异常，无法解析叙事化结果",
        ) from exc
    return DictRewriteResponse(narrative=parsed.narrative, dm_reminder=parsed.dm_reminder)


__all__ = [
    "DICT_REWRITE_PAGE",
    "DictRewriteRequest",
    "DictRewriteResponse",
    "rewrite",
    "router",
]