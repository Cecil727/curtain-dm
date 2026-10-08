"""LLMClient 适配层（core 层，外部模型 API 的唯一出口；架构文档 §2.2 / §4.2）。

职责边界：

- 统一封装 **OpenAI-compatible** 接口（默认 DeepSeek，可配任意兼容端点）：chat completion、
  SSE 流式、超时 / 有界重试、Key 探活。
- ⛔ **无 HTTP 框架逻辑**：不 import fastapi，不知道状态码 / 请求体 / 路由的存在；
  REST 门面一律在 ``app/api/modules/llm.py``（架构文档 §4.1：core 不为单一模块定制）。
- 配置读取唯一入口 = :func:`app.core.config.resolve_endpoint_config`（双模式 global /
  per_page）；**⛔ 不做静默回退**——该页未配置就报 ``LLM_NOT_CONFIGURED``，
  绝不换端点、绝不换模型、绝不降级（红线 2）。

错误码与脱敏见 :mod:`app.core.llm.errors`（五码唯一口径）。

--------------------------------------------------------------------------
SSE 事件契约（**定死**；R3 统一任务模型与前端消费的唯一口径）
--------------------------------------------------------------------------

流式事件一律走**命名事件**（与 ``frontend/src/api/client/sse.ts`` 的
``options.events`` / ``backend/scripts/mock_sse.py`` 的 ``event: xxx`` 约定一致），
每条事件带**递增 ``id:``**（从 1 开始，见 :attr:`LlmStreamEvent.seq`）：

.. code-block:: text

    event: thinking
    id: 1
    data: {"delta": "用户在问本地跑团的…"}

    event: token
    id: 3
    data: {"delta": "帷幕"}

    event: done
    id: 4
    data: {"finishReason": "stop", "usage": {"promptTokens": 12, "completionTokens": 8}}

    event: error
    id: 2
    data: {"errorCode": "LLM_INVALID_KEY", "message": "上游拒绝鉴权（HTTP 401）…"}

四事件表（PRD v2.11「思维链可见性」：允许可见 + 折叠/展开，UI 随 D7/M4）：

| 事件 | data 形状 | 语义 |
|---|---|---|
| ``thinking`` | ``{"delta": "<思维链增量>"}`` | 推理型模型的思维链增量（PRD v2.11 允许前端折叠展示） |
| ``token`` | ``{"delta": "<正文增量>"}`` | 用户可见答案的增量 |
| ``done`` | ``{"finishReason": "stop"\\|"length"\\|"aborted", "usage": {...}\\|null}`` | 终局（正常收尾 / 截断 / 用户取消） |
| ``error`` | ``{"errorCode": "<五码之一>", "message": "<中文说明>"}`` | 终局（LLM 级失败，消息已脱敏） |

契约要点：

1. ``thinking`` / ``token``：``data = {"delta": "<增量文本>"}``（**同构**）；只发非空增量，
   按上游到达顺序逐块产出。两者是**独立事件**、各自占一个 ``id``。
2. ``done``（**终止事件，前端收到即 ``close()``**）：
   ``data = {"finishReason": "stop" | "length" | "aborted", "usage": {...} | null}``。
   ``usage`` 仅在**上游提供**时给出（本层不主动追加 ``stream_options``，避免不支持的
   兼容端点直接 400）；``aborted`` 由 R3 在用户取消时用
   :meth:`LlmStreamEvent.done` + :data:`FINISH_REASON_ABORTED` 构造。
3. ``error``（**终局**）：``data = {"errorCode": "<五码之一>", "message": "<中文说明>"}``。
   流内所有 LLM 级失败（未配置 / 鉴权失败 / 余额不足 / 网络 / 上游错误）都以 error 事件
   收尾并**正常结束迭代**（不抛 :class:`~app.core.llm.errors.LlmError`），消费方只需
   一套分支；``asyncio.CancelledError`` 等非 LLM 级异常照常上抛。
4. 事件顺序：``id`` 严格 +1 递增、无空洞；``thinking`` / ``token`` 均可能出现 0~N 次，
   ``done`` 与 ``error`` 是**唯一两种终局**且互斥、各至多一次（收到任一条即视为流终局）。
   ``thinking* → token* → done`` 是**推理型模型的典型流序，不是断言**——本层按上游到达
   顺序逐块产出，**不假设**阶段严格分离（同一 chunk 两种增量都有时先 thinking 后 token）。
5. ``done`` 与 ``error`` 互斥且各至多一次；收到任一条即视为流终局。

--------------------------------------------------------------------------
超时 / 重试参数表
--------------------------------------------------------------------------

| 场景 | 总超时 | 连接超时 | 重试 |
|---|---|---|---|
| ``chat()`` | :data:`CHAT_TOTAL_TIMEOUT_SECONDS` = 60s（``asyncio.timeout`` 硬上限） | 10s | 仅网络类，≤ :data:`MAX_NETWORK_RETRIES` = 2 次，指数退避 0.5s / 1.0s |
| ``chat_stream()`` | 无总时长上限（长回答合法），读块空闲超时 60s | 10s | 仅**建流阶段**网络类重试 ≤2 次；已出增量后中断不再重试（防重复 token），以 error 事件收尾 |
| ``probe()`` | :data:`PROBE_TOTAL_TIMEOUT_SECONDS` = 8s（秒级返回） | 8s | ⛔ 不重试 |

4xx / 5xx 业务错误**一律不重试**（红线 2：不做静默回退）。

--------------------------------------------------------------------------
上游兼容性备注（R2 实测发现，R3 必读）
--------------------------------------------------------------------------

预制默认模型 ``deepseek-flash`` 是**推理型模型**：它的 SSE chunk 会先在
``choices[0].delta.reasoning_content`` 里流式吐出思维链，之后才在
``choices[0].delta.content`` 里吐**用户可见答案**。本层分别投影成 ``thinking`` 与
``token`` 事件（**两种增量的 delta 形状同构**，前端按事件名区分「思考中」与正文），
思维链**不进用户可见回答**（PRD v2.11：可见性由前端折叠/展开 UI 决定，D7/M4 消费）。

由此带来两条使用约束：

1. **``max_tokens`` 要给足**：思维链与答案**共同**计入 completion tokens。给太小
   （实测 128 对「分三点」类问题就不够）会出现「一个 ``token`` 都没有，直接
   ``done(finishReason="length")``」——契约上完全正确，但用户看不到东西。
   （R3 起 chat 任务的默认上限 = ``config.generation.console_max_tokens`` = 8192。）
2. **首字延迟 ≠ 卡死**：思维链阶段没有 ``token`` 事件，但有 ``thinking`` 事件——
   前端可在等待期用它们渲染「思考中」提示 / 折叠的思维链面板。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal, TypedDict

import httpx

from app.core.llm.reasoning import is_reasoning_message

from app.core import config as config_core
from app.core.llm.errors import (
    ERROR_CODE_NETWORK_ERROR,
    ERROR_CODE_NOT_CONFIGURED,
    ERROR_CODE_UPSTREAM_ERROR,
    LlmError,
    classify_upstream_error,
    describe_upstream_error,
    extract_upstream_message,
    sanitize_message,
)

# ---------------------------------------------------------------------------
# 参数常量（唯一出处；测试直接引用，避免魔法数字漂移）
# ---------------------------------------------------------------------------

#: OpenAI-compatible chat completions 路径（拼在归一后的 base_url 之后）
CHAT_COMPLETIONS_PATH: Final[str] = "/chat/completions"

#: chat 非流式总超时（秒）
CHAT_TOTAL_TIMEOUT_SECONDS: Final[float] = 60.0

#: probe 总超时（秒）：PRD §1.5「测试连接」要求秒级返回
PROBE_TOTAL_TIMEOUT_SECONDS: Final[float] = 8.0

#: 建连超时（秒）：chat / stream 用；probe 直接复用 8s 总超时
CONNECT_TIMEOUT_SECONDS: Final[float] = 10.0

#: 网络类错误的**最大重试次数**（总尝试次数 = 1 + 本值）
MAX_NETWORK_RETRIES: Final[int] = 2

#: 重试退避基数（秒）：第 n 次重试前等待 ``base * 2**n``（0.5s / 1.0s）
RETRY_BACKOFF_BASE_SECONDS: Final[float] = 0.5

#: probe 的最小调用参数（PRD §1.5：调一次最小接口）
PROBE_MAX_TOKENS: Final[int] = 1
PROBE_MESSAGE: Final[str] = "ping"

#: 独立思维链微探测，1 token 探活不能用来判断 reasoning。
DETECT_MESSAGE: Final[str] = "9.11 和 9.9 哪个大？只回答数字。"
DETECT_MAX_TOKENS: Final[int] = 96
DETECT_TOTAL_TIMEOUT_SECONDS: Final[float] = 20.0

#: SSE 终止哨兵
STREAM_DONE_SENTINEL: Final[str] = "[DONE]"

#: 契约里允许的 finishReason 三值
FINISH_REASON_STOP: Final[str] = "stop"
FINISH_REASON_LENGTH: Final[str] = "length"
FINISH_REASON_ABORTED: Final[str] = "aborted"

#: 网络类异常（架构文档 §4.2：连接拒绝 / DNS / 超时；含传输中断）
_NETWORK_ERRORS: Final[tuple[type[Exception], ...]] = (
    httpx.NetworkError,  # ConnectError（拒绝 / DNS）、ReadError、WriteError、CloseError
    httpx.TimeoutException,  # ConnectTimeout / ReadTimeout / WriteTimeout / PoolTimeout
    httpx.RemoteProtocolError,  # 上游半途断连（如「未发完 body 就关闭」）
)

# ---------------------------------------------------------------------------
# 定型对象
# ---------------------------------------------------------------------------


class ChatMessage(TypedDict):
    """OpenAI-compatible 对话消息（角色 + 文本）。"""

    role: str
    content: str


FinishReason = Literal["stop", "length", "aborted"]
"""``done`` 事件的 finishReason 取值（契约定死，⛔ 不扩展）。"""

StreamEventKind = Literal["thinking", "token", "done", "error"]
"""流式事件种类（同时就是 SSE 事件名；四事件契约见模块 docstring）。"""


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """token 用量（camelCase 契约字段在 :meth:`to_data` 里给出）。"""

    prompt_tokens: int
    completion_tokens: int

    def to_data(self) -> dict[str, int]:
        """投影成 ``done`` 事件里的 ``usage`` 形状。"""
        return {
            "promptTokens": self.prompt_tokens,
            "completionTokens": self.completion_tokens,
        }

    @classmethod
    def from_upstream(cls, raw: object) -> TokenUsage | None:
        """从上游 ``usage`` 字段解析；缺失 / 形状不符返回 ``None``（契约允许 null）。"""
        if not isinstance(raw, Mapping):
            return None
        prompt = raw.get("prompt_tokens")
        completion = raw.get("completion_tokens")
        if not isinstance(prompt, int) or not isinstance(completion, int):
            return None
        return cls(prompt_tokens=prompt, completion_tokens=completion)


@dataclass(frozen=True, slots=True)
class LlmStreamEvent:
    """一条 SSE 流式事件（契约见模块 docstring 的「SSE 事件契约」）。

    Attributes:
        seq: 递增序号（从 1 开始），R3 原样写成 SSE ``id:`` 字段。
        kind: 事件种类，同时也是 SSE 事件名（``thinking`` / ``token`` / ``done`` / ``error``）。
        delta: ``thinking`` / ``token`` 事件的增量文本（其余种类为空串）。
        finish_reason: ``done`` 事件的结束原因。
        usage: ``done`` 事件的 token 用量（上游未提供则 ``None``）。
        error_code: ``error`` 事件的五码之一。
        message: ``error`` 事件的中文说明（已脱敏）。
    """

    seq: int
    kind: StreamEventKind
    delta: str = ""
    finish_reason: FinishReason | None = None
    usage: TokenUsage | None = None
    error_code: str | None = None
    message: str | None = None

    @property
    def event_name(self) -> str:
        """SSE 事件名（写 ``event: <name>``）。"""
        return self.kind

    @property
    def data(self) -> dict[str, object]:
        """SSE ``data:`` 的 JSON 载荷（四种形状见模块 docstring 的四事件表）。"""
        if self.kind in ("thinking", "token"):
            return {"delta": self.delta}
        if self.kind == "done":
            return {
                "finishReason": self.finish_reason,
                "usage": None if self.usage is None else self.usage.to_data(),
            }
        return {"errorCode": self.error_code, "message": self.message}

    @classmethod
    def thinking(cls, seq: int, delta: str) -> LlmStreamEvent:
        """构造 ``thinking`` 事件（思维链增量；data 与 ``token`` 同构）。

        Args:
            seq: 递增序号（与 ``token`` 共用同一条计数）。
            delta: 思维链增量文本（本层只发非空增量）。
        """
        return cls(seq=seq, kind="thinking", delta=delta)

    @classmethod
    def token(cls, seq: int, delta: str) -> LlmStreamEvent:
        """构造 ``token`` 事件。"""
        return cls(seq=seq, kind="token", delta=delta)

    @classmethod
    def done(
        cls,
        seq: int,
        finish_reason: FinishReason = FINISH_REASON_STOP,
        usage: TokenUsage | None = None,
    ) -> LlmStreamEvent:
        """构造 ``done`` 终止事件（R3 取消时传 ``FINISH_REASON_ABORTED``）。"""
        return cls(seq=seq, kind="done", finish_reason=finish_reason, usage=usage)

    @classmethod
    def error(cls, seq: int, error_code: str, message: str) -> LlmStreamEvent:
        """构造 ``error`` 终局事件（``error_code`` 必须是五码之一）。"""
        return cls(seq=seq, kind="error", error_code=error_code, message=message)


@dataclass(frozen=True, slots=True)
class ChatResult:
    """``chat()`` 的返回：首个 choice 的文本与结束原因 + 用量 + 上游回报模型名。"""

    content: str
    finish_reason: FinishReason
    usage: TokenUsage | None
    model: str


@dataclass(frozen=True, slots=True)
class ProbeOutcome:
    """``probe()`` 的返回：探活**结果**（失败也是正常结果，不抛异常）。

    对应 HTTP 契约 ``ProbeResult{ok, errorCode, message, latencyMs}``
    （``app/api/modules/llm.py`` 做投影，本层不含 HTTP 概念）。
    """

    ok: bool
    error_code: str | None
    message: str | None
    latency_ms: int


# ---------------------------------------------------------------------------
# URL / 解析小工具
# ---------------------------------------------------------------------------


def normalize_base_url(base_url: str) -> str:
    """归一 base_url，兼容「含 /v1」「不含 /v1」「直接粘完整端点」三种用户输入。

    - ``https://api.deepseek.com`` → ``https://api.deepseek.com/v1``
    - ``https://api.deepseek.com/`` → ``https://api.deepseek.com/v1``
    - ``https://api.deepseek.com/v1`` → ``https://api.deepseek.com/v1``（幂等）
    - ``https://host/openai/v1/chat/completions`` → ``https://host/openai/v1``

    ⛔ 只做「去空白 / 去尾斜杠 / 补或去 ``/v1`` 后缀」的纯字符串归一：不改主机名、
    不改协议、不换端点（红线 2：不做静默回退）。

    Args:
        base_url: 用户配置的端点基址。

    Returns:
        以 ``/v1`` 结尾的归一基址。
    """
    trimmed = base_url.strip().rstrip("/")
    if trimmed.casefold().endswith(CHAT_COMPLETIONS_PATH):
        trimmed = trimmed[: -len(CHAT_COMPLETIONS_PATH)].rstrip("/")
    if not trimmed.casefold().endswith("/v1"):
        trimmed = f"{trimmed}/v1"
    return trimmed


def chat_completions_url(base_url: str) -> str:
    """拼出 chat completions 完整 URL（``<归一 base_url>/chat/completions``）。"""
    return f"{normalize_base_url(base_url)}{CHAT_COMPLETIONS_PATH}"


def _normalize_finish_reason(raw: object) -> FinishReason | None:
    """把上游 ``finish_reason`` 归一成契约三值；未给（流未结束）返回 ``None``。

    上游可能给出 ``content_filter`` / ``tool_calls`` 等取值，契约只允许三值，
    一律收敛成 ``stop``（⛔ 不新增取值）。
    """
    if not isinstance(raw, str) or not raw:
        return None
    if raw == FINISH_REASON_LENGTH:
        return "length"
    if raw == FINISH_REASON_ABORTED:
        return "aborted"
    return "stop"


def _parse_sse_data_line(line: str) -> str | None:
    """从一行 SSE 文本里取出 ``data:`` 载荷；非 data 行（空行 / ``:`` 心跳）返回 None。"""
    stripped = line.strip()
    if not stripped or stripped.startswith(":"):
        return None
    if not stripped.startswith("data:"):
        return None
    return stripped[len("data:") :].strip()


def _elapsed_ms(started: float) -> int:
    """自 ``time.perf_counter()`` 起点到现在的毫秒数（不小于 0）。"""
    return max(0, round((time.perf_counter() - started) * 1000))


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------


class LlmClient:
    """按**一套端点配置**实例化的 OpenAI-compatible 客户端。

    实例轻量、无长连接状态：每次调用自建 ``httpx.AsyncClient`` 并在结束时关闭，
    因此无需调用方管理生命周期（⛔ 不持有跨请求的连接池状态）。

    Args:
        endpoint: 端点配置（含明文 Key，仅进程内使用）；``None`` = 该页未配置，
            任何调用都会以 ``LLM_NOT_CONFIGURED`` 明确报错（⛔ 绝不静默回退）。
        page: 页面标签（``global`` / ``play`` / ``prepare``），只用于错误文案与日志定位。
        transport: httpx transport 注入点（测试用 ``httpx.MockTransport``；生产留空）。
    """

    def __init__(
        self,
        endpoint: config_core.LlmEndpointConfig | None,
        *,
        page: str = "play",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._endpoint = endpoint
        self._page = page
        self._transport = transport

    @classmethod
    def from_page(
        cls,
        page: str = "play",
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> LlmClient:
        """按双模式规则取该页配置并实例化（取配置唯一入口 = ``resolve_endpoint_config``）。

        Args:
            page: 页面标识（``play`` / ``prepare``；``global`` 语义见 api 层说明）。
            transport: 测试注入的 httpx transport。

        Raises:
            ValueError: 页面标识不在第一期页面集内（编程错误，不做兜底）。
        """
        return cls(config_core.resolve_endpoint_config(page), page=page, transport=transport)

    @property
    def page(self) -> str:
        """本实例绑定的页面标签。"""
        return self._page

    @property
    def endpoint_base_url(self) -> str | None:
        """端点基址（**不含凭据**；未配置时 ``None``），供日志 / 诊断使用。"""
        return None if self._endpoint is None else self._endpoint.base_url

    # -- 公共 API ---------------------------------------------------------

    async def chat(
        self,
        messages: Sequence[ChatMessage],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        total_timeout_seconds: float | None = None,
        extra_payload: Mapping[str, Any] | None = None,
    ) -> ChatResult:
        """非流式 chat completion（``POST {base_url}/v1/chat/completions``）。

        Args:
            messages: OpenAI-compatible 消息序列。
            max_tokens: 生成上限；``None`` = 不传（用上游默认）。
            temperature: 采样温度；``None`` = 不传。
            total_timeout_seconds: 本次调用总预算；None = 默认 60 秒。
            extra_payload: 浅合并扩展参数；禁止覆盖 model/messages/stream。

        Returns:
            首个 choice 的文本、归一后的 finish_reason、用量与上游模型名。

        Raises:
            LlmError: 五码之一（未配置 / Key 错 / 余额不足 / 网络 / 上游错误）。
        """
        payload = self._build_payload(
            messages, max_tokens=max_tokens, temperature=temperature, stream=False
        )
        if extra_payload is not None:
            reserved = {"model", "messages", "stream"}.intersection(extra_payload)
            if reserved:
                raise ValueError(f"extra_payload contains reserved keys: {', '.join(sorted(reserved))}")
            payload.update(extra_payload)
        total_seconds = (CHAT_TOTAL_TIMEOUT_SECONDS
                         if total_timeout_seconds is None else total_timeout_seconds)
        try:
            async with asyncio.timeout(total_seconds):
                return await self._completion(
                    payload,
                    total_seconds=total_seconds,
                    retries=MAX_NETWORK_RETRIES,
                )
        except TimeoutError as exc:
            raise LlmError(
                ERROR_CODE_NETWORK_ERROR,
                f"上游请求总超时（{total_seconds:g} 秒）",
            ) from exc

    async def chat_stream(
        self,
        messages: Sequence[ChatMessage],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        extra_payload: Mapping[str, Any] | None = None,
    ) -> AsyncIterator[LlmStreamEvent]:
        """SSE 流式 chat completion（``stream: true``）。

        契约定死见模块 docstring 的四事件表：``thinking`` / ``token`` / ``done`` /
        ``error`` 四种命名事件、递增 ``id``、``done`` 与 ``error`` 为终局。
        **LLM 级失败一律以 error 事件收尾并正常结束**（不抛 :class:`LlmError`），
        消费方无需 try/except 分支。

        Args:
            messages: OpenAI-compatible 消息序列。
            max_tokens: 生成上限；``None`` = 不传。
            temperature: 采样温度；``None`` = 不传。
            extra_payload: 浅合并扩展参数；禁止覆盖 model/messages/stream。

        Yields:
            :class:`LlmStreamEvent`：按上游到达顺序逐块产出 ``thinking`` / ``token``，
            最后一条必然是 ``done`` 或 ``error``（典型流序 ``thinking* → token* → done``，
            ⛔ 不假设阶段严格分离：同一 chunk 两种增量都有时先 thinking 后 token）。

        Raises:
            asyncio.CancelledError: 调用方取消迭代时照常传播（⛔ 不吞取消信号；
                R3 在取消路径上用 ``FINISH_REASON_ABORTED`` 自行补 ``done`` 事件）。
        """
        seq = 0
        payload = self._build_payload(
            messages, max_tokens=max_tokens, temperature=temperature, stream=True
        )
        if extra_payload is not None:
            reserved = {"model", "messages", "stream"}.intersection(extra_payload)
            if reserved:
                raise ValueError(f"extra_payload contains reserved keys: {', '.join(sorted(reserved))}")
            payload.update(extra_payload)
        try:
            url, headers, body = self._prepare_request(payload, accept="text/event-stream")
            client, response = await self._send(
                url,
                headers,
                body,
                retries=MAX_NETWORK_RETRIES,
                timeout=self._timeout(
                    total_seconds=CHAT_TOTAL_TIMEOUT_SECONDS, streaming=True
                ),
                streaming=True,
            )
        except LlmError as exc:
            seq += 1
            yield LlmStreamEvent.error(seq, exc.code, exc.message)
            return

        error_event: LlmStreamEvent | None = None
        try:
            finish_reason: FinishReason | None = None
            usage: TokenUsage | None = None
            saw_sentinel = False
            async for line in response.aiter_lines():
                data_text = _parse_sse_data_line(line)
                if data_text is None:
                    continue
                if data_text == STREAM_DONE_SENTINEL:
                    saw_sentinel = True
                    break
                thinking, delta, chunk_finish, chunk_usage = _extract_stream_chunk(data_text)
                if chunk_usage is not None:
                    usage = chunk_usage
                if chunk_finish is not None:
                    finish_reason = chunk_finish
                if thinking:
                    seq += 1
                    yield LlmStreamEvent.thinking(seq, thinking)
                if delta:
                    seq += 1
                    yield LlmStreamEvent.token(seq, delta)
        except _NETWORK_ERRORS as exc:
            seq += 1
            secret = None if self._endpoint is None else self._endpoint.api_key
            error_event = LlmStreamEvent.error(
                seq,
                ERROR_CODE_NETWORK_ERROR,
                f"流式传输中断（{type(exc).__name__}）："
                f"{sanitize_message(str(exc), secret=secret) or '无细节'}",
            )
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            # 流中抛出的配置类传输异常（同样可能回显请求头 = 明文 Key）→ 统一码 + 脱敏
            seq += 1
            secret = None if self._endpoint is None else self._endpoint.api_key
            error_event = LlmStreamEvent.error(
                seq,
                ERROR_CODE_NOT_CONFIGURED,
                f"LLM 端点 / 凭据配置不合法（{type(exc).__name__}）："
                f"{sanitize_message(str(exc), secret=secret) or '无细节'}",
            )
        finally:
            # 先释放连接再产出终止事件（消费方可能收到事件后立即 close，不留悬挂连接）
            await self._aclose(response, client)

        if error_event is not None:
            yield error_event
            return
        if saw_sentinel or finish_reason is not None:
            seq += 1
            yield LlmStreamEvent.done(seq, finish_reason or FINISH_REASON_STOP, usage)
            return
        seq += 1
        yield LlmStreamEvent.error(
            seq,
            ERROR_CODE_NETWORK_ERROR,
            f"流式响应在收到 {STREAM_DONE_SENTINEL} 终止哨兵前中断",
        )

    async def detect_reasoning(self) -> bool:
        """独立微请求检测非空 reasoning_content；错误按既有五码上抛。"""
        payload = self._build_payload(
            [{"role": "user", "content": DETECT_MESSAGE}],
            max_tokens=DETECT_MAX_TOKENS, temperature=None, stream=False,
        )
        try:
            async with asyncio.timeout(DETECT_TOTAL_TIMEOUT_SECONDS):
                url, headers, body = self._prepare_request(payload, accept="application/json")
                client, response = await self._send(
                    url, headers, body, retries=MAX_NETWORK_RETRIES,
                    timeout=self._timeout(total_seconds=DETECT_TOTAL_TIMEOUT_SECONDS, streaming=False),
                    streaming=False,
                )
                try:
                    self._parse_chat_response(response)
                    choice = response.json()["choices"][0]
                    message = choice.get("message") if isinstance(choice, dict) else None
                    if not isinstance(message, dict):
                        raise LlmError(ERROR_CODE_UPSTREAM_ERROR, "思维链检测响应缺少 message 对象")
                    return is_reasoning_message(message)
                finally:
                    await client.aclose()
        except TimeoutError as exc:
            raise LlmError(
                ERROR_CODE_NETWORK_ERROR,
                f"思维链检测总超时（{DETECT_TOTAL_TIMEOUT_SECONDS:g} 秒）",
            ) from exc

    async def probe(self) -> ProbeOutcome:
        """Key 探活：调一次最小接口（``max_tokens=1`` + 消息 ``ping``）。

        **总超时 8s、不重试**（PRD §1.5「测试连接」要求秒级返回），失败也是正常结果：

        Args:
            无（端点配置来自构造参数）。

        Returns:
            :class:`ProbeOutcome`：``ok=True`` 时 ``error_code`` / ``message`` 为 ``None``；
            失败时给出五码之一与中文说明。⛔ 任何分支都不含 API Key 明文。
        """
        started = time.perf_counter()
        payload = self._build_payload(
            [{"role": "user", "content": PROBE_MESSAGE}],
            max_tokens=PROBE_MAX_TOKENS,
            temperature=None,
            stream=False,
        )
        try:
            async with asyncio.timeout(PROBE_TOTAL_TIMEOUT_SECONDS):
                await self._completion(
                    payload, total_seconds=PROBE_TOTAL_TIMEOUT_SECONDS, retries=0
                )
        except LlmError as exc:
            return ProbeOutcome(
                ok=False,
                error_code=exc.code,
                message=exc.message,
                latency_ms=_elapsed_ms(started),
            )
        except TimeoutError:
            return ProbeOutcome(
                ok=False,
                error_code=ERROR_CODE_NETWORK_ERROR,
                message=f"探活总超时（{PROBE_TOTAL_TIMEOUT_SECONDS:.0f} 秒）",
                latency_ms=_elapsed_ms(started),
            )
        return ProbeOutcome(
            ok=True, error_code=None, message=None, latency_ms=_elapsed_ms(started)
        )

    # -- 内部实现 ---------------------------------------------------------

    def _require_config(self) -> config_core.LlmEndpointConfig:
        """取出可用端点配置；未配置 / 无 Key 直接报 ``LLM_NOT_CONFIGURED``（⛔ 不回退）。"""
        endpoint = self._endpoint
        if endpoint is None:
            raise LlmError(
                ERROR_CODE_NOT_CONFIGURED,
                f"「{self._page}」没有 LLM 端点配置（分页面模式下该页未配置），"
                "请前往仓库管理页面检查",
            )
        if not endpoint.api_key or not endpoint.api_key.strip():
            raise LlmError(
                ERROR_CODE_NOT_CONFIGURED,
                f"「{self._page}」的 LLM 端点未配置 API Key，请前往仓库管理页面检查",
            )
        if any(char.isspace() for char in endpoint.api_key):
            # 防御：Key 里出现空白 / 换行说明配置被写坏（例如把多行凭据文件整段粘进来）。
            # 这类值一旦进 Authorization 头，httpx 会抛 `LocalProtocolError`，而该异常的
            # 文本**会把整个头值（含明文 Key）回显出来**——红线 #1 的直接泄漏路径，
            # 因此在发请求前就拦下（⛔ 不回显 Key 的任何片段）。
            raise LlmError(
                ERROR_CODE_NOT_CONFIGURED,
                f"「{self._page}」的 API Key 含空白 / 换行等非法字符，"
                "请前往仓库管理页面重新填写",
            )
        if any(not (" " <= char <= "~") for char in endpoint.api_key):
            # 防御（L1 实机缺陷）：非可打印 ASCII 字符（IME 全角字母、省略号 U+2026、控制字符等）
            # 会让 httpx 在**编码请求头**时抛 `UnicodeEncodeError`——它是内建异常、**不是**
            # `httpx.HTTPError` 子类，会穿透下面所有 except 网直达 FastAPI → 500，违反
            # 「probe 恒 200」。校验点与上面同一处（chat / chat_stream / probe 三条路径共用）。
            raise LlmError(
                ERROR_CODE_NOT_CONFIGURED,
                f"「{self._page}」的 API Key 含非法字符（如全角符号 / 省略号 / 控制字符），"
                "请重新粘贴纯 ASCII Key",
            )
        return endpoint

    @staticmethod
    def _build_payload(
        messages: Sequence[ChatMessage],
        *,
        max_tokens: int | None,
        temperature: float | None,
        stream: bool,
    ) -> dict[str, object]:
        """组装请求体（``model`` 由 :meth:`_prepare_request` 注入，此处不碰配置）。"""
        payload: dict[str, object] = {
            "messages": [dict(message) for message in messages],
            "stream": stream,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if temperature is not None:
            payload["temperature"] = temperature
        return payload

    def _prepare_request(
        self, payload: Mapping[str, object], *, accept: str
    ) -> tuple[str, dict[str, str], dict[str, object]]:
        """取配置 → 拼 URL / 请求头 / 请求体（密钥只进 ``Authorization`` 头）。"""
        endpoint = self._require_config()
        url = chat_completions_url(endpoint.base_url)
        headers = {
            "Authorization": f"Bearer {endpoint.api_key}",
            "Content-Type": "application/json",
            "Accept": accept,
        }
        body: dict[str, object] = {"model": endpoint.model, **payload}
        return url, headers, body

    @staticmethod
    def _timeout(*, total_seconds: float, streaming: bool) -> httpx.Timeout:
        """构造 httpx 分阶段超时（连接阶段收紧，读阶段给足流式空闲预算）。"""
        connect = min(CONNECT_TIMEOUT_SECONDS, total_seconds)
        return httpx.Timeout(total_seconds, connect=connect)

    def _new_client(self, timeout: httpx.Timeout) -> httpx.AsyncClient:
        """新建 httpx.AsyncClient（transport 可注入；不自动跟随重定向）。"""
        if self._transport is None:
            return httpx.AsyncClient(timeout=timeout)
        return httpx.AsyncClient(timeout=timeout, transport=self._transport)

    async def _completion(
        self,
        payload: Mapping[str, object],
        *,
        total_seconds: float,
        retries: int,
    ) -> ChatResult:
        """非流式请求 + 解析（供 ``chat()`` 与 ``probe()`` 复用）。"""
        url, headers, body = self._prepare_request(payload, accept="application/json")
        client, response = await self._send(
            url,
            headers,
            body,
            retries=retries,
            timeout=self._timeout(total_seconds=total_seconds, streaming=False),
            streaming=False,
        )
        try:
            return self._parse_chat_response(response)
        finally:
            await client.aclose()

    async def _send(
        self,
        url: str,
        headers: Mapping[str, str],
        body: Mapping[str, object],
        *,
        retries: int,
        timeout: httpx.Timeout,
        streaming: bool,
    ) -> tuple[httpx.AsyncClient, httpx.Response]:
        """发起请求（网络类错误有界重试 / 4xx·5xx 立即分类报错）。

        ⚠️ 返回的 ``client`` **未关闭**，调用方负责 ``await client.aclose()``
        （流式场景必须在流消费完后关闭，否则连接泄漏）。

        Args:
            url: 完整目标 URL。
            headers: 请求头（含 ``Authorization``，⛔ 不落日志）。
            body: 请求体。
            retries: 最大重试次数（仅网络类错误）。
            timeout: httpx 超时配置。
            streaming: 是否 ``stream=True`` 打开响应（流式场景不预读 body）。

        Returns:
            ``(client, response)``：响应状态码必然 2xx。

        Raises:
            LlmError: 网络类（重试耗尽）/ 鉴权失败 / 余额不足 / 上游错误。
        """
        endpoint = self._require_config()
        last_error: LlmError | None = None
        for attempt in range(retries + 1):
            client = self._new_client(timeout)
            try:
                if streaming:
                    request = client.build_request("POST", url, headers=headers, json=body)
                    response = await client.send(request, stream=True)
                else:
                    response = await client.post(url, headers=headers, json=body)
            except _NETWORK_ERRORS as exc:
                await client.aclose()
                last_error = LlmError(
                    ERROR_CODE_NETWORK_ERROR,
                    f"无法连接 LLM 上游（{type(exc).__name__}）："
                    f"{sanitize_message(str(exc), secret=endpoint.api_key) or '无细节'}",
                )
                if attempt < retries:
                    await asyncio.sleep(RETRY_BACKOFF_BASE_SECONDS * (2**attempt))
                    continue
                raise last_error from exc
            except (httpx.HTTPError, httpx.InvalidURL) as exc:
                # 其余 httpx 传输层异常（`LocalProtocolError` / `UnsupportedProtocol` 等）
                # = 端点 / 凭据配置不合法（如非法请求头），**不重试**，并且消息必须经
                # `sanitize_message` 脱敏——httpx 的 `Illegal header value` 文本会带明文 Key。
                await client.aclose()
                raise LlmError(
                    ERROR_CODE_NOT_CONFIGURED,
                    f"LLM 端点 / 凭据配置不合法（{type(exc).__name__}）："
                    f"{sanitize_message(str(exc), secret=endpoint.api_key) or '无细节'}",
                ) from exc

            if not 200 <= response.status_code < 300:
                await response.aread()
                raw_body = response.text
                await response.aclose()
                await client.aclose()
                upstream_message = extract_upstream_message(raw_body)
                code = classify_upstream_error(response.status_code, upstream_message)
                raise LlmError(
                    code,
                    describe_upstream_error(
                        code,
                        response.status_code,
                        upstream_message,
                        secret=endpoint.api_key,
                    ),
                )
            return client, response

        # 不可达（循环内要么返回、要么抛错）；保底避免类型上「无返回值」
        raise last_error or LlmError(ERROR_CODE_NETWORK_ERROR, "上游请求失败")

    @staticmethod
    def _parse_chat_response(response: httpx.Response) -> ChatResult:
        """解析非流式响应体（结构异常也归 ``LLM_UPSTREAM_ERROR``，不静默当成空回答）。"""
        try:
            payload = response.json()
        except ValueError as exc:
            raise LlmError(
                ERROR_CODE_UPSTREAM_ERROR,
                f"上游返回 HTTP {response.status_code} 但响应体不是合法 JSON",
            ) from exc
        if not isinstance(payload, Mapping):
            raise LlmError(
                ERROR_CODE_UPSTREAM_ERROR,
                "上游响应结构不符合 OpenAI-compatible 契约（顶层不是对象）",
            )
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LlmError(
                ERROR_CODE_UPSTREAM_ERROR,
                "上游响应结构不符合 OpenAI-compatible 契约（缺少 choices）",
            )
        first = choices[0]
        message = first.get("message") if isinstance(first, Mapping) else None
        content = message.get("content") if isinstance(message, Mapping) else None
        raw_model = payload.get("model")
        return ChatResult(
            content=content if isinstance(content, str) else "",
            finish_reason=_normalize_finish_reason(
                first.get("finish_reason") if isinstance(first, Mapping) else None
            )
            or FINISH_REASON_STOP,
            usage=TokenUsage.from_upstream(payload.get("usage")),
            model=raw_model if isinstance(raw_model, str) and raw_model else "",
        )

    @staticmethod
    async def _aclose(response: httpx.Response, client: httpx.AsyncClient) -> None:
        """关响应再关客户端（流式 finally 路径；重复关闭是幂等的）。"""
        await response.aclose()
        await client.aclose()


def _extract_stream_chunk(
    data_text: str,
) -> tuple[str, str, FinishReason | None, TokenUsage | None]:
    """解析一条 ``data:`` 载荷 → ``(思维链增量, 正文增量, finish_reason, usage)``。

    两种增量**独立返回**（PRD v2.11）：``delta.reasoning_content`` = 思维链（thinking 事件），
    ``delta.content`` = 用户可见正文（token 事件）。⛔ 不假设二者阶段严格分离——
    同一个 chunk 可能两种都有（调用方按 thinking → token 顺序产出）。

    容忍非 JSON 心跳行与各家形状差异：无法识别的载荷一律视为空 chunk（两个增量都是 ``""``，
    ⛔ 不因此中断整条流）。
    """
    try:
        chunk = json.loads(data_text)
    except ValueError:
        return "", "", None, None
    if not isinstance(chunk, Mapping):
        return "", "", None, None

    usage = TokenUsage.from_upstream(chunk.get("usage"))
    choices = chunk.get("choices")
    if not isinstance(choices, list) or not choices:
        return "", "", None, usage
    first = choices[0]
    if not isinstance(first, Mapping):
        return "", "", None, usage

    delta = first.get("delta")
    if not isinstance(delta, Mapping):
        return "", "", _normalize_finish_reason(first.get("finish_reason")), usage
    content = delta.get("content")
    reasoning = delta.get("reasoning_content")
    return (
        reasoning if isinstance(reasoning, str) else "",
        content if isinstance(content, str) else "",
        _normalize_finish_reason(first.get("finish_reason")),
        usage,
    )


__all__ = [
    "CHAT_COMPLETIONS_PATH",
    "CHAT_TOTAL_TIMEOUT_SECONDS",
    "CONNECT_TIMEOUT_SECONDS",
    "DETECT_MESSAGE",
    "DETECT_MAX_TOKENS",
    "DETECT_TOTAL_TIMEOUT_SECONDS",
    "ChatMessage",
    "ChatResult",
    "FINISH_REASON_ABORTED",
    "FINISH_REASON_LENGTH",
    "FINISH_REASON_STOP",
    "FinishReason",
    "LlmClient",
    "LlmStreamEvent",
    "MAX_NETWORK_RETRIES",
    "PROBE_MAX_TOKENS",
    "PROBE_MESSAGE",
    "PROBE_TOTAL_TIMEOUT_SECONDS",
    "ProbeOutcome",
    "RETRY_BACKOFF_BASE_SECONDS",
    "STREAM_DONE_SENTINEL",
    "StreamEventKind",
    "TokenUsage",
    "chat_completions_url",
    "normalize_base_url",
]
