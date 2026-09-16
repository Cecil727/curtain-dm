"""LLM 模块 router（``/api/llm``）：端点探活（架构文档 §4.2 / PRD §1.5）。

职责边界：

- 本文件是 **HTTP 门面**：请求 / 响应契约、错误码映射、把 core 层的
  :class:`~app.core.llm.ProbeOutcome` 投影成 HTTP 契约；LLM 调用逻辑一律走
  ``app.core.llm``（core 层 ⛔ 不含 HTTP 概念）。
- ``main.py`` 只做一行聚合注册（架构文档 §4.1）。
- **本轮边界（监督方定案）**：chat 流式的 HTTP 端点**不在本轮**——按架构 §2.2 它将骑
  R3 统一任务模型（POST 创建任务 → GET events 走 EventSource）。本轮交付 core 层流式
  能力 + **SSE 事件契约定死**（见 ``app/core/llm/client.py`` 模块 docstring）+ 本文件
  的 ``POST /api/llm/probe``。
- 设置页 / 归档策略 UI 亦不在本轮（R3 前端包）。

探活**恒 200**：探活失败是业务结果（``ProbeResult.ok=false`` + ``errorCode``），不是 HTTP
错误——vault 页【测试】按钮直接消费结果渲染绿勾 / 红色告警（PRD 待确认 #30）。只有**请求体
非法**（``page`` 不在枚举内）才返回 422，且沿用 R1 的顶层 ``{errorCode, message}`` 错误体。

「恒 200」是**绝对契约**（L1 实机验收后加固）：处理器最外层还挂了一张 catch-all 网，
任何未被 :class:`~app.core.llm.LlmError` 覆盖的意外异常（内建 ``UnicodeEncodeError``、
第三方库内部错误等）也转成 ``ProbeResult(ok=false, errorCode=LLM_UPSTREAM_ERROR)`` + 200，
只把**异常类型 + 脱敏摘要**写日志（⛔ 不 ``exc_info=True``：traceback 可能内嵌带凭据的对象）。
``asyncio.CancelledError`` 继承 ``BaseException``，**原样上抛**（⛔ 不吞取消信号）。

API Key 红线（架构文档 §一 红线 #4）：Key 读取唯一入口是
:func:`app.core.config.resolve_endpoint_config`（``global`` 目标例外说明见
:func:`_resolve_probe_endpoint`）；任何响应 / 日志 / 异常消息都不出现明文 Key。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

# 契约模型复用 R1 声明的 ApiErrorResponse（架构 §4.1 禁的是「模块间互相依赖实现」；
# 这是**响应契约模型**，复用同一份可保证 OpenAPI components 里只有一个同名 schema，
# 避免两处同名模型各自漂移）。
from app.api.modules.system import ApiErrorResponse
from app.core import config as config_core
from app.core.llm import (
    ERROR_CODE_UPSTREAM_ERROR,
    LlmClient,
    LlmError,
    ProbeOutcome,
    sanitize_message,
)

#: 本模块 logger（探活意外异常的服务端留痕；⛔ 只记类型 + 脱敏摘要）
_LOGGER = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 错误码与常量
# ---------------------------------------------------------------------------

#: 请求体非法（与 R1 system.py 同款顶层错误码）
ERROR_CODE_CONFIG_INVALID = "CONFIG_INVALID"

#: 探活目标：全局那一套配置
PROBE_PAGE_GLOBAL = "global"

ProbePage = Literal["global", "play", "prepare"]
"""探活目标（与 PRD F-01-4 的「全局 / 分页面」配置结构一一对应）。"""

_CAMEL_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

_API_PREFIX = "/api/llm"


class ProbeRequest(BaseModel):
    """``POST /api/llm/probe`` 请求体（``page`` 省略时探活全局配置）。"""

    model_config = _CAMEL_CONFIG

    page: ProbePage = Field(
        default=PROBE_PAGE_GLOBAL,
        description="探活目标：global（全局配置）/ play / prepare（分页面配置）",
    )


class ProbeResult(BaseModel):
    """``POST /api/llm/probe`` 响应契约（**恒 200**，失败也是业务结果）。"""

    model_config = _CAMEL_CONFIG

    ok: bool = Field(description="探活是否成功（成功 = 上游返回了合法响应）")
    error_code: str | None = Field(
        default=None,
        description=(
            "失败原因码（五码之一）：LLM_NOT_CONFIGURED / LLM_INVALID_KEY / "
            "LLM_INSUFFICIENT_BALANCE / LLM_NETWORK_ERROR / LLM_UPSTREAM_ERROR；成功为 null"
        ),
    )
    message: str | None = Field(
        default=None,
        description="中文说明（成功为 null；⛔ 永不包含 API Key 明文）",
    )
    latency_ms: int = Field(description="探活耗时（毫秒，含建连与解析）")


def _error_response(status_code: int, error_code: str, message: str) -> JSONResponse:
    """构造统一错误响应（顶层 ``errorCode`` / ``message``，不套 ``detail`` 壳）。"""
    payload = ApiErrorResponse(error_code=error_code, message=message)
    return JSONResponse(status_code=status_code, content=payload.model_dump(by_alias=True))


def _describe_request_error(exc: RequestValidationError) -> str:
    """把框架 422 详情压成一行中文说明（只给字段路径 + 错误类型，不回显输入值）。"""
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ())) or "body"
        parts.append(f"{location}：{error.get('msg', '取值非法')}")
    return "请求体不符合契约（" + "；".join(parts) + "）" if parts else "请求体不符合契约"


class _LlmApiRoute(APIRoute):
    """本模块专用路由类：把框架 422 统一成 ``ApiErrorResponse``（沿用 R1 范式）。

    为什么不像 ``system.py`` 那样用模块内业务异常：本模块只有一类业务结果（ProbeResult），
    连「业务异常 → 错误体」的转换都不需要，因此只需覆盖框架 422 一条路径。
    """

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        """包一层处理器，把请求体校验失败转成顶层 ``{errorCode, message}``。"""
        original_handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await original_handler(request)
            except RequestValidationError as exc:
                return _error_response(
                    422, ERROR_CODE_CONFIG_INVALID, _describe_request_error(exc)
                )

        return wrapped


router = APIRouter(prefix=_API_PREFIX, tags=["llm"], route_class=_LlmApiRoute)


def _resolve_probe_endpoint(page: str) -> config_core.LlmEndpointConfig | None:
    """把探活目标解析成端点配置（**Key 读取唯一出口**，⛔ 零回退）。

    - ``play`` / ``prepare``：走 :func:`app.core.config.resolve_endpoint_config`——
      global 模式恒返回全局配置；per_page 模式该页未配置返回 ``None``（**绝不回退**），
      由 :meth:`LlmClient.probe` 报 ``LLM_NOT_CONFIGURED``。
    - ``global``：探活语义是「测全局那一套配置」，而 ``resolve_endpoint_config`` 的入参
      只接受页面键（``play`` / ``prepare``，未知页面抛 ``ValueError``），因此这里直接读
      ``llm.global_``——**同一个 core 配置出口、同一条零回退原则**（不 merge、不挑选、
      不因模式而改变目标）。

    Args:
        page: 已通过 :data:`ProbePage` 校验的探活目标。

    Returns:
        端点配置（含明文 Key，仅进程内使用）或 ``None``（该目标未配置）。
    """
    if page == PROBE_PAGE_GLOBAL:
        return config_core.load_config().llm.global_
    return config_core.resolve_endpoint_config(page)


def _build_client(
    endpoint: config_core.LlmEndpointConfig | None, page: str
) -> LlmClient:
    """构造探活客户端（**测试接缝**：pytest 用 monkeypatch 替换本函数注入 MockTransport）。

    Args:
        endpoint: 端点配置或 ``None``。
        page: 探活目标标签（错误文案用）。

    Returns:
        可直接 ``await .probe()`` 的 :class:`LlmClient`。
    """
    return LlmClient(endpoint, page=page)


def _elapsed_ms(started: float) -> int:
    """自 ``time.perf_counter()`` 起点到现在的毫秒数（不小于 0；catch-all 路径同样给耗时）。"""
    return max(0, round((time.perf_counter() - started) * 1000))


@router.post(
    "/probe",
    response_model=ProbeResult,
    summary="LLM 端点探活（测试连接）",
    description=(
        "调一次最小接口（max_tokens=1 + 消息 ping）验证端点可用性。"
        "**恒 200**：失败通过 `ok=false` + `errorCode`（五码之一）返回，供 UI 直接渲染。"
        "总超时 8s 且不重试（秒级返回）。"
    ),
    responses={
        422: {
            "model": ApiErrorResponse,
            "description": "请求体非法（page 不在 global/play/prepare 内，errorCode=CONFIG_INVALID）",
        }
    },
)
async def probe_llm(payload: ProbeRequest) -> ProbeResult:
    """``POST /api/llm/probe``：探活指定目标的 LLM 端点（**恒 200**，不抛 HTTP 错误）。

    Args:
        payload: 探活目标（``global`` / ``play`` / ``prepare``，默认 ``global``）。

    Returns:
        :class:`ProbeResult`：正常探活结果，或 catch-all 网兜住的内部错误结果
        （``ok=false`` + ``LLM_UPSTREAM_ERROR``，message 已脱敏）。

    Raises:
        asyncio.CancelledError: 请求被取消时原样上抛（⛔ 不由 catch-all 吞掉）。
    """
    started = time.perf_counter()
    endpoint: config_core.LlmEndpointConfig | None = None
    try:
        endpoint = _resolve_probe_endpoint(payload.page)
        outcome: ProbeOutcome = await _build_client(endpoint, payload.page).probe()
    except LlmError as exc:
        # core 层已分类的业务失败（正常路径不会走到：probe() 自己就把 LlmError 转成结果）
        return ProbeResult(
            ok=False,
            error_code=exc.code,
            message=exc.message,
            latency_ms=_elapsed_ms(started),
        )
    except Exception as exc:  # noqa: BLE001 - 「恒 200」契约的兜底网（见模块 docstring）
        # 注意：`except Exception` 抓不到 `asyncio.CancelledError`（BaseException 子类），
        # 取消信号因此保持原样上抛；这里只兜真正的意外异常。
        secret = None if endpoint is None else endpoint.api_key
        summary = sanitize_message(str(exc), secret=secret) or "无细节"
        _LOGGER.warning("probe 内部异常：%s：%s", type(exc).__name__, summary)
        return ProbeResult(
            ok=False,
            error_code=ERROR_CODE_UPSTREAM_ERROR,
            message=f"探活内部错误（{type(exc).__name__}）：{summary}",
            latency_ms=_elapsed_ms(started),
        )
    return ProbeResult(
        ok=outcome.ok,
        error_code=outcome.error_code,
        message=outcome.message,
        latency_ms=outcome.latency_ms,
    )


__all__ = [
    "ERROR_CODE_CONFIG_INVALID",
    "PROBE_PAGE_GLOBAL",
    "ProbePage",
    "ProbeRequest",
    "ProbeResult",
    "probe_llm",
    "router",
]
