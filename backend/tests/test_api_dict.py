"""D4R1：叙事化重写同步端点（``POST /api/dict/rewrite``，拍板 #6）契约测试。

LLM 全 mock（\u26d4 零真实 Key）：形状 / \u26d4 不回显原文 / 五码错误体 / 422 DICT_INVALID。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.modules import dict as dict_api
from app.core import config as config_core
from app.core.llm import (
    ERROR_CODE_INSUFFICIENT_BALANCE,
    ERROR_CODE_INVALID_KEY,
    ERROR_CODE_NETWORK_ERROR,
    ERROR_CODE_NOT_CONFIGURED,
    ERROR_CODE_UPSTREAM_ERROR,
    ChatResult,
    LlmError,
)

MARKER = "MARKER-9F3\n\u706b\u7403\u672f\uff1a\u5c04\u7a0b 150 \u5c3a\uff0c8d6 \u706b\u7130\u4f24\u5bb3\u3002"
GOOD_JSON = '{"narrative": "\u4f60\u63a8\u51fa\u4e00\u9053\u706b\u7403\uff0c150 \u5c3a\u5185\u8f70\u7136\u7206\u5f00\uff0c8d6 \u706b\u7130\u4f24\u5bb3\u3002", "dmReminder": "\u654f\u6377\u8c41\u514d\u6210\u529f\u51cf\u534a\uff1b\u4e0d\u8981\u5fd8\u8bb0\u534a\u5f84 20 \u5c3a\u3002"}'


class _FakeChatClient:
    """最小非流式替身：记录 messages / max_tokens，可注入 LlmError。"""

    def __init__(self, *, content: str = GOOD_JSON, error: LlmError | None = None) -> None:
        self._content = content
        self._error = error
        self.calls: list[tuple[list[dict[str, str]], int | None]] = []

    async def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> ChatResult:
        self.calls.append(([dict(item) for item in messages], max_tokens))
        if self._error is not None:
            raise self._error
        return ChatResult(
            content=self._content, finish_reason="stop", usage=None, model="fake-model"
        )


@pytest.fixture()
def fake_client(monkeypatch: pytest.MonkeyPatch) -> Any:
    """注入假 LLM 客户端（测试接缝 = ``dict_api._build_client``）。"""
    holder: dict[str, _FakeChatClient] = {}

    def _factory(endpoint: Any, page: str) -> _FakeChatClient:
        client = _FakeChatClient()
        holder["client"] = client
        return client

    monkeypatch.setattr(dict_api, "_build_client", _factory)
    return holder


def test_rewrite_returns_narrative_and_reminder(
    client: TestClient, fake_client: dict[str, _FakeChatClient]
) -> None:
    """成功路径：``{narrative, dmReminder}`` 形状 + \u26d4 不回显原文。"""
    response = client.post("/api/dict/rewrite", json={"text": MARKER, "hint": "\u5f3a\u8c03\u5371\u9669"})
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"narrative", "dmReminder"}
    assert "150 \u5c3a" in body["narrative"]
    assert body["dmReminder"]
    assert "MARKER-9F3" not in response.text, "\u26d4 \u54cd\u5e94\u4e0d\u5f97\u56de\u663e\u539f\u6587\u6807\u8bb0"

    messages, max_tokens = fake_client["client"].calls[0]
    assert max_tokens == config_core.DEFAULT_CONSOLE_MAX_TOKENS
    assert MARKER in messages[0]["content"], "\u539f\u6587\u5fc5\u987b\u8fdb prompt\uff08\u53ea\u662f\u4e0d\u56de\u663e\uff09"
    assert "\u5f3a\u8c03\u5371\u9669" in messages[0]["content"]


def test_rewrite_accepts_code_fenced_json(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模型把 JSON 包在 ```json 栅栏里也能解析（\u26d4 不因此报上游客错）。"""
    monkeypatch.setattr(
        dict_api,
        "_build_client",
        lambda endpoint, page: _FakeChatClient(content=f"```json\n{GOOD_JSON}\n```"),
    )
    response = client.post("/api/dict/rewrite", json={"text": MARKER})
    assert response.status_code == 200
    assert response.json()["dmReminder"]


def test_rewrite_blank_hint_normalized(
    client: TestClient, fake_client: dict[str, _FakeChatClient]
) -> None:
    """空白 hint 归一成「未提供」，\u26d4 不把空白当有效提示。"""
    response = client.post("/api/dict/rewrite", json={"text": MARKER, "hint": "   "})
    assert response.status_code == 200
    messages, _ = fake_client["client"].calls[0]
    assert "\uff08\u65e0\uff09" in messages[0]["content"]


def test_rewrite_unparsable_answer_is_502(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模型输出不是契约 JSON → 502 LLM_UPSTREAM_ERROR（\u26d4 不静默把整段当 narrative）。"""
    monkeypatch.setattr(
        dict_api,
        "_build_client",
        lambda endpoint, page: _FakeChatClient(content="\u8fd9\u662f\u4e00\u6bb5\u666e\u901a\u56de\u7b54\uff0c\u4e0d\u662f JSON\u3002"),
    )
    response = client.post("/api/dict/rewrite", json={"text": MARKER})
    assert response.status_code == 502
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == ERROR_CODE_UPSTREAM_ERROR


@pytest.mark.parametrize(
    ("code", "expected_status"),
    [
        (ERROR_CODE_NOT_CONFIGURED, 409),
        (ERROR_CODE_INVALID_KEY, 401),
        (ERROR_CODE_INSUFFICIENT_BALANCE, 402),
        (ERROR_CODE_NETWORK_ERROR, 502),
        (ERROR_CODE_UPSTREAM_ERROR, 502),
    ],
)
def test_rewrite_llm_error_codes_are_top_level(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, code: str, expected_status: int
) -> None:
    """LLM 五码 → 顶层 ``{errorCode, message}`` 错误体（同步形态）。"""
    monkeypatch.setattr(
        dict_api,
        "_build_client",
        lambda endpoint, page: _FakeChatClient(error=LlmError(code, "\u4e0a\u6e38\u5931\u8d25\uff08mock\uff09")),
    )
    response = client.post("/api/dict/rewrite", json={"text": MARKER})
    assert response.status_code == expected_status
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == code


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"text": ""},
        {"text": "   "},
        {"text": "x" * 8001},
        {"text": "ok", "unexpected": True},
    ],
)
def test_rewrite_invalid_request_shape(client: TestClient, payload: dict[str, Any]) -> None:
    """请求体非法 → 422 DICT_INVALID（顶层错误体）。"""
    response = client.post("/api/dict/rewrite", json=payload)
    assert response.status_code == 422
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == "DICT_INVALID"


def test_rewrite_corrupt_config_is_500_config_invalid(client: TestClient) -> None:
    """config.json 损坏 → 500 CONFIG_INVALID（\u26d4 不漏框架裸 500 detail 外壳）。"""
    config_core.get_config_path().write_text("{ not json", encoding="utf-8")
    response = client.post("/api/dict/rewrite", json={"text": MARKER})
    assert response.status_code == 500
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == "CONFIG_INVALID"