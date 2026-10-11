"""``app.core.tasks`` 单元测试（hermetic：httpx.MockTransport 注入，零真实网络）。

覆盖验收口径：

- ``demo_progress``：percent 单调不减 + stage 映射 + 终局 ``done{finishReason:"stop",usage:null}``；
- ``chat``：**契约零转换转发**（事件名 = event_name、id = seq、data 逐字段一致）+ ``max_tokens``
  读 ``generation.consoleMaxTokens``（null = 不发送该字段）；
- 取消：``done{finishReason:"aborted"}`` + 状态 ``cancelled`` + 幂等；「取消早于执行体首步」
  也必须收敛到同一语义（asyncio 会把取消信号直接抛进未启动的协程）；
- 状态机：done.stop/length → completed，done.aborted → cancelled，error → failed；
- 回放与游标：``last_event_id`` 之后取事件、超长流丢头容忍（缓冲上限）；
- 内存上限：32（测试用小上限）逐出最老**终局**任务，running 任务绝不逐出；
- 错误路径：未知 kind / params 形状非法 → ``TaskInvalidError``；未知 id → ``TaskNotFoundError``。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Final

import httpx
import pytest

from app.core import config as config_core
from app.core import tasks as tasks_core
from app.core.llm import LlmClient, LlmStreamEvent

# 全文件共用独立数据目录（conftest 的 ``data_dir``）：⛔ 任何测试都不写 backend/.userdata/
pytestmark = pytest.mark.usefixtures("data_dir")

# ⛔ 非真实凭据：**拼接法**构造（write/edit 工具的脱敏过滤器会啃掉 token 形态字面量）
DUMMY_KEY: Final[str] = "sk-" + "r3-tasks-dummy-credential-0001"

BASE_URL: Final[str] = "https://api.deepseek.com"
MODEL: Final[str] = "deepseek-flash"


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
    """构造一条带思维链 / 正文的 OpenAI-compatible 流式 chunk。"""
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
    """记录每次请求的 MockTransport（响应脚本用完后重复最后一步）。"""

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

    @property
    def bodies(self) -> list[dict[str, object]]:
        """每次请求的 JSON 请求体。"""
        return [json.loads(request.content.decode("utf-8")) for request in self.requests]


def chat_factory(transport: httpx.MockTransport | None = None) -> tasks_core.ChatClientFactory:
    """构造 chat 任务的客户端工厂（注入 MockTransport）。"""

    def factory(
        endpoint: config_core.LlmEndpointConfig | None, page: str
    ) -> LlmClient:
        return LlmClient(endpoint, page=page, transport=transport)

    return factory


def configure_llm_key(key: str = DUMMY_KEY) -> None:
    """把全局端点配上一个测试 Key（走与 API 层同一条 patch 路径）。"""
    config_core.patch_config(
        config_core.AppConfigPatch.model_validate({"llm": {"global": {"apiKey": key}}})
    )


def configure_console_max_tokens(value: int | None) -> None:
    """改主控台滑杆（PRD v2.10）。"""
    config_core.patch_config(
        config_core.AppConfigPatch.model_validate(
            {"generation": {"consoleMaxTokens": value}}
        )
    )


async def drain(manager: tasks_core.TaskManager, task_id: str) -> list[tasks_core.TaskEvent]:
    """从头回放并 tail 到终局，收集全部事件。"""
    return [event async for event in manager.stream_events(task_id)]


def run_demo(
    manager: tasks_core.TaskManager, params: dict[str, object]
) -> tuple[tasks_core.TaskSnapshot, list[tasks_core.TaskEvent]]:
    """创建 demo_progress 任务并收全事件（同步门面，供测试断言）。"""

    async def scenario() -> tuple[tasks_core.TaskSnapshot, list[tasks_core.TaskEvent]]:
        snapshot = manager.create("demo_progress", params)
        return snapshot, await drain(manager, snapshot.task_id)

    return asyncio.run(scenario())


# ---------------------------------------------------------------------------
# demo_progress（R3 验收载体）
# ---------------------------------------------------------------------------


def test_demo_progress_emits_monotonic_percent_then_done_stop() -> None:
    """每 interval 一条 progress（percent 单调不减、0..100）+ 终局 done(stop, usage=null)。"""
    manager = tasks_core.TaskManager()
    snapshot, events = run_demo(
        manager, {"durationMs": 300, "intervalMs": 100, "stages": ["甲", "乙"]}
    )

    assert snapshot.kind == "demo_progress"
    assert snapshot.status == "pending"  # 创建瞬间：已调度、尚未跑
    assert [event.event for event in events] == ["progress", "progress", "progress", "done"]
    assert [event.id for event in events] == [1, 2, 3, 4]  # 任务内 id 从 1 递增、无空洞
    percents = [event.data["percent"] for event in events if event.event == "progress"]
    assert percents == [33, 66, 100] and percents == sorted(percents)
    assert [event.data["stage"] for event in events if event.event == "progress"] == ["甲", "甲", "乙"]
    assert events[-1].data == {"finishReason": "stop", "usage": None}

    final = manager.get(snapshot.task_id)
    assert final.status == "completed"
    assert final.finished_at is not None and final.finished_at >= final.created_at


def test_demo_progress_defaults_and_stage_names() -> None:
    """省略 params：默认 10s / 500ms / 四段中文阶段名（阶段名随进度推进）。"""
    # 默认值直接读模型（⛔ 不为断言真等 10s）
    defaults = tasks_core.DemoProgressParams()
    assert defaults.duration_ms == tasks_core.DEFAULT_DEMO_DURATION_MS == 10_000
    assert defaults.interval_ms == tasks_core.DEFAULT_DEMO_INTERVAL_MS == 500
    assert list(defaults.stages) == list(tasks_core.DEFAULT_DEMO_STAGES)

    # 四段 / 四步：阶段名逐步推进（省略 params 时同样能跑通）
    manager = tasks_core.TaskManager()
    snapshot, events = run_demo(manager, {"durationMs": 400, "intervalMs": 100})
    progress = [event for event in events if event.event == "progress"]
    assert [event.data["stage"] for event in progress] == list(tasks_core.DEFAULT_DEMO_STAGES)
    assert progress[-1].data["percent"] == 100
    assert manager.get(snapshot.task_id).status == "completed"


@pytest.mark.parametrize(
    ("raw", "expected_duration_ms", "expected_interval_ms"),
    [
        ({"durationMs": 1}, 100, 500),  # 下界 clamp（interval 未给 = 默认 500）
        ({"durationMs": 0, "intervalMs": 0}, 100, 50),  # 双下界
        ({"durationMs": 120_001, "intervalMs": 5_001}, 120_000, 5_000),  # 双上界
        ({"durationMs": -9_999, "intervalMs": 99_999}, 100, 5_000),  # 反向越界
    ],
)
def test_demo_progress_clamps_out_of_range_params(
    raw: dict[str, object], expected_duration_ms: int, expected_interval_ms: int
) -> None:
    """越界 durationMs / intervalMs 一律 clamp（⛔ 不报错、⛔ 不静默丢弃该参数）。"""
    params = tasks_core.DemoProgressParams.model_validate(raw)
    assert params.duration_ms == expected_duration_ms
    assert params.interval_ms == expected_interval_ms


def test_demo_progress_clamped_params_still_run_bounded() -> None:
    """clamp 之后的步数 = ceil(duration / interval)，且任务仍能正常收尾（小参数快跑）。"""
    manager = tasks_core.TaskManager()
    snapshot, events = run_demo(manager, {"durationMs": 10, "intervalMs": 10})  # → 100 / 50
    assert len([event for event in events if event.event == "progress"]) == 2
    assert manager.get(snapshot.task_id).status == "completed"


def test_demo_progress_stage_mapping_skips_tail_when_steps_fewer_than_stages() -> None:
    """步数少于阶段数时，阶段名按步均分（跳尾不越界）。"""
    manager = tasks_core.TaskManager()
    _, events = run_demo(manager, {"durationMs": 100, "intervalMs": 100, "stages": ["一", "二", "三"]})
    progress = [event for event in events if event.event == "progress"]
    assert [event.data["stage"] for event in progress] == ["一"]  # 1 步 → 索引 0（阶段 2·3 跳过）


# ---------------------------------------------------------------------------
# chat（契约零转换转发）
# ---------------------------------------------------------------------------


def test_chat_task_forwards_llm_events_verbatim() -> None:
    """chat 任务的 (id, event, data) 与直接消费 ``LlmStreamEvent`` 的序列化**逐字段一致**。"""
    upstream = RecordingUpstream(
        sse_response(
            stream_chunk(reasoning="先想一层"),
            stream_chunk(content="离线"),
            stream_chunk(content="可用"),
            stream_chunk(None, None, "stop"),
            "data: [DONE]\n\n",
        )
    )
    configure_llm_key()
    manager = tasks_core.TaskManager(chat_client_factory=chat_factory(upstream.transport))

    async def scenario() -> tuple[tasks_core.TaskSnapshot, list[tasks_core.TaskEvent]]:
        snapshot = manager.create(
            "chat", {"messages": [{"role": "user", "content": "本地跑团助手有什么好处？"}], "page": "play"}
        )
        return snapshot, await drain(manager, snapshot.task_id)

    snapshot, events = asyncio.run(scenario())

    expected = [
        LlmStreamEvent.thinking(1, "先想一层"),
        LlmStreamEvent.token(2, "离线"),
        LlmStreamEvent.token(3, "可用"),
        LlmStreamEvent.done(4, "stop", None),
    ]
    assert [(event.id, event.event, dict(event.data)) for event in events] == [
        (source.seq, source.event_name, source.data) for source in expected
    ]
    # data 形状逐字段一致（含中文不转义：ensure_ascii=False 的序列化结果相同）
    for actual, source in zip(events, expected, strict=True):
        assert json.dumps(dict(actual.data), ensure_ascii=False) == json.dumps(
            source.data, ensure_ascii=False
        )
    assert manager.get(snapshot.task_id).status == "completed"
    # 请求形状：走 play 页配置 + stream=true
    assert upstream.bodies[0]["model"] == MODEL
    assert upstream.bodies[0]["stream"] is True
    assert upstream.bodies[0]["messages"] == [
        {"role": "user", "content": "本地跑团助手有什么好处？"}
    ]


def test_chat_task_reads_console_max_tokens_three_states() -> None:
    """``max_tokens`` = generation.consoleMaxTokens：8192 / 4096 / None（不发送该字段）。"""
    configure_llm_key()

    async def scenario() -> list[dict[str, object]]:
        bodies: list[dict[str, object]] = []
        for value in (8192, 4096, None):
            if value is None:
                configure_console_max_tokens(None)
            else:
                configure_console_max_tokens(value)
            upstream = RecordingUpstream(
                sse_response(stream_chunk(content="ok"), stream_chunk(None, None, "stop"), "data: [DONE]\n\n")
            )
            manager = tasks_core.TaskManager(chat_client_factory=chat_factory(upstream.transport))
            snapshot = manager.create("chat", {"messages": [{"role": "user", "content": "hi"}]})
            await drain(manager, snapshot.task_id)
            bodies.append(upstream.bodies[0])
        return bodies

    bodies = asyncio.run(scenario())
    assert bodies[0]["max_tokens"] == 8192  # PRD v2.10 默认档（推理型模型留足思维链预算）
    assert bodies[1]["max_tokens"] == 4096
    assert "max_tokens" not in bodies[2]  # null = 不限制 = 不向上游发送该字段


def test_chat_task_not_configured_ends_with_error_event_not_creation_refusal() -> None:
    """未配置 Key：**创建不拒绝**（200/正常返回），流内以 ``error`` 事件终局、状态 failed。"""
    upstream = RecordingUpstream(
        sse_response(stream_chunk(content="不该被请求"), "data: [DONE]\n\n")
    )
    manager = tasks_core.TaskManager(chat_client_factory=chat_factory(upstream.transport))
    snapshot, events = asyncio.run(_chat_scenario(manager, {"messages": [{"role": "user", "content": "hi"}]}))

    assert [(event.id, event.event) for event in events] == [(1, "error")]
    assert events[0].data["errorCode"] == "LLM_NOT_CONFIGURED"
    assert upstream.attempts == 0  # 一个字节都没发出去
    assert manager.get(snapshot.task_id).status == "failed"


def test_chat_task_finish_reason_length_maps_to_completed() -> None:
    """上游截断（``finishReason=length``）→ 任务 ``completed``（⛔ 不是 failed/aborted）。"""
    upstream = RecordingUpstream(
        sse_response(stream_chunk(content="被截断"), stream_chunk(None, None, "length"), "data: [DONE]\n\n")
    )
    configure_llm_key()
    manager = tasks_core.TaskManager(chat_client_factory=chat_factory(upstream.transport))
    snapshot, events = asyncio.run(_chat_scenario(manager, {"messages": [{"role": "user", "content": "hi"}]}))

    assert events[-1].data == {"finishReason": "length", "usage": None}
    assert manager.get(snapshot.task_id).status == "completed"


def test_chat_task_upstream_error_code_is_forwarded_verbatim() -> None:
    """上游 401 → 流内 ``error{LLM_INVALID_KEY}``（五码原样透传，⛔ 不包装）。"""
    upstream = RecordingUpstream(
        httpx.Response(401, json={"error": {"message": "Authentication Fails"}})
    )
    configure_llm_key()
    manager = tasks_core.TaskManager(chat_client_factory=chat_factory(upstream.transport))
    snapshot, events = asyncio.run(_chat_scenario(manager, {"messages": [{"role": "user", "content": "hi"}]}))

    assert [event.event for event in events] == ["error"]
    assert events[0].data["errorCode"] == "LLM_INVALID_KEY"
    assert set(events[0].data) == {"errorCode", "message"}
    assert manager.get(snapshot.task_id).status == "failed"


async def _chat_scenario(
    manager: tasks_core.TaskManager, params: dict[str, object]
) -> tuple[tasks_core.TaskSnapshot, list[tasks_core.TaskEvent]]:
    """创建 chat 任务并收全事件（异步门面，供 asyncio.run 复用）。"""
    snapshot = manager.create("chat", params)
    return snapshot, await drain(manager, snapshot.task_id)


# ---------------------------------------------------------------------------
# 取消（CancelledError 的唯一合法捕获点在 task runner）
# ---------------------------------------------------------------------------


def test_cancel_demo_progress_emits_done_aborted_and_status_cancelled() -> None:
    """取消 → 补 ``done{finishReason:"aborted"}`` + 状态 cancelled；重复取消幂等。"""

    async def scenario() -> tuple[tasks_core.TaskSnapshot, tasks_core.TaskSnapshot, list[tasks_core.TaskEvent]]:
        manager = tasks_core.TaskManager()
        snapshot = manager.create("demo_progress", {"durationMs": 60_000, "intervalMs": 200})
        await manager.wait_for_events(snapshot.task_id, timeout=1)  # 等至少一条 progress
        cancelled = await manager.cancel(snapshot.task_id)
        again = await manager.cancel(snapshot.task_id)
        return cancelled, again, await drain(manager, snapshot.task_id)

    cancelled, again, events = asyncio.run(scenario())
    assert cancelled.status == "cancelled"
    assert again.status == "cancelled" and again.finished_at == cancelled.finished_at  # 幂等 no-op
    assert events[-1].event == "done"
    assert events[-1].data == {"finishReason": "aborted", "usage": None}
    assert [event.id for event in events] == list(range(1, len(events) + 1))


def test_cancel_before_first_step_still_settles_cancelled() -> None:
    """取消早于执行体首步（同一 tick）：asyncio 会把取消信号直接抛进未启动的协程，
    执行体的 except 网没有机会运行 → 仍必须收敛到 ``done(aborted)`` + cancelled。"""

    async def scenario() -> tuple[tasks_core.TaskSnapshot, list[tasks_core.TaskEvent]]:
        manager = tasks_core.TaskManager()
        snapshot = manager.create("demo_progress", {"durationMs": 60_000, "intervalMs": 500})
        cancelled = await manager.cancel(snapshot.task_id)  # create 与 cancel 之间无 await
        return cancelled, await drain(manager, snapshot.task_id)

    cancelled, events = asyncio.run(scenario())
    assert cancelled.status == "cancelled"
    assert [(event.id, event.event, dict(event.data)) for event in events] == [
        (1, "done", {"finishReason": "aborted", "usage": None})
    ]


def test_cancel_chat_task_interrupts_hanging_stream() -> None:
    """chat 任务长跑（思维链后长睡）被取消：runner 捕获 CancelledError 并以 done(aborted) 收尾。"""

    class HangingClient:
        """假客户端：先产一条 thinking，然后长睡（模拟推理型模型的思考阶段）。"""

        async def chat_stream(
            self, messages: object, *, max_tokens: int | None = None
        ) -> AsyncIterator[LlmStreamEvent]:
            yield LlmStreamEvent.thinking(1, "正在思考")
            await asyncio.sleep(30)
            yield LlmStreamEvent.done(2, "stop", None)  # 取消后不会走到这里

    async def scenario() -> tuple[tasks_core.TaskSnapshot, list[tasks_core.TaskEvent]]:
        manager = tasks_core.TaskManager(
            chat_client_factory=lambda endpoint, page: HangingClient()  # type: ignore[arg-type]
        )
        snapshot = manager.create("chat", {"messages": [{"role": "user", "content": "hi"}]})
        await manager.wait_for_events(snapshot.task_id, timeout=1)  # 等 thinking 进缓冲
        cancelled = await manager.cancel(snapshot.task_id)
        return cancelled, await drain(manager, snapshot.task_id)

    cancelled, events = asyncio.run(scenario())
    assert cancelled.status == "cancelled"
    assert [(event.id, event.event) for event in events] == [(1, "thinking"), (2, "done")]
    assert events[-1].data == {"finishReason": "aborted", "usage": None}


def test_cancel_completed_task_is_noop() -> None:
    """已终局任务再取消 = no-op（状态与 finishedAt 都不变）。"""

    async def scenario() -> tuple[tasks_core.TaskSnapshot, tasks_core.TaskSnapshot]:
        manager = tasks_core.TaskManager()
        snapshot = manager.create("demo_progress", {"durationMs": 100, "intervalMs": 50})
        await drain(manager, snapshot.task_id)
        before = manager.get(snapshot.task_id)
        after = await manager.cancel(snapshot.task_id)
        return before, after

    before, after = asyncio.run(scenario())
    assert before.status == "completed" and after == before


# ---------------------------------------------------------------------------
# 回放 / 游标 / 缓冲上限
# ---------------------------------------------------------------------------


def test_events_after_replays_only_events_past_cursor() -> None:
    """``last_event_id = N`` → 只回放 ``id > N`` 的事件（断点续传语义）。"""
    manager = tasks_core.TaskManager()
    snapshot, all_events = run_demo(manager, {"durationMs": 300, "intervalMs": 100})
    batch = manager.events_after(snapshot.task_id, last_event_id=2)
    assert [event.id for event in batch.events] == [3, 4]
    assert batch.terminal_reached is True
    batch_from_head = manager.events_after(snapshot.task_id)
    assert [event.id for event in batch_from_head.events] == [event.id for event in all_events]
    assert batch_from_head.events[0].id == 1


def test_events_after_cursor_beyond_terminal_returns_empty_batch() -> None:
    """游标越过终局事件 → 空批次但 ``terminal_reached`` 为真（消费方可安全收流）。"""
    manager = tasks_core.TaskManager()
    snapshot, events = run_demo(manager, {"durationMs": 100, "intervalMs": 50})
    batch = manager.events_after(snapshot.task_id, last_event_id=events[-1].id)
    assert batch.events == ()
    assert batch.terminal_reached is True


def test_buffer_overflow_tolerates_head_loss_and_keeps_terminal() -> None:
    """超长流丢头容忍：缓冲到顶后从头部回放（丢头），终局事件仍必达。"""
    manager = tasks_core.TaskManager(buffer_size=3)
    snapshot, _ = run_demo(manager, {"durationMs": 600, "intervalMs": 100})  # 6 progress + done
    record = manager.require(snapshot.task_id)
    assert len(record.events) == 3  # deque 上限
    batch = manager.events_after(snapshot.task_id, last_event_id=0)
    assert [event.id for event in batch.events] == [5, 6, 7]  # 头 4 条已被挤出
    assert batch.terminal_reached is True
    assert batch.events[-1].data == {"finishReason": "stop", "usage": None}


def test_stream_events_from_middle_replays_tail() -> None:
    """``stream_events(last_event_id=N)``：从中途续订（不重复已消费的事件）。"""

    async def scenario() -> list[int]:
        manager = tasks_core.TaskManager()
        snapshot = manager.create("demo_progress", {"durationMs": 300, "intervalMs": 100})
        await drain(manager, snapshot.task_id)
        return [event.id async for event in manager.stream_events(snapshot.task_id, last_event_id=2)]

    assert asyncio.run(scenario()) == [3, 4]


def test_wait_for_events_times_out_with_empty_batch() -> None:
    """空闲等待：超时返回空批次（消费方据此产出心跳），任务随后继续推进。"""

    async def scenario() -> tuple[bool, bool]:
        manager = tasks_core.TaskManager()
        snapshot = manager.create("demo_progress", {"durationMs": 600, "intervalMs": 300})
        first = await manager.wait_for_events(snapshot.task_id, timeout=0.05)  # 300ms 才第一条
        await drain(manager, snapshot.task_id)
        return first.is_empty, manager.get(snapshot.task_id).status == "completed"

    empty, completed = asyncio.run(scenario())
    assert empty is True
    assert completed is True


def test_get_task_reports_pending_or_running_immediately_after_create() -> None:
    """创建后立刻查询：状态是 pending / running（同一个事件循环内不可能是终局）。"""

    async def scenario() -> tasks_core.TaskSnapshot:
        manager = tasks_core.TaskManager()
        snapshot = manager.create("demo_progress", {"durationMs": 60_000, "intervalMs": 1_000})
        current = manager.get(snapshot.task_id)
        assert current.status in {"pending", "running"}
        assert current.finished_at is None
        await manager.cancel(snapshot.task_id)  # 清场：不留长跑任务
        return current

    assert asyncio.run(scenario()).kind == "demo_progress"


# ---------------------------------------------------------------------------
# 内存上限（32 上限的逐出策略）
# ---------------------------------------------------------------------------


def test_memory_cap_evicts_oldest_terminal_records_fifo() -> None:
    """超过上限时 FIFO 逐出最老的**终局**任务（保留最近的任务）。"""

    async def scenario() -> tuple[list[str], list[str], int, str]:
        manager = tasks_core.TaskManager(max_tasks=2)
        ids: list[str] = []
        for _ in range(3):
            snapshot = manager.create("demo_progress", {"durationMs": 100, "intervalMs": 50})
            ids.append(snapshot.task_id)
            await drain(manager, snapshot.task_id)
        return ids, manager.task_ids(), manager.record_count(), manager.get(ids[-1]).kind

    ids, kept, count, _kind = asyncio.run(scenario())
    assert count == 2
    assert kept == ids[1:]  # 最老的终局任务被逐出
    assert ids[0] not in kept


def test_running_task_is_never_evicted() -> None:
    """``pending`` / ``running`` 任务绝不逐出（并发 > 上限时表临时超限，但不丢活任务）。"""

    async def scenario() -> tuple[list[str], int, str]:
        manager = tasks_core.TaskManager(max_tasks=1)
        running = manager.create("demo_progress", {"durationMs": 60_000, "intervalMs": 1_000})
        done = manager.create("demo_progress", {"durationMs": 100, "intervalMs": 50})
        await drain(manager, done.task_id)
        ids = manager.task_ids()
        await manager.cancel(running.task_id)
        return ids, manager.record_count(), running.task_id

    ids, count, running_id = asyncio.run(scenario())
    assert ids[0] == running_id  # 活着的那条（先创建）没有被逐出
    assert len(ids) == 2 and count == 2


# ---------------------------------------------------------------------------
# 参数 / id 错误路径
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "params"),
    [
        ("vectorize", {}),  # D3+ 才有的 kind（本轮必须拒绝）
        ("", None),
        ("CHAT", None),
        ("chat", {"messages": []}),
        ("chat", {"messages": [{"role": "user"}]}),
        ("chat", {"messages": [{"role": "user", "content": "  "}]}),
        ("chat", {"messages": [{"role": "", "content": "hi"}]}),
        ("chat", {"messages": [{"role": "user", "content": "hi"}], "page": "unknown"}),
        ("chat", {"messages": [{"role": "user", "content": "hi"}], "unknownField": 1}),
        ("chat", "not-an-object"),
        ("demo_progress", {"stages": []}),
        ("demo_progress", {"stages": ["", "二"]}),
        ("demo_progress", {"durationMs": "10s"}),
        ("demo_progress", {"intervalMs": 1.5}),
        ("demo_progress", {"unknownField": 1}),
    ],
)
def test_invalid_kind_or_params_raise_task_invalid(
    kind: str, params: object
) -> None:
    """未知 kind / params 形状非法 → ``TaskInvalidError``（api 层映射 422 TASK_INVALID）。"""

    async def scenario() -> None:
        manager = tasks_core.TaskManager()
        with pytest.raises(tasks_core.TaskInvalidError):
            manager.create(kind, params)  # type: ignore[arg-type]

    asyncio.run(scenario())


def test_create_outside_event_loop_raises_runtime_error() -> None:
    """不在事件循环内创建任务 = 编程错误（⛔ 不静默降级 / 不吞）。"""
    manager = tasks_core.TaskManager()
    with pytest.raises(RuntimeError):
        manager.create("demo_progress", {"durationMs": 100})


def test_unknown_task_id_raises_not_found() -> None:
    """未知 id：查询 / 等待 / 取消三路都抛 ``TaskNotFoundError``（api 层映射 404）。"""

    async def scenario() -> None:
        manager = tasks_core.TaskManager()
        with pytest.raises(tasks_core.TaskNotFoundError):
            manager.get("deadbeef")
        with pytest.raises(tasks_core.TaskNotFoundError):
            await manager.wait_for_events("deadbeef", timeout=0.01)
        with pytest.raises(tasks_core.TaskNotFoundError):
            await manager.cancel("deadbeef")

    asyncio.run(scenario())


def test_demo_progress_events_have_no_llm_traffic() -> None:
    """demo_progress 完全不碰 LLM 层（零网络，纯节奏）。"""
    manager = tasks_core.TaskManager(
        chat_client_factory=lambda endpoint, page: pytest.fail("demo_progress 不该建客户端")  # type: ignore[arg-type,return-value]
    )
    snapshot, events = run_demo(manager, {"durationMs": 100, "intervalMs": 50})
    assert [event.event for event in events] == ["progress", "progress", "done"]
    assert manager.get(snapshot.task_id).status == "completed"


def test_task_kind_literal_matches_registry() -> None:
    """kind 枚举与 params 模型注册表**同源**（D3 扩 kind 时两处一起改）。"""
    from typing import get_args

    assert set(get_args(tasks_core.TaskKind)) == set(tasks_core.TASK_KINDS)
    assert set(tasks_core.TASK_KINDS) == set(tasks_core._PARAMS_MODELS)  # noqa: SLF001 - 同模块契约自查
