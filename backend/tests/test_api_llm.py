"""``/api/llm/probe`` 接口层测试（进程内 TestClient；零真实网络）。

覆盖验收口径：

- **恒 200**：探活失败（Key 错 / 余额不足 / 网络 / 未配置）也是业务结果，不进 HTTP 错误通道；
- 成功 / 失败 / 网络异常三态响应形状（camelCase：``ok`` / ``errorCode`` / ``message`` / ``latencyMs``）；
- 仅 body 非法（``page`` 枚举外 / 缺 body）→ 422 顶层 ``{errorCode: CONFIG_INVALID, message}``，⛔ 不套 detail 壳；
- Key 读取只走 ``resolve_endpoint_config(page)``（``global`` 目标直读 ``llm.global_``，零回退）；
- 响应体永不出现 Key 明文（红线 #1）。
"""

from __future__ import annotations

import asyncio
from typing import Final

import httpx
import pytest
from fastapi.testclient import TestClient

import app.api.modules.llm as llm_api_module
from app.core import config as config_core
from app.core.llm import LlmClient

#: 非真实凭据（测试专用假值）。
DUMMY_KEY: Final[str] = "sk-dummy-not-a-real-credential-0001"

GLOBAL_BASE_URL: Final[str] = "https://global.example.com"
PLAY_BASE_URL: Final[str] = "https://play.example.com"


class Upstream:
    """脚本化上游：记录请求次数，按固定响应作答（异常实例 = 网络故障）。"""

    def __init__(self, response: httpx.Response | Exception) -> None:
        self._response = response
        self.requests: list[httpx.Request] = []

    def _handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self._response, Exception):
            raise self._response
        return self._response

    @property
    def transport(self) -> httpx.MockTransport:
        """注入 :class:`LlmClient` 的 transport。"""
        return httpx.MockTransport(self._handler)

    @property
    def attempts(self) -> int:
        """上游收到的请求次数。"""
        return len(self.requests)


def completion_response(content: str = "pong") -> httpx.Response:
    """构造成功的 chat completion 响应。"""
    body = {
        "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 1},
        "model": "deepseek-flash",
    }
    return httpx.Response(200, json=body)


def error_response(status_code: int, message: str) -> httpx.Response:
    """构造上游错误响应（OpenAI 形状）。"""
    return httpx.Response(status_code, json={"error": {"message": message}})


def install_upstream(monkeypatch: pytest.MonkeyPatch, upstream: Upstream) -> None:
    """把模块内的「建客户端」接缝换成注入 MockTransport 的实现。"""

    def fake_build_client(
        endpoint: config_core.LlmEndpointConfig | None, page: str
    ) -> LlmClient:
        return LlmClient(endpoint, page=page, transport=upstream.transport)

    monkeypatch.setattr(llm_api_module, "_build_client", fake_build_client)


def patch_llm_config(**llm_patch: object) -> None:
    """按 camelCase 契约改配置（走 R1 的 patch 入口）。"""
    config_core.patch_config(config_core.AppConfigPatch.model_validate({"llm": llm_patch}))


def test_probe_success_shape_and_default_target(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """空 body（默认 page=global）→ 打全局端点，返回 camelCase 契约（恒 200）。"""
    patch_llm_config(
        global_={"baseUrl": GLOBAL_BASE_URL, "model": "deepseek-flash", "apiKey": DUMMY_KEY}
    )
    upstream = Upstream(completion_response())
    install_upstream(monkeypatch, upstream)

    response = client.post("/api/llm/probe", json={})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"ok", "errorCode", "message", "latencyMs", "reasoningModel"}
    assert body["ok"] is True
    assert body["errorCode"] is None
    assert body["message"] is None
    assert isinstance(body["latencyMs"], int) and body["latencyMs"] >= 0
    assert str(upstream.requests[0].url) == f"{GLOBAL_BASE_URL}/v1/chat/completions"
    assert upstream.attempts == 2
    assert body["reasoningModel"] is False


@pytest.mark.parametrize("page", ["global", "play", "prepare", "npc"])
def test_probe_accepts_all_three_targets(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, page: str
) -> None:
    """三个探活目标都合法（global / play / prepare）。"""
    patch_llm_config(
        global_={"baseUrl": GLOBAL_BASE_URL, "model": "deepseek-flash", "apiKey": DUMMY_KEY}
    )
    upstream = Upstream(completion_response())
    install_upstream(monkeypatch, upstream)
    response = client.post("/api/llm/probe", json={"page": page})
    assert response.status_code == 200
    assert response.json()["ok"] is True


@pytest.mark.parametrize(
    ("status_code", "expected_code"),
    [
        (401, "LLM_INVALID_KEY"),
        (402, "LLM_INSUFFICIENT_BALANCE"),
        (429, "LLM_UPSTREAM_ERROR"),
        (500, "LLM_UPSTREAM_ERROR"),
    ],
)
def test_probe_failure_is_200_business_result(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    expected_code: str,
) -> None:
    """上游非 2xx → **恒 200** + ok=false + 五码之一 + 中文说明（不是 HTTP 错误）。"""
    patch_llm_config(
        global_={"baseUrl": GLOBAL_BASE_URL, "model": "deepseek-flash", "apiKey": DUMMY_KEY}
    )
    upstream = Upstream(error_response(status_code, "Rate limit reached"))
    install_upstream(monkeypatch, upstream)

    response = client.post("/api/llm/probe", json={"page": "global"})

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["errorCode"] == expected_code
    assert isinstance(body["message"], str) and body["message"]
    assert body["latencyMs"] < 8_000


def test_probe_network_error_is_200_with_network_code(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """连接失败 → 200 + LLM_NETWORK_ERROR（probe 不重试：上游只收到一次请求）。"""
    patch_llm_config(
        global_={"baseUrl": GLOBAL_BASE_URL, "model": "deepseek-flash", "apiKey": DUMMY_KEY}
    )
    upstream = Upstream(httpx.ConnectError("connection refused"))
    install_upstream(monkeypatch, upstream)

    body = client.post("/api/llm/probe", json={"page": "global"}).json()

    assert body["ok"] is False
    assert body["errorCode"] == "LLM_NETWORK_ERROR"
    assert upstream.attempts == 1


def test_probe_per_page_unconfigured_is_not_configured_without_fallback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """per_page 模式下 play 未配置 → 200 + LLM_NOT_CONFIGURED，且一个字节都不发。"""
    patch_llm_config(
        mode="per_page",
        global_={"baseUrl": GLOBAL_BASE_URL, "model": "deepseek-flash", "apiKey": DUMMY_KEY},
    )
    upstream = Upstream(completion_response())
    install_upstream(monkeypatch, upstream)

    body = client.post("/api/llm/probe", json={"page": "play"}).json()

    assert body["ok"] is False
    assert body["errorCode"] == "LLM_NOT_CONFIGURED"
    assert upstream.attempts == 0


def test_probe_global_target_reads_llm_global_in_per_page_mode(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``page=global`` 的语义 = 测「全局那一套配置」（per_page 模式同样成立，零合并）。"""
    patch_llm_config(
        mode="per_page",
        global_={"baseUrl": GLOBAL_BASE_URL, "model": "deepseek-flash", "apiKey": DUMMY_KEY},
    )
    upstream = Upstream(completion_response())
    install_upstream(monkeypatch, upstream)

    body = client.post("/api/llm/probe", json={"page": "global"}).json()

    assert body["ok"] is True
    assert str(upstream.requests[0].url) == f"{GLOBAL_BASE_URL}/v1/chat/completions"


def test_probe_missing_api_key_is_not_configured(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """全局配置存在但没 Key → 200 + LLM_NOT_CONFIGURED（提示去仓库管理页配置）。"""
    patch_llm_config(global_={"baseUrl": GLOBAL_BASE_URL, "model": "deepseek-flash"})
    upstream = Upstream(completion_response())
    install_upstream(monkeypatch, upstream)

    body = client.post("/api/llm/probe", json={"page": "global"}).json()

    assert body["errorCode"] == "LLM_NOT_CONFIGURED"
    assert "仓库管理页面" in body["message"]
    assert upstream.attempts == 0


@pytest.mark.parametrize(
    "payload",
    [{"page": "unknown"}, {"page": ""}, {"page": 123}, {"page": "GLOBAL"}, {"unknown": 1}],
)
def test_probe_invalid_body_returns_422_top_level_error(
    client: TestClient, payload: dict[str, object]
) -> None:
    """body 非法 → 422 顶层 ``{errorCode: CONFIG_INVALID, message}``（⛔ 不套 detail 壳）。"""
    response = client.post("/api/llm/probe", json=payload)
    assert response.status_code == 422
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == "CONFIG_INVALID"
    assert isinstance(body["message"], str) and body["message"]
    assert "detail" not in body


def test_probe_missing_body_returns_422(client: TestClient) -> None:
    """完全不带 body → 同样映射到 CONFIG_INVALID（与 R1 范式一致）。"""
    response = client.post("/api/llm/probe")
    assert response.status_code == 422
    assert response.json()["errorCode"] == "CONFIG_INVALID"


def test_probe_response_never_contains_api_key(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """上游把 Key 回显在错误体里 → 响应全文仍不含明文 Key。"""
    patch_llm_config(
        global_={"baseUrl": GLOBAL_BASE_URL, "model": "deepseek-flash", "apiKey": DUMMY_KEY}
    )
    upstream = Upstream(error_response(500, f"upstream failure with credential {DUMMY_KEY}"))
    install_upstream(monkeypatch, upstream)

    response = client.post("/api/llm/probe", json={"page": "global"})

    assert response.status_code == 200
    assert DUMMY_KEY not in response.text
    assert "****" in response.text
    # 配置接口侧同样保持脱敏（回归：探活不改动脱敏口径）
    assert DUMMY_KEY not in client.get("/api/system/config").text


@pytest.mark.parametrize(
    ("bad_key", "expected_hint"),
    [
        ("sk-bad…key-0001", "ASCII"),
        ("sk－ＡＢＣ－0002", "ASCII"),
        ("sk-key\nsk-key-2", "换行"),
    ],
)
def test_probe_non_ascii_key_is_200_not_configured(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    bad_key: str,
    expected_hint: str,
) -> None:
    """L1 实机缺陷回归：含省略号 / 全角字符 / 换行的 Key → **200** + NOT_CONFIGURED（不是 500）。"""
    patch_llm_config(
        global_={"baseUrl": GLOBAL_BASE_URL, "model": "deepseek-flash", "apiKey": bad_key}
    )
    upstream = Upstream(completion_response())
    install_upstream(monkeypatch, upstream)

    response = client.post("/api/llm/probe", json={"page": "global"})

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["errorCode"] == "LLM_NOT_CONFIGURED"
    assert expected_hint in body["message"]
    assert bad_key not in response.text  # 不回显任何 Key 片段
    assert upstream.attempts == 0  # httpx 层零触达


def test_probe_catch_all_returns_200_on_unexpected_exception(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """「恒 200」兜底网：内部意外异常（如 UnicodeEncodeError/第三方 bug）→ 200 + 上游错误码。"""
    patch_llm_config(
        global_={"baseUrl": GLOBAL_BASE_URL, "model": "deepseek-flash", "apiKey": DUMMY_KEY}
    )

    class ExplodingClient:
        """探活内部抛非 LlmError 异常（模拟内建 UnicodeEncodeError 一类逃逸）。"""

        async def probe(self) -> object:
            raise RuntimeError(f"unexpected internal failure for {DUMMY_KEY}")

    monkeypatch.setattr(
        llm_api_module, "_build_client", lambda endpoint, page: ExplodingClient()
    )

    response = client.post("/api/llm/probe", json={"page": "global"})

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["errorCode"] == "LLM_UPSTREAM_ERROR"
    assert "RuntimeError" in body["message"]
    assert DUMMY_KEY not in response.text  # ⛔ 脱敏摘要，不回显凭据
    assert "****" in body["message"]
    assert isinstance(body["latencyMs"], int) and body["latencyMs"] >= 0


def test_probe_catch_all_maps_real_unicode_encode_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """兜底网对 L1 现场那个内建异常本体（``UnicodeEncodeError``）同样成立。"""
    patch_llm_config(
        global_={"baseUrl": GLOBAL_BASE_URL, "model": "deepseek-flash", "apiKey": DUMMY_KEY}
    )

    class EncodingClient:
        async def probe(self) -> object:
            raise UnicodeEncodeError("ascii", "Bearer sk-…", 7, 8, "ordinal not in range(128)")

    monkeypatch.setattr(
        llm_api_module, "_build_client", lambda endpoint, page: EncodingClient()
    )

    response = client.post("/api/llm/probe", json={"page": "global"})

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["errorCode"] == "LLM_UPSTREAM_ERROR"
    assert "UnicodeEncodeError" in body["message"]
    assert "…" not in response.text  # 异常文本里的非法字符也经脱敏/截断，不回显原始载荷


def test_probe_handler_propagates_cancelled_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """catch-all 不得吞取消信号：``CancelledError`` 原样上抛（BaseException，抓不到）。"""

    class CancellingClient:
        async def probe(self) -> object:
            raise asyncio.CancelledError()

    monkeypatch.setattr(
        llm_api_module, "_build_client", lambda endpoint, page: CancellingClient()
    )
    monkeypatch.setattr(
        llm_api_module, "_resolve_probe_endpoint", lambda page: None
    )

    async def scenario() -> None:
        with pytest.raises(asyncio.CancelledError):
            await llm_api_module.probe_llm(llm_api_module.ProbeRequest(page="global"))

    asyncio.run(scenario())


def test_probe_endpoint_does_not_touch_task_model() -> None:
    """R2 边界自查：本轮不引入 chat 流式 HTTP 端点（那是 R3 任务模型的事）。"""
    paths = sorted(route.path for route in llm_api_module.router.routes)
    assert paths == ["/api/llm/probe"]

@pytest.mark.parametrize("page", ["global", "prepare"])
def test_probe_detects_and_persists(client, monkeypatch, page):
    patch_llm_config(mode="per_page", global_={"apiKey": "fake-" + "global"},
                     pages={"prepare": {"apiKey": "fake-" + "page"}})
    requests = []
    def handler(request):
        import json
        body = json.loads(request.content)
        requests.append(body)
        message = {"content": ""}
        if body["max_tokens"] == 96:
            message["reasoning_content"] = " thinking "
        return httpx.Response(200, json={"choices": [{"message": message}]})
    monkeypatch.setattr(llm_api_module, "_build_client",
                        lambda endpoint, target: LlmClient(endpoint, page=target, transport=httpx.MockTransport(handler)))
    body = client.post("/api/llm/probe", json={"page": page}).json()
    assert body["ok"] is True and body["reasoningModel"] is True
    endpoint = config_core.load_config().llm.global_ if page == "global" else config_core.resolve_endpoint_config(page)
    assert endpoint.reasoning_model is True
    assert [r["max_tokens"] for r in requests] == [1, 96]

def test_detection_error_keeps_probe_ok_without_write(client, monkeypatch, caplog):
    from app.core.llm import LlmError, ProbeOutcome
    patch_llm_config(global_={"reasoningModel": True})
    before = config_core.get_config_path().read_bytes()
    class Fake:
        async def probe(self):
            return ProbeOutcome(True, None, None, 2)
        async def detect_reasoning(self):
            raise LlmError("LLM_NETWORK_ERROR", "offline")
    monkeypatch.setattr(llm_api_module, "_build_client", lambda *_: Fake())
    response = client.post("/api/llm/probe", json={})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "errorCode": None, "message": None, "latencyMs": 2, "reasoningModel": None}
    assert config_core.get_config_path().read_bytes() == before
    assert "LLM_NETWORK_ERROR" in caplog.text

def test_failed_probe_does_not_detect(client, monkeypatch):
    from app.core.llm import ProbeOutcome
    class Fake:
        async def probe(self):
            return ProbeOutcome(False, "LLM_INVALID_KEY", "offline", 2)
        async def detect_reasoning(self):
            raise AssertionError("must not detect")
    monkeypatch.setattr(llm_api_module, "_build_client", lambda *_: Fake())
    body = client.post("/api/llm/probe", json={}).json()
    assert body["ok"] is False and body["reasoningModel"] is None
