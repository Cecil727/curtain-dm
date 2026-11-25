"""``app.core.llm`` 单元测试（hermetic：httpx.MockTransport 注入，零真实网络）。

覆盖验收口径：

- base_url 归一（含 /v1、不含 /v1、直接粘完整端点三种输入，幂等）；
- chat 非流式请求形状（URL / model / stream / 可选参数）与响应解析；
- SSE 事件**契约定死**（token / done / error 的 data 形状 + 递增 id + 终局语义）；
- 上游 401/402/429/5xx/连接错误/超时 → 五码分类；
- 网络类错误有界重试（≤2 次、仅网络类、指数退避 0.5s / 1.0s）、4xx 一律不重试；
- 双模式解析（per_page 未配置 → LLM_NOT_CONFIGURED，⛔ 不静默回退）；
- 错误 message 永不含 API Key 明文（红线 #1）。
"""

from __future__ import annotations

import asyncio
import json
import types
from collections.abc import AsyncIterator
from typing import Final, get_args

import httpx
import pytest

import app.core.llm.client as llm_client_module
from app.core import config as config_core
from app.core.llm import (
    CHAT_TOTAL_TIMEOUT_SECONDS,
    ERROR_CODE_INSUFFICIENT_BALANCE,
    ERROR_CODE_INVALID_KEY,
    ERROR_CODE_NETWORK_ERROR,
    ERROR_CODE_NOT_CONFIGURED,
    ERROR_CODE_UPSTREAM_ERROR,
    FINISH_REASON_ABORTED,
    LLM_ERROR_CODES,
    MAX_NETWORK_RETRIES,
    PROBE_TOTAL_TIMEOUT_SECONDS,
    RETRY_BACKOFF_BASE_SECONDS,
    LlmClient,
    LlmError,
    LlmStreamEvent,
    StreamEventKind,
    TokenUsage,
    chat_completions_url,
    normalize_base_url,
)

#: 非真实凭据（测试专用假值）；断言用它验证 message 不含明文。
DUMMY_KEY: Final[str] = "sk-dummy-not-a-real-credential-0001"

BASE_URL: Final[str] = "https://api.deepseek.com"
MODEL: Final[str] = "deepseek-flash"

# 全文件共用独立数据目录（conftest 的 ``data_dir``）：⛔ 任何测试都不写 backend/.userdata/
pytestmark = pytest.mark.usefixtures("data_dir")


# ---------------------------------------------------------------------------
# 测试基建：脚本化 MockTransport
# ---------------------------------------------------------------------------


class ScriptedTransport:
    """按脚本依次响应的 MockTransport 工厂（异常实例 = 模拟网络故障）。

    脚本用完后重复最后一步，因此「上游收到的请求次数」= :attr:`attempts`。
    """

    def __init__(self, *steps: httpx.Response | Exception) -> None:
        self._steps = list(steps)
        self.requests: list[httpx.Request] = []

    def _handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self._steps[min(len(self.requests) - 1, len(self._steps) - 1)]
        if isinstance(step, Exception):
            raise step
        return step

    @property
    def transport(self) -> httpx.MockTransport:
        """可直接注入 :class:`LlmClient` 的 transport。"""
        return httpx.MockTransport(self._handler)

    @property
    def attempts(self) -> int:
        """上游收到的请求次数（重试观测点）。"""
        return len(self.requests)

    def body_of(self, index: int = 0) -> dict[str, object]:
        """第 ``index`` 次请求的 JSON 请求体。"""
        return json.loads(self.requests[index].content.decode("utf-8"))


def sse_response(*events: str, status_code: int = 200) -> httpx.Response:
    """构造 ``text/event-stream`` 响应（每个入参是一条完整 SSE 事件文本）。"""
    return httpx.Response(
        status_code,
        headers={"content-type": "text/event-stream"},
        content="".join(events).encode("utf-8"),
    )


def sse_data(payload: object) -> str:
    """构造一条 ``data:`` 事件文本。"""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def chat_chunk(content: str | None, finish_reason: str | None = None) -> str:
    """构造一条 OpenAI-compatible 流式 chunk 事件。"""
    delta: dict[str, object] = {} if content is None else {"content": content}
    return sse_data({"choices": [{"delta": delta, "finish_reason": finish_reason}]})


def reasoning_chunk(
    reasoning: str | None = None,
    content: str | None = None,
    finish_reason: str | None = None,
) -> str:
    """构造一条带思维链（``reasoning_content``）/ 正文（``content``）的流式 chunk 事件。"""
    delta: dict[str, object] = {}
    if reasoning is not None:
        delta["reasoning_content"] = reasoning
    if content is not None:
        delta["content"] = content
    return sse_data({"choices": [{"delta": delta, "finish_reason": finish_reason}]})


def completion_response(
    content: str = "pong",
    *,
    finish_reason: str = "stop",
    usage: dict[str, int] | None = None,
    model: str = MODEL,
) -> httpx.Response:
    """构造非流式 chat completion 响应。"""
    body = {
        "choices": [
            {
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
            }
        ],
        "usage": usage or {"prompt_tokens": 7, "completion_tokens": 2},
        "model": model,
    }
    return httpx.Response(200, json=body)


def error_response(
    status_code: int,
    message: str,
    *,
    as_openai_shape: bool = True,
) -> httpx.Response:
    """构造上游错误响应（OpenAI 形状或裸文本）。"""
    if not as_openai_shape:
        return httpx.Response(status_code, text=message)
    body = {"error": {"message": message, "type": "invalid_request_error"}}
    return httpx.Response(status_code, json=body)


def make_client(transport: httpx.MockTransport, *, page: str = "global") -> LlmClient:
    """用假凭据 + 注入 transport 构造客户端。"""
    endpoint = config_core.LlmEndpointConfig(base_url=BASE_URL, model=MODEL, api_key=DUMMY_KEY)
    return LlmClient(endpoint, page=page, transport=transport)


async def collect(events: AsyncIterator[LlmStreamEvent]) -> list[LlmStreamEvent]:
    """把异步事件流收成列表。"""
    collected: list[LlmStreamEvent] = []
    async for event in events:
        collected.append(event)
    return collected


@pytest.fixture()
def sleep_recorder(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """把 ``client.py`` 内的 ``asyncio`` 换成只记录 sleep 的桩（免真实退避等待）。

    只替换 ``app.core.llm.client`` 模块里的名字绑定，不动全局 ``asyncio``。
    """
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    stub = types.SimpleNamespace(sleep=fake_sleep, timeout=asyncio.timeout)
    monkeypatch.setattr(llm_client_module, "asyncio", stub)
    return delays


# ---------------------------------------------------------------------------
# base_url 归一
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://api.deepseek.com", "https://api.deepseek.com/v1"),
        ("https://api.deepseek.com/", "https://api.deepseek.com/v1"),
        ("  https://api.deepseek.com/v1  ", "https://api.deepseek.com/v1"),
        ("https://api.deepseek.com/v1/", "https://api.deepseek.com/v1"),
        ("https://host/openai/v1/chat/completions", "https://host/openai/v1"),
        ("http://127.0.0.1:8000/", "http://127.0.0.1:8000/v1"),
    ],
)
def test_normalize_base_url_and_chat_url(raw: str, expected: str) -> None:
    """base_url 两种形态都兼容（去尾斜杠、补/去 /v1），且归一幂等。"""
    assert normalize_base_url(raw) == expected
    assert normalize_base_url(normalize_base_url(raw)) == expected
    assert chat_completions_url(raw) == f"{expected}/chat/completions"


# ---------------------------------------------------------------------------
# chat（非流式）
# ---------------------------------------------------------------------------


def test_chat_request_shape_and_result() -> None:
    """请求打到 ``<归一 base_url>/chat/completions``，携带 model / stream / 可选参数。"""
    upstream = ScriptedTransport(completion_response())
    client = make_client(upstream.transport)

    result = asyncio.run(
        client.chat([{"role": "user", "content": "ping"}], max_tokens=1, temperature=0.2)
    )

    assert upstream.attempts == 1
    assert str(upstream.requests[0].url) == "https://api.deepseek.com/v1/chat/completions"
    assert upstream.requests[0].method == "POST"
    assert upstream.requests[0].headers["authorization"] == f"Bearer {DUMMY_KEY}"
    assert upstream.body_of() == {
        "model": MODEL,
        "messages": [{"role": "user", "content": "ping"}],
        "stream": False,
        "max_tokens": 1,
        "temperature": 0.2,
    }
    assert result.content == "pong"
    assert result.finish_reason == "stop"
    assert result.usage == TokenUsage(prompt_tokens=7, completion_tokens=2)
    assert result.model == MODEL


def test_chat_omits_optional_params_when_not_given() -> None:
    """``max_tokens`` / ``temperature`` 为 None 时不进请求体（用上游默认值）。"""
    upstream = ScriptedTransport(completion_response())
    asyncio.run(make_client(upstream.transport).chat([{"role": "user", "content": "hi"}]))
    body = upstream.body_of()
    assert "max_tokens" not in body and "temperature" not in body
    assert body["stream"] is False


def test_chat_finish_reason_length_is_preserved() -> None:
    """上游 ``finish_reason=length`` 原样透出（截断语义不能丢）。"""
    upstream = ScriptedTransport(completion_response("被截断", finish_reason="length"))
    result = asyncio.run(
        make_client(upstream.transport).chat([{"role": "user", "content": "x"}])
    )
    assert result.finish_reason == "length"


@pytest.mark.parametrize("payload", [{"foo": 1}, {"choices": []}])
def test_chat_unexpected_2xx_shape_is_upstream_error(payload: dict[str, object]) -> None:
    """200 但结构不符合契约 → LLM_UPSTREAM_ERROR（⛔ 不静默当空回答）。"""
    upstream = ScriptedTransport(httpx.Response(200, json=payload))
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(make_client(upstream.transport).chat([{"role": "user", "content": "x"}]))
    assert excinfo.value.code == ERROR_CODE_UPSTREAM_ERROR


def test_chat_non_json_200_is_upstream_error() -> None:
    """200 但响应体不是 JSON → LLM_UPSTREAM_ERROR（不吞异常）。"""
    upstream = ScriptedTransport(httpx.Response(200, text="<html>proxy</html>"))
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(make_client(upstream.transport).chat([{"role": "user", "content": "x"}]))
    assert excinfo.value.code == ERROR_CODE_UPSTREAM_ERROR


# ---------------------------------------------------------------------------
# chat_stream（SSE 事件契约定死）
# ---------------------------------------------------------------------------


def test_chat_stream_emits_contract_shaped_events() -> None:
    """delta 序列 + done 事件形状、递增 id、事件名 = 事件种类（契约断言）。"""
    upstream = ScriptedTransport(
        sse_response(
            chat_chunk("帷"),
            ": keep-alive\n\n",  # 心跳注释行必须被忽略
            chat_chunk("幕"),
            sse_data(
                {
                    "choices": [{"delta": {}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2},
                }
            ),
            "data: [DONE]\n\n",
        )
    )
    client = make_client(upstream.transport)

    events = asyncio.run(collect(client.chat_stream([{"role": "user", "content": "hi"}])))

    assert [event.kind for event in events] == ["token", "token", "done"]
    assert [event.seq for event in events] == [1, 2, 3]  # 递增 id: 无空洞
    assert all(event.event_name == event.kind for event in events)
    assert [event.data for event in events] == [
        {"delta": "帷"},
        {"delta": "幕"},
        {"finishReason": "stop", "usage": {"promptTokens": 5, "completionTokens": 2}},
    ]
    # 流式请求体：stream=true 且未传 max_tokens
    assert upstream.body_of() == {
        "model": MODEL,
        "messages": [{"role": "user", "content": "hi"}],
        "stream": True,
    }
    assert upstream.requests[0].headers["accept"] == "text/event-stream"


def test_chat_stream_done_without_usage_is_null() -> None:
    """上游不给 usage 时 done 事件的 ``usage`` 为 null（契约允许）。"""
    upstream = ScriptedTransport(
        sse_response(chat_chunk("ok"), chat_chunk(None, "stop"), "data: [DONE]\n\n")
    )
    events = asyncio.run(
        collect(make_client(upstream.transport).chat_stream([{"role": "user", "content": "x"}]))
    )
    assert events[-1].data == {"finishReason": "stop", "usage": None}


def test_connection_scope_reuses_client_but_preserves_request_timeout(monkeypatch) -> None:
    upstream = ScriptedTransport(
        completion_response(),
        sse_response(chat_chunk("正文"), "data: [DONE]\n\n"),
        completion_response(),
    )
    client = make_client(upstream.transport)
    allocate = client._new_client
    clients = []

    def new_client(timeout):
        instance = allocate(timeout)
        clients.append(instance)
        return instance

    monkeypatch.setattr(client, "_new_client", new_client)
    monkeypatch.setattr(llm_client_module, "STREAM_IDLE_TIMEOUT_SECONDS", 37.0)
    messages = [{"role": "user", "content": "hi"}]

    async def run():
        async with client.reuse_connection():
            assert not clients
            await client.chat(messages)
            events = await collect(client.chat_stream(messages))
            assert [event.kind for event in events] == ["token", "done"]
            assert len(clients) == 1 and not clients[0].is_closed
            assert upstream.requests[1].extensions["timeout"]["read"] == 37.0
        assert clients[0].is_closed
        await client.chat(messages)
        assert len(clients) == 2 and clients[1].is_closed

    asyncio.run(run())


def test_chat_stream_first_headers_budget(monkeypatch) -> None:
    monkeypatch.setattr(llm_client_module, "STREAM_FIRST_EVENT_TIMEOUT_SECONDS", 0.05)

    async def stall(_request):
        await asyncio.Event().wait()

    client = make_client(httpx.MockTransport(stall))
    events = asyncio.run(collect(client.chat_stream([{"role": "user", "content": "hi"}])))
    assert [event.kind for event in events] == ["error"]
    assert events[0].data["errorCode"] == ERROR_CODE_NETWORK_ERROR
    assert "响应头超时" in events[0].data["message"]


def test_chat_stream_heartbeats_cannot_extend_first_event_budget(monkeypatch) -> None:
    class Heartbeats(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self):
            yield b": heartbeat\n\n"
            yield sse_data({"choices": [{"delta": {"role": "assistant"}}]}).encode()
            await asyncio.Event().wait()

        async def aclose(self):
            self.closed = True

    monkeypatch.setattr(llm_client_module, "STREAM_FIRST_EVENT_TIMEOUT_SECONDS", 0.05)
    stream = Heartbeats()
    client = make_client(httpx.MockTransport(lambda _: httpx.Response(200, stream=stream)))
    events = asyncio.run(collect(client.chat_stream([{"role": "user", "content": "hi"}])))
    assert [event.kind for event in events] == ["error"]
    assert events[0].data["errorCode"] == ERROR_CODE_NETWORK_ERROR
    assert "首个有效事件超时" in events[0].data["message"]
    assert stream.closed


def test_chat_stream_read_idle_uses_separate_error_after_first_event() -> None:
    class Interrupted(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield reasoning_chunk(reasoning="思考").encode()
            raise httpx.ReadTimeout("test idle")

    client = make_client(httpx.MockTransport(lambda _: httpx.Response(200, stream=Interrupted())))
    events = asyncio.run(collect(client.chat_stream([{"role": "user", "content": "hi"}])))
    assert [event.kind for event in events] == ["thinking", "error"]
    assert events[-1].data["errorCode"] == ERROR_CODE_NETWORK_ERROR
    assert "传输空闲超时" in events[-1].data["message"]


def test_chat_stream_accepts_finish_reason_without_sentinel() -> None:
    """少数兼容端点不发 ``[DONE]``，但给了 finish_reason → 仍视为正常收尾（done）。"""
    upstream = ScriptedTransport(sse_response(chat_chunk("ok"), chat_chunk(None, "stop")))
    events = asyncio.run(
        collect(make_client(upstream.transport).chat_stream([{"role": "user", "content": "x"}]))
    )
    assert [event.kind for event in events] == ["token", "done"]


def test_chat_stream_truncated_is_error_event() -> None:
    """流在哨兵 / finish_reason 之前中断 → error 终局事件（不是静默 done）。"""
    upstream = ScriptedTransport(sse_response(chat_chunk("半"), chat_chunk("句")))
    events = asyncio.run(
        collect(make_client(upstream.transport).chat_stream([{"role": "user", "content": "x"}]))
    )
    assert [event.kind for event in events] == ["token", "token", "error"]
    assert events[-1].data["errorCode"] == ERROR_CODE_NETWORK_ERROR
    assert isinstance(events[-1].data["message"], str)


def test_chat_stream_mid_stream_transport_failure_is_error_event() -> None:
    """传输层在流中被截断（content-length 与实际不符）→ error 事件，不重试。"""
    broken = httpx.Response(
        200,
        headers={"content-type": "text/event-stream", "content-length": "999"},
        content=b'data: {"choices":[{"delta":{"content":"x"},"finish_reason":null}]}\n\n',
    )
    upstream = ScriptedTransport(broken)
    events = asyncio.run(
        collect(make_client(upstream.transport).chat_stream([{"role": "user", "content": "x"}]))
    )
    assert events[-1].kind == "error"
    assert events[-1].data["errorCode"] == ERROR_CODE_NETWORK_ERROR
    assert upstream.attempts == 1


@pytest.mark.parametrize("status_code", [401, 402, 429, 500])
def test_chat_stream_upstream_error_event_carries_code(status_code: int) -> None:
    """流式建流阶段拿到非 2xx → 单个 error 事件（含五码），无 token 事件。"""
    message = "Insufficient Balance" if status_code == 402 else "boom"
    upstream = ScriptedTransport(error_response(status_code, message))
    events = asyncio.run(
        collect(make_client(upstream.transport).chat_stream([{"role": "user", "content": "x"}]))
    )
    expected = {
        401: ERROR_CODE_INVALID_KEY,
        402: ERROR_CODE_INSUFFICIENT_BALANCE,
        429: ERROR_CODE_UPSTREAM_ERROR,
        500: ERROR_CODE_UPSTREAM_ERROR,
    }[status_code]
    assert len(events) == 1
    assert events[0].kind == "error"
    assert events[0].data["errorCode"] == expected
    assert upstream.attempts == 1  # 业务错误不重试


def test_chat_stream_not_configured_never_hits_network() -> None:
    """未配置 → 单个 error 事件（LLM_NOT_CONFIGURED），一个字节都不发出去。"""
    upstream = ScriptedTransport(completion_response())
    client = LlmClient(None, page="prepare", transport=upstream.transport)
    events = asyncio.run(collect(client.chat_stream([{"role": "user", "content": "x"}])))
    assert len(events) == 1
    assert events[0].data["errorCode"] == ERROR_CODE_NOT_CONFIGURED
    assert upstream.attempts == 0


def test_stream_event_done_aborted_shape_for_r3() -> None:
    """R3 取消语义：``finishReason="aborted"`` 的 done 事件形状可直接用。"""
    event = LlmStreamEvent.done(3, FINISH_REASON_ABORTED, None)
    assert event.data == {"finishReason": "aborted", "usage": None}


# ---------------------------------------------------------------------------
# chat_stream · thinking 事件（PRD v2.11；四事件契约，既有三事件形状零改动）
# ---------------------------------------------------------------------------


def test_thinking_event_shape_is_isomorphic_with_token() -> None:
    """``thinking`` 事件：事件名 = thinking、data 与 token 同构（``{"delta": ...}``）。"""
    event = LlmStreamEvent.thinking(2, "先想一层")
    assert event.kind == "thinking"
    assert event.event_name == "thinking"
    assert event.data == {"delta": "先想一层"}
    assert set(event.data) == set(LlmStreamEvent.token(3, "正文").data)
    # 四事件枚举（⛔ 不再只有三值）
    assert "thinking" in get_args(StreamEventKind)
    assert set(get_args(StreamEventKind)) == {"thinking", "token", "done", "error"}


def test_chat_stream_reasoning_then_content_emits_thinking_then_token() -> None:
    """推理型模型典型流序：``thinking* → token* → done``（id 递增无空洞，data 内容正确）。"""
    upstream = ScriptedTransport(
        sse_response(
            reasoning_chunk(reasoning="用户问的是本地跑团"),
            reasoning_chunk(reasoning="助手最大的好处……"),
            chat_chunk("离线"),
            chat_chunk("可用"),
            reasoning_chunk(
                None,
                None,
                "stop",
            ),
            "data: [DONE]\n\n",
        )
    )
    events = asyncio.run(
        collect(make_client(upstream.transport).chat_stream([{"role": "user", "content": "x"}]))
    )

    assert [event.kind for event in events] == [
        "thinking",
        "thinking",
        "token",
        "token",
        "done",
    ]
    assert [event.seq for event in events] == [1, 2, 3, 4, 5]
    assert all(event.event_name == event.kind for event in events)
    assert [event.data for event in events] == [
        {"delta": "用户问的是本地跑团"},
        {"delta": "助手最大的好处……"},
        {"delta": "离线"},
        {"delta": "可用"},
        {"finishReason": "stop", "usage": None},
    ]
    # 思维链不混进正文：token 的 delta 里没有思维链内容
    token_text = "".join(event.delta for event in events if event.kind == "token")
    assert token_text == "离线可用"


def test_chat_stream_without_reasoning_emits_zero_thinking_events() -> None:
    """向后兼容：纯 content 流（无 reasoning_content）→ **零 thinking 事件**。"""
    upstream = ScriptedTransport(
        sse_response(chat_chunk("帷"), chat_chunk("幕"), chat_chunk(None, "stop"), "data: [DONE]\n\n")
    )
    events = asyncio.run(
        collect(make_client(upstream.transport).chat_stream([{"role": "user", "content": "x"}]))
    )
    assert [event.kind for event in events] == ["token", "token", "done"]
    assert not any(event.kind == "thinking" for event in events)


def test_chat_stream_same_chunk_with_both_deltas_thinking_first() -> None:
    """同一 chunk 两种增量都有 → 先 thinking 后 token（⛔ 不假设阶段严格分离）。"""
    upstream = ScriptedTransport(
        sse_response(
            reasoning_chunk(reasoning="同一块里的思考", content="同一块里的正文"),
            "data: [DONE]\n\n",
        )
    )
    events = asyncio.run(
        collect(make_client(upstream.transport).chat_stream([{"role": "user", "content": "x"}]))
    )
    assert [(event.kind, event.seq, event.delta) for event in events] == [
        ("thinking", 1, "同一块里的思考"),
        ("token", 2, "同一块里的正文"),
        ("done", 3, ""),
    ]


def test_chat_stream_ignores_non_string_reasoning_and_content() -> None:
    """非字符串增量（各家兼容端点形状差异）按空处理，⛔ 不中断整条流。"""
    upstream = ScriptedTransport(
        sse_response(
            sse_data({"choices": [{"delta": {"reasoning_content": None, "content": 42}}]}),
            reasoning_chunk(content="正文"),
            "data: [DONE]\n\n",
        )
    )
    events = asyncio.run(
        collect(make_client(upstream.transport).chat_stream([{"role": "user", "content": "x"}]))
    )
    assert [event.kind for event in events] == ["token", "done"]


# ---------------------------------------------------------------------------
# 五码分类
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status_code", "message", "expected"),
    [
        (401, "Authentication Fails", ERROR_CODE_INVALID_KEY),
        (403, "Forbidden", ERROR_CODE_INVALID_KEY),
        (402, "Payment Required", ERROR_CODE_INSUFFICIENT_BALANCE),
        (400, "Insufficient Balance", ERROR_CODE_INSUFFICIENT_BALANCE),
        (400, "insufficient_quota: balance is 0", ERROR_CODE_INSUFFICIENT_BALANCE),
        (429, "Rate limit reached", ERROR_CODE_UPSTREAM_ERROR),
        (500, "Internal Server Error", ERROR_CODE_UPSTREAM_ERROR),
        (503, "<html>gateway</html>", ERROR_CODE_UPSTREAM_ERROR),
    ],
)
def test_chat_error_classification_table(
    status_code: int, message: str, expected: str
) -> None:
    """上游响应 → 五码分类表（唯一口径）。"""
    upstream = ScriptedTransport(error_response(status_code, message))
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(make_client(upstream.transport).chat([{"role": "user", "content": "x"}]))
    assert excinfo.value.code == expected
    assert excinfo.value.status_code == status_code
    assert upstream.attempts == 1  # 业务错误一律不重试


def test_error_message_carries_status_and_summary() -> None:
    """LLM_UPSTREAM_ERROR 的 message 带上游状态码与错误摘要（便于用户自查）。"""
    upstream = ScriptedTransport(error_response(429, "Rate limit reached"))
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(make_client(upstream.transport).chat([{"role": "user", "content": "x"}]))
    assert "429" in excinfo.value.message
    assert "Rate limit reached" in excinfo.value.message


def test_five_error_codes_are_the_only_codes() -> None:
    """五码之外不得私设（红线 4）。"""
    assert LLM_ERROR_CODES == {
        "LLM_NOT_CONFIGURED",
        "LLM_INVALID_KEY",
        "LLM_INSUFFICIENT_BALANCE",
        "LLM_NETWORK_ERROR",
        "LLM_UPSTREAM_ERROR",
    }


# ---------------------------------------------------------------------------
# 重试 / 超时
# ---------------------------------------------------------------------------


def test_network_error_retries_twice_with_exponential_backoff(
    sleep_recorder: list[float],
) -> None:
    """连接失败 → 总尝试 3 次（1 + 2 重试），退避 0.5s / 1.0s，最终 network 码。"""
    upstream = ScriptedTransport(httpx.ConnectError("connection refused"))
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(make_client(upstream.transport).chat([{"role": "user", "content": "x"}]))
    assert excinfo.value.code == ERROR_CODE_NETWORK_ERROR
    assert upstream.attempts == MAX_NETWORK_RETRIES + 1 == 3
    assert sleep_recorder == [
        RETRY_BACKOFF_BASE_SECONDS,
        RETRY_BACKOFF_BASE_SECONDS * 2,
    ]


def test_network_error_retry_recovers(sleep_recorder: list[float]) -> None:
    """首次连接失败、第二次成功 → 正常返回，退避只有一次。"""
    upstream = ScriptedTransport(httpx.ConnectError("temporary"), completion_response())
    result = asyncio.run(
        make_client(upstream.transport).chat([{"role": "user", "content": "x"}])
    )
    assert result.content == "pong"
    assert upstream.attempts == 2
    assert sleep_recorder == [RETRY_BACKOFF_BASE_SECONDS]


@pytest.mark.parametrize(
    "exception",
    [
        httpx.ConnectTimeout("connect timed out"),
        httpx.ReadTimeout("read timed out"),
    ],
)
def test_timeout_is_network_code_and_retried(
    exception: Exception, sleep_recorder: list[float]
) -> None:
    """超时属网络类：分类为 network 码并按上限重试。"""
    upstream = ScriptedTransport(exception)
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(make_client(upstream.transport).chat([{"role": "user", "content": "x"}]))
    assert excinfo.value.code == ERROR_CODE_NETWORK_ERROR
    assert upstream.attempts == 3


def test_timeout_and_retry_parameters_match_spec() -> None:
    """超时 / 重试参数表（契约常量，防后续无声漂移）。"""
    assert CHAT_TOTAL_TIMEOUT_SECONDS == 60.0
    assert PROBE_TOTAL_TIMEOUT_SECONDS == 8.0
    assert MAX_NETWORK_RETRIES == 2
    assert RETRY_BACKOFF_BASE_SECONDS == 0.5


# ---------------------------------------------------------------------------
# probe
# ---------------------------------------------------------------------------


def test_probe_success_shape_and_minimal_payload() -> None:
    """探活成功：ok=True / 无错误码 / 调的是 max_tokens=1 + 消息 ping。"""
    upstream = ScriptedTransport(completion_response("pong"))
    outcome = asyncio.run(make_client(upstream.transport).probe())
    assert outcome.ok is True
    assert outcome.error_code is None and outcome.message is None
    assert 0 <= outcome.latency_ms < int(PROBE_TOTAL_TIMEOUT_SECONDS * 1000)
    body = upstream.body_of()
    assert body["max_tokens"] == 1
    assert body["messages"] == [{"role": "user", "content": "ping"}]
    assert body["stream"] is False


def test_probe_invalid_key_returns_clear_code_without_retry() -> None:
    """假 Key → LLM_INVALID_KEY、单次请求（不重试）、秒级返回。"""
    upstream = ScriptedTransport(error_response(401, "Authentication Fails"))
    outcome = asyncio.run(make_client(upstream.transport).probe())
    assert outcome.ok is False
    assert outcome.error_code == ERROR_CODE_INVALID_KEY
    assert outcome.message is not None and "API Key" in outcome.message
    assert outcome.latency_ms < int(PROBE_TOTAL_TIMEOUT_SECONDS * 1000)
    assert upstream.attempts == 1


def test_probe_network_failure_is_not_retried(sleep_recorder: list[float]) -> None:
    """probe 不重试（8s 总超时内一次定生死）。"""
    upstream = ScriptedTransport(httpx.ConnectError("refused"))
    outcome = asyncio.run(make_client(upstream.transport).probe())
    assert outcome.error_code == ERROR_CODE_NETWORK_ERROR
    assert upstream.attempts == 1
    assert sleep_recorder == []


def test_probe_empty_api_key_is_not_configured() -> None:
    """Key 为空白串（绕过校验的脏配置）同样明确报未配置，不发请求。"""
    endpoint = config_core.LlmEndpointConfig.model_construct(
        base_url=BASE_URL, model=MODEL, api_key="   "
    )
    upstream = ScriptedTransport(completion_response())
    outcome = asyncio.run(
        LlmClient(endpoint, page="global", transport=upstream.transport).probe()
    )
    assert outcome.error_code == ERROR_CODE_NOT_CONFIGURED
    assert upstream.attempts == 0


# ---------------------------------------------------------------------------
# 双模式配置（不静默回退）
# ---------------------------------------------------------------------------


def patch_llm_config(**llm_patch: object) -> None:
    """按 camelCase 契约改配置（走 R1 的 patch 入口，与 API 层同一路径）。"""
    config_core.patch_config(config_core.AppConfigPatch.model_validate({"llm": llm_patch}))


def test_per_page_unconfigured_page_is_not_configured_without_fallback() -> None:
    """per_page 模式下 play 未配置 → LLM_NOT_CONFIGURED，绝不回退到全局配置。"""
    patch_llm_config(
        mode="per_page",
        global_={"baseUrl": BASE_URL, "model": MODEL, "apiKey": DUMMY_KEY},
    )
    upstream = ScriptedTransport(completion_response())
    client = LlmClient.from_page("play", transport=upstream.transport)
    outcome = asyncio.run(client.probe())
    assert outcome.error_code == ERROR_CODE_NOT_CONFIGURED
    assert upstream.attempts == 0


def test_global_mode_page_uses_global_config() -> None:
    """global 模式：任意页面都取全局配置（probe 打到全局端点）。"""
    patch_llm_config(global_={"baseUrl": BASE_URL, "model": MODEL, "apiKey": DUMMY_KEY})
    upstream = ScriptedTransport(completion_response())
    outcome = asyncio.run(
        LlmClient.from_page("prepare", transport=upstream.transport).probe()
    )
    assert outcome.ok is True
    assert upstream.attempts == 1


def test_per_page_configured_page_uses_its_own_endpoint() -> None:
    """per_page 模式：该页自己的端点优先（不串台到全局）。"""
    patch_llm_config(
        mode="per_page",
        global_={
            "baseUrl": "https://global.example.com",
            "model": "global-model",
            "apiKey": DUMMY_KEY,
        },
        pages={
            "play": {
                "baseUrl": "https://play.example.com/v1",
                "model": "play-model",
                "apiKey": DUMMY_KEY,
            }
        },
    )
    upstream = ScriptedTransport(completion_response())
    asyncio.run(LlmClient.from_page("play", transport=upstream.transport).probe())
    assert str(upstream.requests[0].url) == "https://play.example.com/v1/chat/completions"
    assert upstream.body_of()["model"] == "play-model"


# ---------------------------------------------------------------------------
# API Key 红线
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status_code", "message"),
    [
        (401, f"Invalid API key: {DUMMY_KEY}"),
        (500, f"upstream failure with credential {DUMMY_KEY} in body"),
        (400, f"balance issue, key={DUMMY_KEY}"),
    ],
)
def test_error_message_never_contains_api_key(status_code: int, message: str) -> None:
    """上游把 Key 回显在错误体里也不许漏出（精确替换 + 形态兜底）。"""
    upstream = ScriptedTransport(error_response(status_code, message))
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(make_client(upstream.transport).chat([{"role": "user", "content": "x"}]))
    assert DUMMY_KEY not in excinfo.value.message
    assert DUMMY_KEY not in str(excinfo.value)


def test_upstream_summary_is_masked_not_dropped() -> None:
    """带回显 Key 的上游摘要在 message 里以掩码形态保留（既可见又可诊断）。"""
    upstream = ScriptedTransport(error_response(500, f"backend error, credential={DUMMY_KEY}"))
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(make_client(upstream.transport).chat([{"role": "user", "content": "x"}]))
    assert DUMMY_KEY not in excinfo.value.message
    assert "****" in excinfo.value.message
    assert "backend error" in excinfo.value.message


def test_invalid_key_message_uses_canned_wording() -> None:
    """401 走固定文案（注意力在「去仓库管理页检查」，不回显上游原文）。"""
    upstream = ScriptedTransport(error_response(401, f"Invalid API key: {DUMMY_KEY}"))
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(make_client(upstream.transport).chat([{"role": "user", "content": "x"}]))
    assert excinfo.value.code == ERROR_CODE_INVALID_KEY
    assert "仓库管理页面" in excinfo.value.message
    assert "Invalid API key" not in excinfo.value.message


def test_network_error_message_never_contains_api_key() -> None:
    """网络类错误的 message 同样脱敏（构造一个把 Key 塞进异常文本的假异常）。"""
    upstream = ScriptedTransport(httpx.ConnectError(f"failed for key {DUMMY_KEY}"))
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(make_client(upstream.transport).chat([{"role": "user", "content": "x"}]))
    assert DUMMY_KEY not in excinfo.value.message
    assert upstream.attempts == 3


def test_api_key_with_whitespace_is_rejected_before_any_request() -> None:
    """Key 含空白 / 换行（多行凭据被整段粘入等）→ 发请求前拦下，报未配置。"""
    dirty_key = f"base_url: https://api.deepseek.com\napi_key: {DUMMY_KEY}"
    endpoint = config_core.LlmEndpointConfig.model_construct(
        base_url=BASE_URL, model=MODEL, api_key=dirty_key
    )
    upstream = ScriptedTransport(completion_response())
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(
            LlmClient(endpoint, page="global", transport=upstream.transport).chat(
                [{"role": "user", "content": "x"}]
            )
        )
    assert excinfo.value.code == ERROR_CODE_NOT_CONFIGURED
    assert DUMMY_KEY not in excinfo.value.message
    assert upstream.attempts == 0  # 一个字节都不发出去


@pytest.mark.parametrize(
    ("bad_key", "expected_hint"),
    [
        # U+2026 省略号（L1 实机复现用例：粘贴事故 / IME 直接产物）
        ("sk-bad…key-0001", "ASCII"),
        # U+FF0D 全角连字符 / U+FF21 起全角字母（IME 全角输入）
        ("sk－bad－full－width", "ASCII"),
        ("sk－ＡＢＣ－0002", "ASCII"),
        # U+00A0 不换行空格：`str.isspace()` 为真 → 命中既有「空白」分支（文案不同但同码）
        ("sk-key\u00a0nbsp", "空白"),
        # 0x7F DEL（非可打印 ASCII）
        ("sk-key\x7fdel", "ASCII"),
        # 换行（0x0A 控制字符）→ 命中既有「空白 / 换行」分支
        (f"sk-key\n{DUMMY_KEY}", "换行"),
    ],
)
def test_non_ascii_key_is_rejected_before_any_request(
    bad_key: str, expected_hint: str
) -> None:
    """Key 含非可打印 ASCII（全角 / 省略号 / 控制字符）→ 发请求前拦下，⛔ httpx 层零触达。

    L1 实机缺陷回归：这类 Key 会让 httpx 在编码请求头时抛内建 ``UnicodeEncodeError``
    （**不是** ``httpx.HTTPError`` 子类），旧代码接不住 → probe 500。
    """
    endpoint = config_core.LlmEndpointConfig.model_construct(
        base_url=BASE_URL, model=MODEL, api_key=bad_key
    )
    upstream = ScriptedTransport(completion_response())
    client = LlmClient(endpoint, page="global", transport=upstream.transport)

    # chat 与 probe 两条路径共用同一校验点 → 都是 LLM_NOT_CONFIGURED
    with pytest.raises(LlmError) as chat_error:
        asyncio.run(client.chat([{"role": "user", "content": "x"}]))
    assert chat_error.value.code == ERROR_CODE_NOT_CONFIGURED
    assert expected_hint in chat_error.value.message

    outcome = asyncio.run(client.probe())
    assert outcome.ok is False
    assert outcome.error_code == ERROR_CODE_NOT_CONFIGURED
    assert expected_hint in (outcome.message or "")

    # 红线：message 不带任何 Key 片段；httpx 层完全没被触达
    for text in (chat_error.value.message, outcome.message or ""):
        assert DUMMY_KEY not in text
        assert "…" not in text and "Ａ" not in text
    assert upstream.attempts == 0


def test_non_ascii_key_stream_path_is_error_event_without_network() -> None:
    """流式路径同样在发请求前拦下（error 事件 + 零请求）。"""
    endpoint = config_core.LlmEndpointConfig.model_construct(
        base_url=BASE_URL, model=MODEL, api_key="sk-bad…key-0001"
    )
    upstream = ScriptedTransport(completion_response())
    client = LlmClient(endpoint, page="global", transport=upstream.transport)
    events = asyncio.run(collect(client.chat_stream([{"role": "user", "content": "x"}])))
    assert len(events) == 1
    assert events[0].data["errorCode"] == ERROR_CODE_NOT_CONFIGURED
    assert upstream.attempts == 0


def test_cancelled_error_is_not_swallowed_by_llm_client() -> None:
    """取消信号（``CancelledError`` 继承 ``BaseException``）原样上抛，不被异常网吞掉。"""

    class CancellingTransport(httpx.AsyncBaseTransport):
        """httpx 的 MockTransport 只抛 ``Exception``，取消信号要用自定义 transport 造。"""

        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            raise asyncio.CancelledError()

    client = LlmClient(
        config_core.LlmEndpointConfig(base_url=BASE_URL, model=MODEL, api_key=DUMMY_KEY),
        page="global",
        transport=CancellingTransport(),
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(client.probe())


def test_httpx_protocol_error_is_mapped_and_redacted() -> None:
    """httpx 传输层配置类异常（Illegal header value 会带明文 Key）→ 统一码 + 脱敏。"""
    leaked = f"Illegal header value b'Bearer {DUMMY_KEY}'"
    upstream = ScriptedTransport(httpx.LocalProtocolError(leaked))
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(make_client(upstream.transport).chat([{"role": "user", "content": "x"}]))
    assert excinfo.value.code == ERROR_CODE_NOT_CONFIGURED
    assert DUMMY_KEY not in excinfo.value.message
    assert "****" in excinfo.value.message
    assert upstream.attempts == 1  # 配置类错误不重试


def test_stream_mid_flight_protocol_error_becomes_redacted_error_event() -> None:
    """流中抛出的配置类传输异常 → 终止 error 事件（脱敏），⛔ 不冒出裸栈。"""
    leaked = f"Illegal header value b'Bearer {DUMMY_KEY}'"

    class ExplodingStream(httpx.AsyncByteStream):
        async def __aiter__(self):  # type: ignore[override]
            yield b'data: {"choices":[{"delta":{"content":"x"},"finish_reason":null}]}\n\n'
            raise httpx.LocalProtocolError(leaked)

        async def aclose(self) -> None:
            return None

    class ExplodingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=ExplodingStream(),
                request=request,
            )

    client = LlmClient(
        config_core.LlmEndpointConfig(base_url=BASE_URL, model=MODEL, api_key=DUMMY_KEY),
        page="global",
        transport=ExplodingTransport(),
    )
    events = asyncio.run(collect(client.chat_stream([{"role": "user", "content": "x"}])))

    assert [event.kind for event in events] == ["token", "error"]
    assert events[-1].data["errorCode"] == ERROR_CODE_NOT_CONFIGURED
    assert DUMMY_KEY not in str(events[-1].data)
    assert "****" in str(events[-1].data)


def test_invalid_base_url_is_config_error_not_raw_exception() -> None:
    """URL 不可解析（httpx.InvalidURL）→ 明确错误码，不把原始异常抛给上层。"""
    upstream = ScriptedTransport(httpx.InvalidURL("Invalid URL: bad host"))
    outcome = asyncio.run(make_client(upstream.transport).probe())
    assert outcome.ok is False
    assert outcome.error_code == ERROR_CODE_NOT_CONFIGURED
    assert DUMMY_KEY not in (outcome.message or "")


def test_chat_extra_payload_merges_after_standard_fields() -> None:
    from types import MappingProxyType
    upstream = ScriptedTransport(completion_response())
    extra = MappingProxyType({"metadata": {"tag": "test"}, "max_tokens": 42, "temperature": 0.5})
    asyncio.run(make_client(upstream.transport).chat(
        [{"role": "user", "content": "x"}], max_tokens=12, temperature=0.1, extra_payload=extra,
    ))
    assert upstream.body_of() == {
        "model": MODEL, "messages": [{"role": "user", "content": "x"}], "stream": False,
        "max_tokens": 42, "temperature": 0.5, "metadata": {"tag": "test"},
    }
    assert dict(extra) == {"metadata": {"tag": "test"}, "max_tokens": 42, "temperature": 0.5}


@pytest.mark.parametrize("reserved", ["model", "messages", "stream"])
def test_chat_extra_payload_reserved_keys_fail_before_request(reserved: str) -> None:
    upstream = ScriptedTransport(completion_response())
    with pytest.raises(ValueError, match=reserved):
        asyncio.run(make_client(upstream.transport).chat(
            [{"role": "user", "content": "x"}], extra_payload={reserved: None},
        ))
    assert upstream.attempts == 0


def test_chat_extra_payload_none_preserves_body_bytes() -> None:
    upstream = ScriptedTransport(completion_response())
    client = make_client(upstream.transport)
    messages = [{"role": "user", "content": "x"}]
    asyncio.run(client.chat(messages, max_tokens=12, temperature=0.1))
    asyncio.run(client.chat(messages, max_tokens=12, temperature=0.1, extra_payload=None))
    expected = (b'{"model":"' + MODEL.encode() +
                b'","messages":[{"role":"user","content":"x"}],"stream":false,"max_tokens":12,"temperature":0.1}')
    assert upstream.requests[0].content == upstream.requests[1].content == expected


@pytest.mark.parametrize("total", [None, 240.0, 0.025])
def test_chat_per_call_timeout_reaches_httpx(total: float | None) -> None:
    upstream = ScriptedTransport(completion_response())
    asyncio.run(make_client(upstream.transport).chat(
        [{"role": "user", "content": "x"}], total_timeout_seconds=total,
    ))
    effective = 60.0 if total is None else total
    assert upstream.requests[0].extensions["timeout"] == {
        "connect": min(10.0, effective), "read": effective, "write": effective, "pool": effective,
    }


@pytest.mark.parametrize("total,expected", [(None, "60"), (240.0, "240"), (0.025, "0.025")])
def test_chat_per_call_total_timeout_message(
    monkeypatch: pytest.MonkeyPatch, total: float | None, expected: str,
) -> None:
    entered = []
    def fast_timeout(seconds: float):
        entered.append(seconds)
        return asyncio.timeout(0.001)
    monkeypatch.setattr(llm_client_module, "asyncio",
                        types.SimpleNamespace(timeout=fast_timeout, sleep=asyncio.sleep))
    async def delayed(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.02)
        return completion_response()
    with pytest.raises(LlmError) as excinfo:
        asyncio.run(make_client(httpx.MockTransport(delayed)).chat(
            [{"role": "user", "content": "x"}], total_timeout_seconds=total,
        ))
    assert entered == [60.0 if total is None else total]
    assert excinfo.value.code == ERROR_CODE_NETWORK_ERROR
    assert excinfo.value.message == f"上游请求总超时（{expected} 秒）"
    assert isinstance(excinfo.value.__cause__, TimeoutError)


def test_chat_total_timeout_includes_network_retry_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_client_module, "RETRY_BACKOFF_BASE_SECONDS", 0.1)
    upstream = ScriptedTransport(httpx.ConnectError("temporary"))
    with pytest.raises(LlmError, match="0.01"):
        asyncio.run(make_client(upstream.transport).chat(
            [{"role": "user", "content": "x"}], total_timeout_seconds=0.01,
        ))
    assert upstream.attempts == 1

# D6R1.5 independent detector and streaming extensions.
@pytest.mark.parametrize("message,expected", [
    ({"content": "", "reasoning_content": " thinking "}, True),
    ({"content": "9.9"}, False),
    ({"content": "", "reasoning_content": "   "}, False),
])
def test_detect_reasoning_signal_and_constants(message, expected) -> None:
    from app.core.llm import DETECT_MESSAGE, DETECT_MAX_TOKENS, DETECT_TOTAL_TIMEOUT_SECONDS
    from app.core.llm import __all__ as public_exports
    upstream = ScriptedTransport(httpx.Response(200, json={
        "choices": [{"message": message, "finish_reason": "length"}],
    }))
    assert asyncio.run(make_client(upstream.transport).detect_reasoning()) is expected
    assert upstream.body_of() == {
        "model": MODEL, "messages": [{"role": "user", "content": DETECT_MESSAGE}],
        "stream": False, "max_tokens": 96,
    }
    assert upstream.requests[0].extensions["timeout"] == {
        "connect": 10.0, "read": 20.0, "write": 20.0, "pool": 20.0,
    }
    assert DETECT_MAX_TOKENS == 96 and DETECT_TOTAL_TIMEOUT_SECONDS == 20
    assert {"DETECT_MESSAGE", "DETECT_MAX_TOKENS", "DETECT_TOTAL_TIMEOUT_SECONDS"} <= set(public_exports)
    assert {"DETECT_MESSAGE", "DETECT_MAX_TOKENS", "DETECT_TOTAL_TIMEOUT_SECONDS"} <= set(llm_client_module.__all__)

@pytest.mark.parametrize("response,code,attempts", [
    (httpx.ConnectError("offline"), ERROR_CODE_NETWORK_ERROR, 3),
    (error_response(502, "bad gateway"), ERROR_CODE_UPSTREAM_ERROR, 1),
    (httpx.Response(200, json={"choices": [{}]}), ERROR_CODE_UPSTREAM_ERROR, 1),
])
def test_detect_errors_raise(response, code, attempts, sleep_recorder) -> None:
    upstream = ScriptedTransport(response)
    with pytest.raises(LlmError) as exc:
        asyncio.run(make_client(upstream.transport).detect_reasoning())
    assert exc.value.code == code and upstream.attempts == attempts

def test_detect_total_timeout_raises(monkeypatch) -> None:
    async def slow(*args, **kwargs):
        await asyncio.sleep(1)
    monkeypatch.setattr(llm_client_module, "DETECT_TOTAL_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(LlmClient, "_send", slow)
    with pytest.raises(LlmError) as exc:
        asyncio.run(make_client(ScriptedTransport(completion_response()).transport).detect_reasoning())
    assert exc.value.code == ERROR_CODE_NETWORK_ERROR

@pytest.mark.parametrize("extra", [
    {"thinking": {"type": "enabled", "budget_tokens": 6}, "max_tokens": 24},
    {"enable_thinking": True, "thinking_budget": 6},
])
def test_stream_extra_payload_merge(extra) -> None:
    upstream = ScriptedTransport(sse_response(chat_chunk("ok", "stop")))
    original = dict(extra)
    events = asyncio.run(collect(make_client(upstream.transport).chat_stream(
        [{"role": "user", "content": "x"}], max_tokens=12, temperature=0.1, extra_payload=extra,
    )))
    assert events[-1].kind == "done"
    assert upstream.body_of() == {
        "model": MODEL, "messages": [{"role": "user", "content": "x"}], "stream": True,
        "max_tokens": extra.get("max_tokens", 12), "temperature": 0.1, **extra,
    }
    assert extra == original

@pytest.mark.parametrize("reserved", ["model", "messages", "stream"])
def test_stream_reserved_keys_before_network(reserved) -> None:
    upstream = ScriptedTransport(sse_response(chat_chunk("ok", "stop")))
    with pytest.raises(ValueError, match=reserved):
        asyncio.run(collect(make_client(upstream.transport).chat_stream(
            [{"role": "user", "content": "x"}], extra_payload={reserved: None},
        )))
    assert upstream.attempts == 0

def test_stream_extra_none_body_bytes() -> None:
    upstream = ScriptedTransport(sse_response(chat_chunk("ok", "stop")))
    client = make_client(upstream.transport)
    messages = [{"role": "user", "content": "x"}]
    asyncio.run(collect(client.chat_stream(messages, max_tokens=12, temperature=0.1)))
    asyncio.run(collect(client.chat_stream(messages, max_tokens=12, temperature=0.1, extra_payload=None)))
    expected = (b'{"model":"' + MODEL.encode() +
                b'","messages":[{"role":"user","content":"x"}],"stream":true,"max_tokens":12,"temperature":0.1}')
    assert upstream.requests[0].content == upstream.requests[1].content == expected
