"""``/api/tasks`` 接口层测试（进程内 TestClient；零真实网络、零常驻进程）。

覆盖验收口径：

- 四端点契约形状（camelCase）+ OpenAPI 路径与模型声明；
- 创建：kind 非法 / params 形状非法 → 422 顶层 ``{errorCode: TASK_INVALID}``；
- 查询：未知 id → 404 ``TASK_NOT_FOUND``；已知 id → ``createdAt`` / ``finishedAt`` ISO8601；
- SSE：``event:`` / ``id:`` / ``data:`` 三行契约、终局事件后收流、``Last-Event-ID`` 续传、
  空闲 ``:`` 注释心跳、未知 id 返回 **JSON 404**（不是 SSE）；
- **chat 零转换**：SSE 文本与直接序列化 ``LlmStreamEvent`` 的结果逐字节一致；
- 取消：幂等 + 流内补 ``done{finishReason:"aborted"}``；**客户端断连不取消任务**。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from datetime import datetime
from typing import Final

import httpx
import pytest
from fastapi.testclient import TestClient

import app.api.modules.tasks as tasks_api_module
from app.core import config as config_core
from app.core import tasks as tasks_core
from app.core.llm import LlmClient, LlmStreamEvent
from app.main import app

# 全文件共用独立数据目录（conftest 的 ``data_dir``）：⛔ 任何测试都不写 backend/.userdata/
pytestmark = pytest.mark.usefixtures("data_dir")

# ⛔ 非真实凭据：**拼接法**构造（脱敏过滤器会啃掉 token 形态字面量）
DUMMY_KEY: Final[str] = "sk-" + "r3-api-tasks-dummy-0001"


# ---------------------------------------------------------------------------
# 测试基建
# ---------------------------------------------------------------------------


def sse_data(payload: object) -> str:
    """构造一条 ``data:`` SSE 文本。"""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def stream_chunk(
    reasoning: str | None = None,
    content: str | None = None,
    finish_reason: str | None = None,
) -> str:
    """构造一条带思维链 / 正文的流式 chunk。"""
    delta: dict[str, object] = {}
    if reasoning is not None:
        delta["reasoning_content"] = reasoning
    if content is not None:
        delta["content"] = content
    return sse_data({"choices": [{"delta": delta, "finish_reason": finish_reason}]})


def sse_response(*events: str) -> httpx.Response:
    """构造 ``text/event-stream`` 响应。"""
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream"},
        content="".join(events).encode("utf-8"),
    )


class RecordingUpstream:
    """记录请求的脚本化上游（响应脚本用完后重复最后一步）。"""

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
        """注入 :class:`LlmClient` 的 transport。"""
        return httpx.MockTransport(self._handler)

    @property
    def attempts(self) -> int:
        """上游收到的请求次数。"""
        return len(self.requests)


def chat_factory(transport: httpx.MockTransport | None = None) -> tasks_core.ChatClientFactory:
    """chat 任务客户端工厂（注入 MockTransport）。"""

    def factory(endpoint: config_core.LlmEndpointConfig | None, page: str) -> LlmClient:
        return LlmClient(endpoint, page=page, transport=transport)

    return factory


def configure_llm_key(key: str = DUMMY_KEY) -> None:
    """给全局端点配测试 Key（走与 API 层同一条 patch 路径）。"""
    config_core.patch_config(
        config_core.AppConfigPatch.model_validate({"llm": {"global": {"apiKey": key}}})
    )


@pytest.fixture()
def make_manager(
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., tasks_core.TaskManager]:
    """工厂：把 api 模块的 ``_manager()`` 接缝换成每个测试独立的管理器。"""

    def _factory(**kwargs: object) -> tasks_core.TaskManager:
        instance = tasks_core.TaskManager(**kwargs)  # type: ignore[arg-type]
        monkeypatch.setattr(tasks_api_module, "_manager", lambda: instance)
        return instance

    return _factory


@pytest.fixture()
def manager(make_manager: Callable[..., tasks_core.TaskManager]) -> tasks_core.TaskManager:
    """默认独立管理器（无 chat 客户端注入）。"""
    return make_manager()


def create_demo(client: TestClient, **params: object) -> str:
    """经 HTTP 创建 demo_progress 任务并返回 task_id。"""
    body = {"durationMs": 200, "intervalMs": 100, **params}
    response = client.post("/api/tasks", json={"kind": "demo_progress", "params": body})
    assert response.status_code == 200
    return response.json()["taskId"]


def wait_terminal(client: TestClient, task_id: str, timeout: float = 5.0) -> dict[str, object]:
    """轮询任务状态直到终局（短 sleep；用于「先跑完再续传」类断言）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/api/tasks/{task_id}").json()
        if body["status"] in {"completed", "cancelled", "failed"}:
            return body
        time.sleep(0.02)
    raise AssertionError("任务未在限时内终局")


# ---------------------------------------------------------------------------
# POST /api/tasks
# ---------------------------------------------------------------------------


def test_create_task_returns_camel_case_contract(
    client: TestClient, manager: tasks_core.TaskManager
) -> None:
    """200 + ``{taskId, kind, status}``；taskId 是 uuid4 hex（32 位）。"""
    response = client.post(
        "/api/tasks",
        json={"kind": "demo_progress", "params": {"durationMs": 200, "intervalMs": 100}},
    )
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"taskId", "kind", "status"}
    assert body["kind"] == "demo_progress"
    assert body["status"] == "pending"
    assert len(body["taskId"]) == 32 and int(body["taskId"], 16) >= 0
    assert manager.record_count() == 1
    wait_terminal(client, body["taskId"])


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        ({"kind": "vectorize"}, "kind 不在枚举"),
        ({"kind": ""}, "kind 空串"),
        ({"kind": 123}, "kind 类型错"),
        ({"kind": "demo_progress", "unknownField": 1}, "未知顶层字段"),
        ({"kind": "chat", "params": {"messages": []}}, "chat：messages 空"),
        ({"kind": "chat", "params": {"messages": [{"role": "user"}]}}, "chat：缺 content"),
        ({"kind": "chat", "params": {"messages": [{"role": "user", "content": "hi"}], "page": "unknown"}}, "chat：page 非法"),
        ({"kind": "demo_progress", "params": {"stages": []}}, "demo：stages 空"),
        ({"kind": "demo_progress", "params": {"durationMs": "10s"}}, "demo：durationMs 类型错"),
        ({}, "缺 kind"),
    ],
)
def test_invalid_create_body_returns_422_task_invalid(
    client: TestClient, payload: dict[str, object], reason: str
) -> None:
    """kind / params 非法 → 422 顶层 ``{errorCode: TASK_INVALID, message}``（⛔ 不套 detail）。"""
    response = client.post("/api/tasks", json=payload)
    assert response.status_code == 422, reason
    body = response.json()
    assert set(body) == {"errorCode", "message"}
    assert body["errorCode"] == "TASK_INVALID"
    assert isinstance(body["message"], str) and body["message"]
    assert "detail" not in body


def test_create_without_body_returns_422_task_invalid(client: TestClient) -> None:
    """完全不带 body → 同样映射 TASK_INVALID（与 R1 范式一致）。"""
    response = client.post("/api/tasks")
    assert response.status_code == 422
    assert response.json()["errorCode"] == "TASK_INVALID"


# ---------------------------------------------------------------------------
# GET /api/tasks/{id}
# ---------------------------------------------------------------------------


def test_get_task_info_shape_and_iso_timestamps(
    client: TestClient, manager: tasks_core.TaskManager
) -> None:
    """终局后查询：状态 completed + ``createdAt`` / ``finishedAt`` 为 ISO8601 UTC。"""
    task_id = create_demo(client)
    final = wait_terminal(client, task_id)
    assert set(final) == {"taskId", "kind", "status", "createdAt", "finishedAt"}
    assert final["taskId"] == task_id
    assert final["status"] == "completed"
    created = datetime.fromisoformat(str(final["createdAt"]))
    finished = datetime.fromisoformat(str(final["finishedAt"]))
    assert created.utcoffset() is not None and finished.utcoffset() is not None
    assert finished >= created


def test_unknown_task_id_returns_404_on_all_endpoints(client: TestClient) -> None:
    """未知 id：查询 / 事件 / 取消三端点都是 404 顶层 ``{errorCode: TASK_NOT_FOUND}``。"""
    for response in (
        client.get("/api/tasks/deadbeef"),
        client.get("/api/tasks/deadbeef/events"),
        client.post("/api/tasks/deadbeef/cancel"),
    ):
        assert response.status_code == 404
        body = response.json()
        assert set(body) == {"errorCode", "message"}
        assert body["errorCode"] == "TASK_NOT_FOUND"
        # ⛔ 未知 id 的事件请求返回的是 JSON 错误体，不是 SSE 流
        assert response.headers["content-type"].startswith("application/json")


# ---------------------------------------------------------------------------
# GET /api/tasks/{id}/events（SSE）
# ---------------------------------------------------------------------------


def test_events_stream_replays_buffer_then_terminates(
    client: TestClient, manager: tasks_core.TaskManager
) -> None:
    """SSE：``event:`` / ``id:`` / ``data:`` 三行契约 + 递增 id + 终局事件后收流。"""
    task_id = create_demo(client)
    response = client.get(f"/api/tasks/{task_id}/events")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    text = response.text
    assert text.endswith("\n\n")
    blocks = [block for block in text.split("\n\n") if block]
    parsed: list[tuple[str, int, dict[str, object]]] = []
    for block in blocks:
        lines = block.split("\n")
        assert lines[0].startswith("event: ") and lines[1].startswith("id: ") and lines[2].startswith("data: ")
        parsed.append(
            (lines[0][len("event: ") :], int(lines[1][len("id: ") :]), json.loads(lines[2][len("data: ") :]))
        )
    # 两条 progress（200ms / 100ms → 2 步）+ 一条终局 done；id 从 1 单调递增、无空洞
    assert [item[0] for item in parsed] == ["progress", "progress", "done"]
    assert [item[1] for item in parsed] == [1, 2, 3]
    assert parsed[-1][2] == {"finishReason": "stop", "usage": None}
    percents = [item[2]["percent"] for item in parsed if item[0] == "progress"]
    assert percents == sorted(percents) and percents[-1] == 100


def test_events_stream_respects_last_event_id_header(
    client: TestClient, manager: tasks_core.TaskManager
) -> None:
    """``Last-Event-ID`` 续传：只回放游标之后的事件（断线重连不重复消费）。"""
    task_id = create_demo(client)
    wait_terminal(client, task_id)

    full = client.get(f"/api/tasks/{task_id}/events").text
    resumed = client.get(
        f"/api/tasks/{task_id}/events", headers={"Last-Event-ID": "1"}
    ).text

    assert "id: 1\n" in full
    assert "id: 1\n" not in resumed
    assert "id: 2\n" in resumed and "id: 3\n" in resumed
    assert resumed.endswith("\n\n")


def test_events_stream_rejects_malformed_last_event_id(
    client: TestClient, manager: tasks_core.TaskManager
) -> None:
    """``Last-Event-ID`` 非整数 → 422 ``TASK_INVALID``（⛔ 不静默当成从头开始）。"""
    task_id = create_demo(client)
    response = client.get(f"/api/tasks/{task_id}/events", headers={"Last-Event-ID": "abc"})
    assert response.status_code == 422
    assert response.json()["errorCode"] == "TASK_INVALID"
    wait_terminal(client, task_id)


def test_events_heartbeat_line_when_idle(
    manager: tasks_core.TaskManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """空闲超过心跳间隔 → 产出一条 ``:`` 注释行（客户端自动忽略）。"""
    monkeypatch.setattr(tasks_api_module, "SSE_HEARTBEAT_SECONDS", 0.03)

    async def scenario() -> str:
        snapshot = manager.create("demo_progress", {"durationMs": 60_000, "intervalMs": 1_000})
        generator = tasks_api_module._sse_body(manager, snapshot.task_id, None)
        first = await anext(generator)
        await generator.aclose()  # 模拟客户端断连（只断响应，不取消任务）
        await manager.cancel(snapshot.task_id)
        return first

    assert asyncio.run(scenario()) == ": heartbeat\n\n"


def test_events_chat_stream_matches_llm_contract_byte_for_byte(
    client: TestClient, make_manager: Callable[..., tasks_core.TaskManager]
) -> None:
    """chat 任务 SSE 文本 = 直接序列化 ``LlmStreamEvent`` 的结果（零转换、逐字节一致）。"""
    upstream = RecordingUpstream(
        sse_response(
            stream_chunk(reasoning="先想：本地跑团"),
            stream_chunk(reasoning="……"),
            stream_chunk(content="离线可用"),
            stream_chunk(None, None, "stop"),
            "data: [DONE]\n\n",
        )
    )
    configure_llm_key()
    make_manager(chat_client_factory=chat_factory(upstream.transport))

    created = client.post(
        "/api/tasks",
        json={"kind": "chat", "params": {"messages": [{"role": "user", "content": "好处？"}], "page": "play"}},
    ).json()
    task_id = created["taskId"]
    text = client.get(f"/api/tasks/{task_id}/events").text

    expected = "".join(
        f"event: {event.event_name}\nid: {event.seq}\ndata: {json.dumps(event.data, ensure_ascii=False)}\n\n"
        for event in (
            LlmStreamEvent.thinking(1, "先想：本地跑团"),
            LlmStreamEvent.thinking(2, "……"),
            LlmStreamEvent.token(3, "离线可用"),
            LlmStreamEvent.done(4, "stop", None),
        )
    )
    assert text == expected
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "completed"


def test_events_chat_not_configured_streams_single_error_event(
    client: TestClient, make_manager: Callable[..., tasks_core.TaskManager]
) -> None:
    """未配置 Key：创建成功（不拒绝），事件流以单条 error 终局、任务状态 failed。"""
    upstream = RecordingUpstream(sse_response(stream_chunk(content="不该被请求"), "data: [DONE]\n\n"))
    make_manager(chat_client_factory=chat_factory(upstream.transport))
    created = client.post(
        "/api/tasks", json={"kind": "chat", "params": {"messages": [{"role": "user", "content": "hi"}]}}
    )
    assert created.status_code == 200
    task_id = created.json()["taskId"]

    text = client.get(f"/api/tasks/{task_id}/events").text

    assert text.startswith("event: error\nid: 1\ndata: ")
    assert '"errorCode": "LLM_NOT_CONFIGURED"' in text
    assert upstream.attempts == 0
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "failed"


def test_client_disconnect_does_not_cancel_task(
    manager: tasks_core.TaskManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    """客户端断连（关闭 SSE 生成器）不取消任务：任务继续推进直到自己收尾。"""
    monkeypatch.setattr(tasks_api_module, "SSE_HEARTBEAT_SECONDS", 0.05)

    async def scenario() -> str:
        snapshot = manager.create("demo_progress", {"durationMs": 300, "intervalMs": 100})
        generator = tasks_api_module._sse_body(manager, snapshot.task_id, None)
        await anext(generator)  # 收到第一条就断
        await generator.aclose()
        await asyncio.sleep(0.6)  # 任务无人订阅也照样跑完
        return manager.get(snapshot.task_id).status

    assert asyncio.run(scenario()) == "completed"


# ---------------------------------------------------------------------------
# POST /api/tasks/{id}/cancel
# ---------------------------------------------------------------------------


def test_cancel_endpoint_is_idempotent_and_stream_ends_with_done_aborted(
    client: TestClient, manager: tasks_core.TaskManager
) -> None:
    """取消：``{taskId, status:"cancelled"}``；重复取消幂等；事件流补 done(aborted)。"""
    created = client.post(
        "/api/tasks",
        json={"kind": "demo_progress", "params": {"durationMs": 60_000, "intervalMs": 200}},
    ).json()
    task_id = created["taskId"]
    time.sleep(0.3)  # 让它先跑出几条 progress

    first = client.post(f"/api/tasks/{task_id}/cancel")
    second = client.post(f"/api/tasks/{task_id}/cancel")

    assert first.status_code == 200 and second.status_code == 200
    assert set(first.json()) == {"taskId", "status"}
    assert first.json() == {"taskId": task_id, "status": "cancelled"}
    assert second.json() == first.json()
    assert client.get(f"/api/tasks/{task_id}").json()["status"] == "cancelled"

    text = client.get(f"/api/tasks/{task_id}/events").text
    assert text.rstrip("\n").endswith('data: {"finishReason": "aborted", "usage": null}')
    assert "event: progress" in text  # 取消前的进度保留在缓冲里（从头回放）


# ---------------------------------------------------------------------------
# 契约面 / 错误码白名单
# ---------------------------------------------------------------------------


def test_openapi_declares_task_paths_and_schemas(client: TestClient) -> None:
    """OpenAPI：四条路径 + 四个契约模型 + ``PublicAppConfig.generation``。"""
    schema = app.openapi()
    assert {
        "/api/tasks",
        "/api/tasks/{task_id}",
        "/api/tasks/{task_id}/events",
        "/api/tasks/{task_id}/cancel",
    } <= set(schema["paths"])
    components = schema["components"]["schemas"]
    for name in ("CreateTaskRequest", "CreateTaskResponse", "TaskInfo", "CancelTaskResponse"):
        assert name in components
    assert "generation" in components["PublicAppConfig"]["properties"]
    # 事件流端点声明为 text/event-stream
    events_op = schema["paths"]["/api/tasks/{task_id}/events"]["get"]
    assert "text/event-stream" in events_op["responses"]["200"]["content"]


def test_only_two_new_error_codes_are_introduced() -> None:
    """红线 2：任务层只引入 ``TASK_NOT_FOUND`` / ``TASK_INVALID`` 两个错误码。"""
    assert tasks_api_module.ERROR_CODE_TASK_NOT_FOUND == "TASK_NOT_FOUND"
    assert tasks_api_module.ERROR_CODE_TASK_INVALID == "TASK_INVALID"
    # 流内错误码复用 core/llm 的五码（⛔ 不新增任务层错误码）
    assert tasks_core.ERROR_CODE_TASK_INTERNAL == "LLM_UPSTREAM_ERROR"


def test_contract_literals_match_core_state_machine() -> None:
    """HTTP 契约的 kind / status 枚举与 core 的 ``TaskKind`` / ``TaskStatus`` 同源（防漂移）。"""
    from typing import get_args

    assert set(get_args(tasks_api_module.CreateTaskRequest.model_fields["kind"].annotation)) == set(
        get_args(tasks_core.TaskKind)
    ) == set(tasks_core.TASK_KINDS)
    for model in (
        tasks_api_module.TaskInfo,
        tasks_api_module.CancelTaskResponse,
    ):
        assert set(get_args(model.model_fields["status"].annotation)) == set(
            get_args(tasks_core.TaskStatus)
        )


def test_create_module_ingest_with_corrupt_config_unified_500(client: TestClient, tmp_path) -> None:
    """D1~D3 复盘 S7：module_ingest 创建时 config 损坏 → 500 顶层 CONFIG_INVALID。

    create() 内的 ``require_active_profile()`` 读 config.json 抛 ConfigCorruptError，
    必须由路由包装层接住（⛔ 不得漏出框架裸 500）。
    """
    config_core.get_config_path().write_text("{ 这不是合法的 JSON", encoding="utf-8")
    resp = client.post(
        "/api/tasks",
        json={
            "kind": "module_ingest",
            "params": {"filePaths": [str(tmp_path / "mod.txt")]},
        },
    )
    assert resp.status_code == 500
    body = resp.json()
    assert body["errorCode"] == "CONFIG_INVALID"
    assert "detail" not in body
