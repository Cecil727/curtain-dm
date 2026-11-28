"""《帷幕》统一长任务模型（core 层；架构文档 §2.2「统一任务模型」行 + §4.4）。

模块职责
--------
所有 >10s 的操作（向量化构建、不全书版本替换、模组解析三轮流程、批量曲库打标）一律走
这**一套**任务模型：``POST /api/tasks`` 创建 → ``task_id`` → SSE ``/api/tasks/{id}/events``
推进度 → ``POST /api/tasks/{id}/cancel`` 可取消（架构文档 §4.4）。

本模块是**进程内内存态**的任务管理器：⛔ 不含任何 HTTP 概念——无状态码、无请求体、
无路由、无 SSE 文本格式（``event:`` / ``id:`` / ``data:`` 的序列化一律在
``app/api/modules/tasks.py``，架构文档 §4.1）。错误类型在这里定义，到 HTTP 错误码的映射
也在 api 层。

契约出处：架构文档 §4.4（统一长任务模型）+ PRD v2.10（单次回复长度上限 → chat 任务的
``max_tokens``）+ PRD v2.11（思维链 thinking 事件）+ R3 排期验收（假长任务进度条 + 取消生效）。

事件缓冲与 id
-------------
每个任务持有一条 ``deque(maxlen=5000)`` 事件缓冲，元素是 :class:`TaskEvent`
（``id`` / ``event`` / ``data``）。``id`` 在**任务内**从 1 单调递增、无空洞。
``chat`` kind 的 ``id`` 直接取 :attr:`LlmStreamEvent.seq`（**契约零转换**：事件名 =
``event_name``、``id`` = ``seq``、``data`` = ``data``，api 层只做 ``json.dumps``）。

状态机
------
``pending → running → completed | cancelled | failed``：

- ``done{finishReason:"stop"|"length"}`` → ``completed``
- ``done{finishReason:"aborted"}`` → ``cancelled``（取消路径；⛔ 不是 ``completed``）
- ``error`` → ``failed``

内存上限与持久化
----------------
最多保留 :data:`DEFAULT_MAX_TASKS` = 32 条任务记录；超限时按 FIFO **逐出最老的终局任务**
（``pending`` / ``running`` 任务绝不逐出，因此并发 >32 时表会临时超过上限）。

内存态始终是任务运行真相；R4 起任务**终局快照**另写 ``business.db/tasks`` 审计表
（task_id / kind / status / created_at / finished_at / error_code），供 FIFO 逐出或进程重启
后单查回退。**事件流不落盘**（SSE 缓冲仍纯内存），因此重启后不可续订历史事件；db 写失败
只记服务端错误，⛔ 不改变任务终局语义。

并发口径
--------
单 uvicorn 进程单事件循环：同步点全部走 :class:`asyncio.Condition`，⛔ 不引入线程锁 / 多线程
假设。取消信号（``asyncio.CancelledError``）在 :meth:`LlmClient.chat_stream` 层**照常传播**
（其 docstring 的现行约定），**本模块的 task runner 是唯一合法捕获点**——捕获后必须以
``done{finishReason:"aborted"}`` 收尾。
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal, ParamSpec, TypeVar
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from pydantic.alias_generators import to_camel

from app.core import config as config_core
from app.core import console as console_core
from app.core import candidates as candidates_core
from app.core import memory_points as memory_points_core
from app.core import prepare_source
from app.core import npc_roster as npc_roster_core
from app.core import npc_chat as npc_chat_core
from app.core.npc_scope import NpcSessionScope
from app.core import npc_archive as npc_archive_core
from app.core import ingest as ingest_core
from app.core import task_recovery
from app.core.dialog_timing import DialogTiming

# 复盘 M1：时间戳归一 fsatomic 单点（保留私有别名，调用点零改动）
from app.core.fsatomic import utc_now_iso as _utc_now_iso
from app.core.llm.client import CHAT_TOTAL_TIMEOUT_SECONDS
from app.core.llm.reasoning import build_console_reasoning_payload
from app.core.llm import (
    ERROR_CODE_INSUFFICIENT_BALANCE,
    ERROR_CODE_INVALID_KEY,
    ERROR_CODE_NOT_CONFIGURED,
    ERROR_CODE_UPSTREAM_ERROR,
    FINISH_REASON_ABORTED,
    FINISH_REASON_LENGTH,
    FINISH_REASON_STOP,
    ChatResult,
    LlmClient,
    LlmError,
    sanitize_message,
    build_thinking_payload,
)
from app.db import npc_sessions
from app.db.tasks_store import TaskRecord, save_task_record


_Args = ParamSpec("_Args")
_Result = TypeVar("_Result")


async def wait_for_profile_io(call: Callable[_Args, _Result], *args: _Args.args,
                              **kwargs: _Args.kwargs) -> _Result:
    """协程被取消时，仍等已提交给线程的档案写操作退出。"""
    worker = asyncio.create_task(asyncio.to_thread(call, *args, **kwargs))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        await asyncio.gather(worker, return_exceptions=True)
        raise

#: 记忆点第二次调用的总超时与截断救济预算倍率。
RESCUE_TIMEOUT_SECONDS: Final[float] = 240.0
RESCUE_TOKEN_MULTIPLIER: Final[int] = 3


@dataclass(frozen=True, slots=True)
class _MemoryPointAttempt:
    phase: str
    outcome: Literal["success", "length", "parse", "llm"]
    elapsed_s: float
    completion_tokens: int | None
    err: LlmError | memory_points_core.MemoryPointParseError | npc_roster_core.AssembledCardParseError | None
    timeout_s: float

    def brief(self) -> str:
        if self.outcome == "length":
            if self.completion_tokens is None:
                return "截断（finish_reason=length）"
            rate = round(self.completion_tokens / self.elapsed_s) if self.elapsed_s > 0 else 0
            return (f"截断（completion_tokens={self.completion_tokens}，"
                    f"耗时 {self.elapsed_s:.1f}s，速率约 {rate} tok/s）")
        if self.outcome == "parse":
            return str(self.err) if isinstance(self.err, memory_points_core.MemoryPointParseError) else "解析失败"
        if isinstance(self.err, LlmError):
            cause = self.err.__cause__
            if isinstance(cause, TimeoutError) or "超时" in self.err.message or "Timeout" in self.err.message:
                return f"超时（{self.timeout_s:g} 秒）"
            return sanitize_message(self.err.message)
        return "成功"


#: 本模块 logger（执行体内部异常的服务端留痕；⛔ 只记类型 + 任务标识，不记参数原文）
_LOGGER = logging.getLogger(f"uvicorn.error.{__name__}")


async def resolve_generation_extras(
    endpoint: config_core.LlmEndpointConfig | None, page: str, max_tokens: int | None,
    *, client: LlmClient | None = None,
) -> dict | None:
    """任务私有端点快照缓存检测（失败也缓存），不在角色循环重复探测。"""
    if endpoint is None:
        return None
    if endpoint.reasoning_model is None:
        detector = client if client is not None else build_chat_client(endpoint, page)
        try:
            detected = await detector.detect_reasoning()
        except LlmError as exc:
            _LOGGER.warning("生成前思维链检测失败：page=%s code=%s", page, exc.code)
            endpoint.reasoning_model = False  # 本任务降级，不落盘，下次任务仍可重嗅。
        else:
            await asyncio.to_thread(
                config_core.set_reasoning_model, page, detected, endpoint=endpoint,
            )
            endpoint.reasoning_model = detected
    return (build_thinking_payload(endpoint.base_url, max_tokens)
            if endpoint.reasoning_model else None)


class _GenerationStreamClient:
    """生成流补扩展参数；总控台可单独指定分类参数，NPC 默认原样委托。"""

    def __init__(self, client: LlmClient, extra_payload: dict | None,
                 *, classification_payload: dict | None = None) -> None:
        self._client = client
        self._extra_payload = extra_payload
        self._classification_payload = classification_payload

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def chat(self, *args: Any, **kwargs: Any) -> Any:
        if self._classification_payload is not None:
            kwargs["extra_payload"] = self._classification_payload
        return self._client.chat(*args, **kwargs)

    def chat_stream(self, *args: Any, **kwargs: Any) -> Any:
        return self._client.chat_stream(*args, **kwargs, extra_payload=self._extra_payload)


# ---------------------------------------------------------------------------
# 常量（唯一出处；测试直接引用，避免魔法数字漂移）
# ---------------------------------------------------------------------------

TaskKind = Literal["chat", "demo_progress", "module_ingest", "console_chat", "npc_candidates", "npc_memory_points", "npc_assembly", "npc_chat", "npc_archive"]
"""任务类型（D4R1 起四种；扩点在 :data:`_PARAMS_MODELS` + :meth:`TaskManager._run`）。"""

#: 全部合法 kind（api 层的 422 文案与测试白名单共用）
TASK_KINDS: Final[tuple[str, ...]] = (
    "chat",
    "demo_progress",
    "module_ingest",
    "console_chat",
    "npc_candidates",
    "npc_memory_points",
    "npc_assembly",
    "npc_chat",
    "npc_archive",
)

TaskStatus = Literal["pending", "running", "completed", "cancelled", "failed"]
"""任务状态机取值（见模块 docstring）。"""

#: 终局状态（终局后一切写操作 no-op）
TERMINAL_STATUSES: Final[frozenset[str]] = frozenset({"completed", "cancelled", "failed"})

#: 终局事件名（``done`` / ``error`` 是唯一两种收尾）
TERMINAL_EVENTS: Final[frozenset[str]] = frozenset({"done", "error"})

#: 内存里最多保留的任务记录数（超出时 FIFO 逐出最老的终局任务）
DEFAULT_MAX_TASKS: Final[int] = 32

#: 每任务事件缓冲上限（超长流丢头容忍；终局事件另有引用兜底，见 :attr:`_TaskRecord.terminal_event`）
DEFAULT_EVENT_BUFFER_SIZE: Final[int] = 5000

#: demo_progress 的默认参数（R3 验收载体：假长任务进度条 + 取消生效）
DEFAULT_DEMO_DURATION_MS: Final[int] = 10_000
DEFAULT_DEMO_INTERVAL_MS: Final[int] = 500
DEMO_MIN_DURATION_MS: Final[int] = 100
DEMO_MAX_DURATION_MS: Final[int] = 120_000
DEMO_MIN_INTERVAL_MS: Final[int] = 50
DEMO_MAX_INTERVAL_MS: Final[int] = 5_000

#: 默认四段中文阶段名（stages 省略时使用；D3 的真长任务按自己的阶段名传参覆盖）
DEFAULT_DEMO_STAGES: Final[tuple[str, ...]] = ("准备", "读取素材", "处理数据", "收尾入库")

#: 执行体**内部意外异常**（编程缺陷）的兜底错误码。
#: 沿用 R2 ``probe`` catch-all 的先例（内部错误 → ``LLM_UPSTREAM_ERROR`` + 脱敏 message），
#: ⛔ 不新增错误码（红线 2：只允许既有 12 码 + ``TASK_NOT_FOUND`` / ``TASK_INVALID``）。
ERROR_CODE_TASK_INTERNAL: Final[str] = ERROR_CODE_UPSTREAM_ERROR

#: params 校验（camelCase 契约字段名；⛔ 未知字段直接拒绝）
_PARAMS_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


# ---------------------------------------------------------------------------
# 错误类型（⛔ 不含 HTTP 语义：状态码与 error_code 由 api 层映射）
# ---------------------------------------------------------------------------


class TaskError(Exception):
    """任务类错误基类。"""


class TaskInvalidError(TaskError):
    """任务类型不在枚举内，或 params 形状非法（api 层映射为 422 ``TASK_INVALID``）。

    异常消息只给**字段路径 + 原因**，⛔ 不回显输入值（params 里可能出现用户对话正文）。
    """


class TaskNotFoundError(TaskError):
    """任务 id 不存在（api 层映射为 404 ``TASK_NOT_FOUND``）。"""

    def __init__(self, task_id: str) -> None:
        super().__init__(f"任务不存在：{task_id}")
        self.task_id = task_id


class TaskInvariantError(TaskError):
    """任务内部不变量被破坏（事件 id 不连续 / 终局后又追加事件）= 编程缺陷。

    由 task runner 的兜底网捕获并以 ``error`` 事件收尾（保证终局必然存在）。
    """


# ---------------------------------------------------------------------------
# 定型对象
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TaskEvent:
    """任务缓冲里的一条事件（``id`` / 事件名 / JSON-ready ``data``）。

    ⛔ 本对象不含任何 SSE 文本（``event:`` / ``id:`` / ``data:`` 行由 api 层拼）。
    """

    id: int
    event: str
    data: Mapping[str, object]

    @property
    def is_terminal(self) -> bool:
        """是否是终局事件（``done`` / ``error``）。"""
        return self.event in TERMINAL_EVENTS


@dataclass(frozen=True, slots=True)
class TaskSnapshot:
    """任务对外快照（``GET /api/tasks/{id}`` 与创建响应的数据源）。"""

    task_id: str
    kind: str
    status: str
    created_at: str
    finished_at: str | None


@dataclass(frozen=True, slots=True)
class EventBatch:
    """一次「取事件」的结果（供 SSE 消费方驱动心跳与收尾）。

    Attributes:
        events: ``id`` 大于游标的全部事件（可能为空 = 本次没有新事件）。
        terminal_reached: 该任务的终局事件**已经产出**且游标已越过它——消费方可以收流。
    """

    events: tuple[TaskEvent, ...]
    terminal_reached: bool

    @property
    def is_empty(self) -> bool:
        """本次没有新事件（消费方据此产出心跳，而不是空转）。"""
        return not self.events


# ---------------------------------------------------------------------------
# params 模型（按 kind 校验；⛔ HTTP 无关）
# ---------------------------------------------------------------------------


class ChatMessageParams(BaseModel):
    """chat 任务的一条消息（OpenAI-compatible ``{role, content}``）。"""

    model_config = _PARAMS_CONFIG

    role: str
    content: str

    @field_validator("role", "content")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空")
        return value


class ChatTaskParams(BaseModel):
    """``chat`` 任务的参数（PRD v2.10：``max_tokens`` 由 consoleMaxTokens 供给）。

    - ``messages``：非空消息序列（一条都不给无法生成）；
    - ``page``：取哪一页的端点配置（默认 ``play``；⛔ 未配置不回退，走 error 事件终局）。
    """

    model_config = _PARAMS_CONFIG

    messages: list[ChatMessageParams] = Field(min_length=1)
    page: str = "play"

    @field_validator("page")
    @classmethod
    def _validate_page(cls, value: str) -> str:
        if value not in config_core.PAGE_NAMES:
            # 页面白名单唯一出处 = config.PAGE_NAMES（⛔ 不在本模块另抄一份）
            raise ValueError(f"page 仅支持 {' / '.join(config_core.PAGE_NAMES)}")
        return value

    def as_llm_messages(self) -> list[dict[str, str]]:
        """投影成 LLMClient 需要的消息序列。"""
        return [{"role": item.role, "content": item.content} for item in self.messages]


class DemoProgressParams(BaseModel):
    """``demo_progress`` 任务的参数（R3 验收载体 + D3 真长任务的样板）。

    越界的 ``durationMs`` / ``intervalMs`` 一律 **clamp** 到合法区间（不是报错）：
    进度演示属于工具性调用，用户手滑给了 ``0`` 也应得到一条有界的假进度而不是 422。
    """

    model_config = _PARAMS_CONFIG

    duration_ms: int = DEFAULT_DEMO_DURATION_MS
    interval_ms: int = DEFAULT_DEMO_INTERVAL_MS
    stages: list[str] = Field(default_factory=lambda: list(DEFAULT_DEMO_STAGES))

    @field_validator("duration_ms")
    @classmethod
    def _clamp_duration(cls, value: int) -> int:
        return min(DEMO_MAX_DURATION_MS, max(DEMO_MIN_DURATION_MS, value))

    @field_validator("interval_ms")
    @classmethod
    def _clamp_interval(cls, value: int) -> int:
        return min(DEMO_MAX_INTERVAL_MS, max(DEMO_MIN_INTERVAL_MS, value))

    @field_validator("stages")
    @classmethod
    def _validate_stages(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("stages 不能是空列表（省略 = 默认四段阶段名）")
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("stages 的元素必须是非空字符串")
        return value


class ModuleIngestParams(BaseModel):
    """``module_ingest`` 任务的参数（D3-R3，F-02-4 ①线：模组文件投喂向量化）。

    - ``file_paths``：本机**绝对路径**列表（文件或目录；目录由管线递归展开）。非空、
      上限 :data:`app.core.ingest.MAX_BATCH_FILES`。直接罗列的文件须落在扩展名白名单
      （``.txt / .docx / .pdf``）内；目录条目不在此校验——展开后白名单外文件由管线
      **拒绝并计数**（⛔ 不静默跳过，拍板 #6）；
    - ``module_name``：可选模组名（省略 = 清单首个候选文件的主文件名，管线定版）。
    """

    model_config = _PARAMS_CONFIG

    file_paths: list[str] = Field(min_length=1, max_length=ingest_core.MAX_BATCH_FILES)
    module_name: str | None = None

    @field_validator("file_paths")
    @classmethod
    def _validate_file_paths(cls, value: list[str]) -> list[str]:
        for raw in value:
            if not raw.strip():
                raise ValueError("filePaths 的元素必须是非空路径字符串")
            path = Path(raw.strip())
            if not path.is_absolute():
                raise ValueError("filePaths 必须是本机绝对路径")
            if not path.is_dir() and (
                path.suffix.lower() not in ingest_core.SUPPORTED_EXTENSIONS
            ):
                raise ValueError("filePaths 直接罗列的文件仅支持 .txt / .docx / .pdf")
        return value

    @field_validator("module_name")
    @classmethod
    def _validate_module_name(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("moduleName 不能是空白字符串（省略 = 默认主文件名）")
        return value


class NpcCandidatesParams(BaseModel):
    """候选提取任务参数；只接受非空模组名。"""

    model_config = _PARAMS_CONFIG
    module_name: str = Field(min_length=1)

    @field_validator("module_name")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空")
        return value.strip()

class NpcMemoryPointsParams(NpcCandidatesParams):
    """记忆点任务参数；省略 characterId 保持整体生成。"""

    character_id: str | None = Field(default=None, min_length=1)


class NpcAssemblyParams(BaseModel):
    """装配任务只收候选 id，模组信息来自已确认状态。"""

    model_config = _PARAMS_CONFIG
    character_id: str = Field(min_length=1)

    @field_validator("character_id")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空")
        return value.strip()


class ConsoleChatParams(BaseModel):
    """``console_chat`` 任务的参数（D4R1 拍板 #5：总控台自由对话 F-01-2）。

    - ``query``：主持人提问（非空；≤ :data:`app.core.console.MAX_QUERY_CHARS` 字，
      PRD 待确认 #3 默认口径 = 4000）；
    - ``top_k``：检索条数（1..20，默认 8）；
    - ``profile``：**创建任务时锁定的档案快照**（D4R3 起创建即要求激活档案）——
      runner 只读快照，⛔ 不再读 ``config.active_profile``；总控台属档案级功能，
      无激活档案时创建阶段直接 409 ``PROFILE_REQUIRED``。
    """

    model_config = _PARAMS_CONFIG

    query: str = Field(min_length=1, max_length=console_core.MAX_QUERY_CHARS)
    top_k: int = Field(
        default=console_core.DEFAULT_TOP_K,
        ge=console_core.MIN_TOP_K,
        le=console_core.MAX_TOP_K,
    )
    profile: str | None = None
    retry_of: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("query")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("不能为空")
        return value


_PARAMS_MODELS: Final[dict[str, type[BaseModel]]] = {
    "chat": ChatTaskParams,
    "console_chat": ConsoleChatParams,
    "demo_progress": DemoProgressParams,
    "module_ingest": ModuleIngestParams,
    "npc_candidates": NpcCandidatesParams,
    "npc_memory_points": NpcMemoryPointsParams,
    "npc_assembly": NpcAssemblyParams,
    "npc_chat": npc_chat_core.NpcChatParams,
    "npc_archive": npc_archive_core.NpcArchiveParams,
}


def describe_validation_error(exc: ValidationError) -> str:
    """把 params 校验失败压成「字段路径：原因」清单（⛔ 不回显输入值）。"""
    parts = [
        f"{'.'.join(str(part) for part in error.get('loc', ())) or 'params'}："
        f"{error.get('msg', '取值非法')}"
        for error in exc.errors()
    ]
    return "、".join(parts) if parts else "形状非法"


def validate_task_params(kind: str, params: Mapping[str, object] | None) -> BaseModel:
    """按 kind 校验并规范化 params（``None`` = 全用该 kind 的默认值）。

    Args:
        kind: 任务类型（须在 :data:`TASK_KINDS` 内）。
        params: 原始 params（camelCase 键，与 HTTP 契约同形）。

    Returns:
        校验通过的 params 模型实例（:class:`ChatTaskParams` / :class:`DemoProgressParams`）。

    Raises:
        TaskInvalidError: kind 不在枚举内，或 params 形状 / 取值非法。
    """
    model = _PARAMS_MODELS.get(kind)
    if model is None:
        raise TaskInvalidError(f"未知任务类型（支持：{' / '.join(TASK_KINDS)}）")
    if params is None:
        payload: dict[str, object] = {}
    elif isinstance(params, Mapping):
        payload = dict(params)
    else:
        # ⛔ 不静默当成空对象：形状非法就明说（api 层的 pydantic 也会先拦一道）
        raise TaskInvalidError("params 必须是对象（键值对）或省略")
    try:
        return model.model_validate(payload)
    except ValidationError as exc:
        raise TaskInvalidError(
            f"params 不符合 {kind} 的形状要求（{exc.error_count()} 处失败："
            f"{describe_validation_error(exc)}）"
        ) from None


# ---------------------------------------------------------------------------
# 内部记录
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class _TaskRecord:
    """一个任务的全部进程内状态（⛔ 不对外暴露；对外只给 :class:`TaskSnapshot` / :class:`TaskEvent`）。"""

    task_id: str
    kind: str
    params: BaseModel
    #: module_ingest 在**创建时**锁定激活档案规范名（拍板 #7：任务中途切换档案
    #: 不影响本任务写入目标）；其余 kind 恒为 ``None``
    locked_profile: str | None = None
    status: str = "pending"
    created_at: str = ""
    finished_at: str | None = None
    events: deque[TaskEvent] = field(default_factory=lambda: deque(maxlen=DEFAULT_EVENT_BUFFER_SIZE))
    condition: asyncio.Condition = field(default_factory=asyncio.Condition)
    terminal_event: TaskEvent | None = None
    runner: asyncio.Task[None] | None = None
    next_event_id: int = 1
    cancel_requested: bool = False
    persistence_attempted: bool = False
    memory_points_enabled: bool = True
    checkpoint: task_recovery.TaskCheckpoint | None = None
    retain_checkpoint: bool = False

    @property
    def is_terminal(self) -> bool:
        """任务是否已到终局（终局后一切写操作 no-op）。"""
        return self.status in TERMINAL_STATUSES

    def snapshot(self) -> TaskSnapshot:
        """投影出对外快照。"""
        return TaskSnapshot(
            task_id=self.task_id,
            kind=self.kind,
            status=self.status,
            created_at=self.created_at,
            finished_at=self.finished_at,
        )

    def events_after(self, cursor: int) -> list[TaskEvent]:
        """取 ``id > cursor`` 的全部缓冲事件（FIFO 有序）。"""
        return [event for event in self.events if event.id > cursor]

    def collect(self, cursor: int) -> EventBatch:
        """按游标收集事件；缓冲丢头时用单独持有的终局事件兜底（见模块 docstring）。"""
        pending = self.events_after(cursor)
        if pending:
            return EventBatch(
                events=tuple(pending),
                terminal_reached=any(event.is_terminal for event in pending),
            )
        terminal = self.terminal_event
        if terminal is None:
            return EventBatch(events=(), terminal_reached=False)
        if terminal.id > cursor:
            return EventBatch(events=(terminal,), terminal_reached=True)
        # 终局事件已被消费方写过（游标已越过它）→ 收流
        return EventBatch(events=(), terminal_reached=True)


#: chat 任务的客户端工厂签名（测试注入 ``httpx.MockTransport`` 用）
ChatClientFactory = Callable[[config_core.LlmEndpointConfig | None, str], LlmClient]


def build_chat_client(
    endpoint: config_core.LlmEndpointConfig | None, page: str
) -> LlmClient:
    """默认的 chat 任务客户端工厂（**测试接缝**：monkeypatch 本函数即可注入 MockTransport）。"""
    return LlmClient(endpoint, page=page)


# ---------------------------------------------------------------------------
# 任务管理器
# ---------------------------------------------------------------------------


class TaskManager:
    """进程内任务管理器（单事件循环；见模块 docstring 的并发与内存口径）。

    Args:
        max_tasks: 内存里最多保留的任务记录数（默认 :data:`DEFAULT_MAX_TASKS`）。
        buffer_size: 每任务事件缓冲上限（默认 :data:`DEFAULT_EVENT_BUFFER_SIZE`）。
        chat_client_factory: chat 任务的客户端工厂（默认 :func:`build_chat_client`；
            测试注入 MockTransport 走这里）。
        memory_point_concurrency: 记忆点任务同时处理的角色数。
    """

    def __init__(
        self,
        *,
        max_tasks: int = DEFAULT_MAX_TASKS,
        buffer_size: int = DEFAULT_EVENT_BUFFER_SIZE,
        chat_client_factory: ChatClientFactory | None = None,
        memory_point_concurrency: Literal[1, 2] = 2,
    ) -> None:
        self._max_tasks = max_tasks
        self._buffer_size = buffer_size
        self._chat_client_factory = chat_client_factory
        self._memory_point_concurrency = memory_point_concurrency
        self._records: dict[str, _TaskRecord] = {}
        self._profile_operations: dict[str, Literal["upload", "delete"]] = {}

    @contextmanager
    def profile_operation(self, profile: str, operation: Literal["upload", "delete"]) -> Iterator[None]:
        """在异步请求交还事件循环前占位，避免上传、启动任务与删档越过对方。"""
        key = profile.casefold()
        guarded_kinds = None if operation == "delete" else ("module_ingest",)
        if key in self._profile_operations or self.has_active_task_for_profile(profile, kinds=guarded_kinds):
            raise config_core.ProfileBusyError(f"档案仍有操作进行中，请稍后重试：{profile}")
        config_core.resolve_profile_name(profile)
        self._profile_operations[key] = operation
        try:
            yield
        finally:
            del self._profile_operations[key]

    # -- 创建 / 查询 -------------------------------------------------------

    def create(
        self, kind: str, params: Mapping[str, object] | None = None, *,
        profile: str | None = None, checkpoint: task_recovery.TaskCheckpoint | None = None,
    ) -> TaskSnapshot:
        """创建任务并立刻调度执行体（返回创建瞬间的快照）。

        ⚠️ 创建**不检查** LLM 配置是否可用：``chat`` 任务的 NOT_CONFIGURED / INVALID_KEY
        等一律以 SSE ``error`` 事件终局（单一错误路径），⛔ 不在创建阶段拒绝。

        Args:
            kind: 任务类型（:data:`TASK_KINDS` 内）。
            params: 参数（省略 / ``None`` = 该 kind 的默认值）。

        Returns:
            创建瞬间的 :class:`TaskSnapshot`（``status="pending"``）。

        Raises:
            TaskInvalidError: kind 不在枚举内，或 params 形状非法。
            app.core.config.ProfileRequiredError: ``module_ingest`` / ``console_chat`` 创建时无激活
                档案（创建即拒绝；api 层映射 409 ``PROFILE_REQUIRED``）。
            RuntimeError: 不在事件循环内调用（编程错误，⛔ 不静默降级）。
        """
        if kind == "module_ingest" and checkpoint is not None and checkpoint.plan is not None:
            # 已有原清单时恢复不重新展开路径，目录搬走后仍可按每个条目校验归档原件。
            validated = ModuleIngestParams.model_construct(file_paths=checkpoint.file_paths,
                                                           module_name=checkpoint.module_name)
        else:
            validated = validate_task_params(kind, params)
        # 必须在事件循环内（执行体要走 asyncio.create_task）：无循环时直接炸，不静默降级
        asyncio.get_running_loop()
        locked_profile: str | None = None
        if kind in ("module_ingest", "npc_candidates", "npc_memory_points", "npc_assembly"):
            # 拍板 #7：投喂任务在**创建时**解析并锁定激活档案规范名（任务中途
            # 用户切换档案不影响本任务写入目标）；无激活档案创建即拒绝。
            locked_profile = profile if profile is not None else config_core.require_active_profile()
            if kind == "npc_candidates":
                if not isinstance(validated, NpcCandidatesParams):
                    raise TaskInvariantError("npc_candidates 任务参数形状丢失")
                candidates_core.validate_module(locked_profile, validated.module_name)
            elif kind == "npc_memory_points":
                if not isinstance(validated, NpcMemoryPointsParams):
                    raise TaskInvariantError("npc_memory_points 任务参数形状丢失")
                module_id = candidates_core.validate_module(locked_profile, validated.module_name)
                candidate_state = candidates_core.read_state(locked_profile)
                characters = memory_points_core.characters_from_state(candidate_state, validated.module_name)
                prepare_source.require_current(locked_profile, module_id, candidate_state.get("moduleRevision"))
                if validated.character_id is not None and not any(
                    item["id"] == validated.character_id for item in characters
                ):
                    raise npc_roster_core.CharacterNotFoundError("此角色不属于已确认的目标角色")
            elif kind == "npc_assembly":
                if not isinstance(validated, NpcAssemblyParams):
                    raise TaskInvariantError("npc_assembly 任务参数形状丢失")
                state, _ = npc_roster_core.validate_assembly(locked_profile, validated.character_id)
                npc_roster_core.points_snapshot(locked_profile, state, validated.character_id)
        elif kind == "npc_archive":
            locked_profile = config_core.require_active_profile()
            with npc_roster_core._LOCK:
                npc_roster_core.require_item(locked_profile, validated.npc_id)
        elif kind == "npc_chat":
            profile = config_core.require_active_profile()
            npc_roster_core.require_item(profile, validated.npc_id)
            validated = validated.model_copy(update={"profile": profile})
        elif kind == "console_chat":
            # D4R3 收紧：总控台属档案级功能，创建时解析并锁定激活档案规范名。
            # runner 只用这个快照，任务中途切换档案不影响写入目标。
            validated = validated.model_copy(
                update={"profile": config_core.require_active_profile()}
            )
            if validated.retry_of is not None:
                try:
                    console_core.session_store.require_latest_turn(
                        validated.profile, validated.query, validated.retry_of,
                    )
                except console_core.session_store.SessionConflictError as exc:
                    raise TaskInvalidError(str(exc)) from exc
        target_profile = locked_profile or getattr(validated, "profile", None)
        if target_profile is not None:
            operation = self._profile_operations.get(target_profile.casefold())
            if operation == "delete" or (kind == "module_ingest" and (
                (operation == "upload" and profile is None)
                or self.has_active_task_for_profile(target_profile, kinds=("module_ingest",))
            )):
                raise config_core.ProfileBusyError(f"档案仍有操作进行中，请稍后重试：{target_profile}")
            if kind == "npc_memory_points" and self.has_active_task_for_profile(target_profile, kinds=("npc_memory_points",)):
                raise config_core.ProfileBusyError(f"档案正在生成记忆点，请稍后重试：{target_profile}")
        record = _TaskRecord(
            task_id=uuid4().hex,
            kind=kind,
            params=validated,
            status="pending",
            created_at=_utc_now_iso(),
            events=deque(maxlen=self._buffer_size),
            locked_profile=locked_profile,
        )
        if kind == "npc_candidates":
            record.memory_points_enabled = config_core.load_config().memory_points_enabled
        if kind in task_recovery.TRACKED_KINDS and locked_profile is not None:
            if checkpoint is None:
                source_files = validated.file_paths if isinstance(validated, ModuleIngestParams) else []
                module_name = getattr(validated, "module_name", None)
                checkpoint = task_recovery.TaskCheckpoint(
                    id=record.task_id, task_id=record.task_id, kind=kind,
                    label=module_name or (Path(source_files[0]).name if source_files else None),
                    file_paths=source_files, module_name=module_name,
                )
            record.checkpoint = checkpoint.model_copy(update={"task_id": record.task_id})
            task_recovery.save(locked_profile, record.checkpoint)
        self._records[record.task_id] = record
        self._evict_overflow()
        record.runner = asyncio.create_task(
            self._run(record), name=f"curtain-task-{record.task_id}"
        )
        return record.snapshot()

    def checkpoint_running(self, checkpoint: task_recovery.TaskCheckpoint) -> bool:
        record = self._records.get(checkpoint.task_id)
        return record is not None and not record.is_terminal

    def resume_ingest(self, profile: str, checkpoint: task_recovery.TaskCheckpoint) -> TaskSnapshot:
        if checkpoint.kind != "module_ingest":
            raise TaskInvalidError("请在备团页重新发起生成")
        if self.checkpoint_running(checkpoint) or profile.casefold() in self._profile_operations:
            raise config_core.ProfileBusyError("这次投喂仍在运行")
        return self.create("module_ingest", {"filePaths": checkpoint.file_paths, "moduleName": checkpoint.module_name},
                           profile=profile, checkpoint=checkpoint)

    def dismiss_checkpoint(self, profile: str, checkpoint: task_recovery.TaskCheckpoint) -> None:
        if self.checkpoint_running(checkpoint) or profile.casefold() in self._profile_operations:
            raise config_core.ProfileBusyError("该档案的任务仍在运行")
        task_recovery.remove(profile, checkpoint)

    def get(self, task_id: str) -> TaskSnapshot:
        """取任务快照。

        Raises:
            TaskNotFoundError: 任务 id 不存在（含已被 FIFO 逐出 / 进程重启后）。
        """
        return self.require(task_id).snapshot()

    def require(self, task_id: str) -> _TaskRecord:
        """按 id 取任务记录（内部 + 测试用；对外只给快照）。"""
        record = self._records.get(task_id)
        if record is None:
            raise TaskNotFoundError(task_id)
        return record

    # -- 事件读取（回放 + 实时 tail 的原料） -------------------------------

    def events_after(self, task_id: str, *, last_event_id: int | None = None) -> EventBatch:
        """立即取一次事件（不等待）；语义同 :meth:`wait_for_events` 的一次性版本。"""
        record = self.require(task_id)
        return record.collect(_normalize_cursor(last_event_id))

    async def wait_for_events(
        self,
        task_id: str,
        *,
        last_event_id: int | None = None,
        timeout: float | None = None,
    ) -> EventBatch:
        """等待「``id > last_event_id`` 的新事件」最多 ``timeout`` 秒。

        - ``last_event_id=None`` = 从头回放；比缓冲头部更老的游标 **从头部回放**（超长流
          丢头容忍，见模块 docstring）；
        - **真超时**才返回空批次（消费方据此产出 SSE 心跳）；``timeout=None`` = 无限等待。

        ⚠️ 状态变更唤醒不提前返回（复盘 S9，S4 改造时暴露的潜伏缺陷）：``_notify``
        的 ``notify_all`` 也会唤醒本等待者，旧实现「被唤醒但无新事件」时立即返回空
        批次——基线里 ``_run`` 首个 ``_notify`` 与首个事件落缓冲之间零挂起点，从未
        触发；S4 引入 ``to_thread`` 挂起点后暴露（等待者被 running 通知提前放空，
        取消竞态窗口内首事件丢失）。现循环等待直到「有新事件 / 终局 / 真超时」，
        空批次 ⇔ 真超时（心跳语义不变，且不再被状态通知打出多余心跳）。

        Raises:
            TaskNotFoundError: 任务 id 不存在。
        """
        record = self.require(task_id)
        cursor = _normalize_cursor(last_event_id)
        loop = asyncio.get_running_loop()
        deadline = None if timeout is None else loop.time() + timeout
        async with record.condition:
            while True:
                batch = record.collect(cursor)
                if batch.events or batch.terminal_reached:
                    return batch
                remaining = None if deadline is None else deadline - loop.time()
                if remaining is not None and remaining <= 0:
                    return batch
                try:
                    # asyncio.timeout(None) = 不限时；外部取消（CancelledError）照常
                    # 传播，仅超时才转 TimeoutError（condition.wait 被超时取消时会
                    # 先重新拿锁再抛，async with 的持锁语义不被破坏）。
                    async with asyncio.timeout(remaining):
                        await record.condition.wait()
                except TimeoutError:
                    return record.collect(cursor)

    async def stream_events(
        self, task_id: str, *, last_event_id: int | None = None
    ) -> AsyncIterator[TaskEvent]:
        """从头（或从 ``last_event_id`` 之后）回放并持续 tail，直到写出终局事件。

        供非 HTTP 消费方（后续内部流程 / 测试）复用同一套回放语义；HTTP 门面
        （``app/api/modules/tasks.py``）需要夹心跳，因此自己驱动 :meth:`wait_for_events`。
        """
        cursor = _normalize_cursor(last_event_id)
        while True:
            # 游标语义 = 「已消费到哪条 id」；0 = 从头回放（与 last_event_id=None 等价）
            batch = await self.wait_for_events(task_id, last_event_id=cursor)
            for event in batch.events:
                cursor = event.id
                yield event
            if batch.terminal_reached:
                return

    # -- 取消 --------------------------------------------------------------

    async def cancel(self, task_id: str, *, wait: bool = True) -> TaskSnapshot:
        """幂等取消任务，已终局的任务直接返回快照。

        投喂在当前文件处理完成后停止。``wait=False`` 允许调用者提前拿到快照，
        再通过 SSE 等待终局。其余任务等待执行体收尾。

        Raises:
            TaskNotFoundError: 任务 id 不存在。
        """
        record = self.require(task_id)
        if record.is_terminal:
            return record.snapshot()
        if record.kind == "module_ingest":
            record.cancel_requested = True
            if wait and record.runner is not None:
                await asyncio.wait({record.runner})
            return record.snapshot()
        if record.cancel_requested:
            return record.snapshot()
        record.cancel_requested = True
        runner = record.runner
        if runner is not None and not runner.done():
            runner.cancel()
            # 等执行体收尾（asyncio.wait 不重抛其异常；执行体自己会落 done(aborted)）
            await asyncio.wait({runner})
        if not record.is_terminal:
            # 「取消早于执行体首步」：asyncio 把 CancelledError 直接抛进尚未启动的协程，
            # 执行体里的 except 网没机会运行 → 这里补上与执行体一致的终局事件。
            await self._append(
                record, "done", {"finishReason": FINISH_REASON_ABORTED, "usage": None}
            )
            await self._notify(record)
        return record.snapshot()

    # -- 执行体（task runner：CancelledError 的唯一合法捕获点） --------------

    async def _run(self, record: _TaskRecord) -> None:
        """任务执行体 wrapper：跑具体 kind 的执行体 + 保证「终局必然存在」。"""
        clock = asyncio.get_running_loop().time
        started = clock()
        record.status = "running"
        await self._notify(record)
        cancelled = False
        try:
            if record.kind == "chat":
                await self._run_chat(record)
            elif record.kind == "console_chat":
                await self._run_console_chat(record)
            elif record.kind == "module_ingest":
                await self._run_module_ingest(record)
            elif record.kind == "npc_candidates":
                await self._run_npc_candidates(record)
            elif record.kind == "npc_memory_points":
                await self._run_npc_memory_points(record)
            elif record.kind == "npc_archive":
                await self._run_npc_archive(record)
            elif record.kind == "npc_chat":
                await self._run_npc_chat(record)
            elif record.kind == "npc_assembly":
                await self._run_npc_assembly(record)
            else:
                await self._run_demo_progress(record)
        except asyncio.CancelledError:
            # ⛔ chat_stream 层不吞取消（其 docstring 约定）——本层是唯一合法捕获点，
            # 捕获后必须以 done{finishReason:"aborted"} 收尾（红线 7）。
            cancelled = True
        except npc_sessions.SessionConflictError as exc:
            await self._append(record, "error", {"errorCode": "SESSION_CONFLICT", "message": str(exc)})
        except prepare_source.ModuleRevisionChanged as exc:
            await self._append(record, "error", {"errorCode": prepare_source.REVISION_ERROR_CODE, "message": str(exc)})
        except Exception as exc:  # noqa: BLE001 - 长任务执行体的兜底网（单一错误路径）
            message = sanitize_message(str(exc)) or "无细节"
            _LOGGER.warning(
                "任务执行体异常：kind=%s taskId=%s type=%s", record.kind, record.task_id,
                type(exc).__name__,
            )
            await self._append(
                record,
                "error",
                {
                    "errorCode": ERROR_CODE_TASK_INTERNAL,
                    "message": f"任务执行体内部错误（{type(exc).__name__}）：{message}",
                },
            )
        if cancelled:
            record.retain_checkpoint = not record.cancel_requested
            await self._append(
                record, "done", {"finishReason": FINISH_REASON_ABORTED, "usage": None}
            )
        if record.terminal_event is None:
            # 执行体返回但没落终局事件（编程缺陷）→ 补 error，保证消费方永远能收到终局
            await self._append(
                record,
                "error",
                {
                    "errorCode": ERROR_CODE_TASK_INTERNAL,
                    "message": "任务执行体没有产出终局事件（内部错误）",
                },
            )
        await self._notify(record)
        _LOGGER.info("任务耗时：kind=%s status=%s elapsed_ms=%.0f",
                     record.kind, record.status, (clock() - started) * 1000)

    async def _run_chat(self, record: _TaskRecord) -> None:
        """``chat`` 执行体：**契约零转换**把 ``chat_stream`` 的事件原样转进缓冲。

        - ``max_tokens`` = ``config.generation.console_max_tokens``（PRD v2.10；``None``
          = 不向上游发送该字段 = 不限制）；
        - 端点解析走 ``resolve_endpoint_config(page)``（⛔ 未配置不回退，由 LlmClient 报
          ``LLM_NOT_CONFIGURED`` → error 事件终局）。
        """
        params = record.params
        if not isinstance(params, ChatTaskParams):  # pragma: no cover - 创建时已定型
            raise TaskInvariantError("chat 任务的 params 形状丢失")
        factory = self._chat_client_factory or build_chat_client
        # 并发口径（复盘 S4）：config 读取是同步磁盘 I/O + 线程锁，一律 to_thread
        # （create() 内的 require_active_profile 是已论证例外：必须在事件循环线程
        # 内执行且为单次小读，见 D1~D3 复盘清单 S4）。
        endpoint = await asyncio.to_thread(
            config_core.resolve_endpoint_config, params.page
        )
        client = factory(endpoint, params.page)
        app_config = await asyncio.to_thread(config_core.load_config)
        max_tokens = app_config.generation.console_max_tokens
        async for event in client.chat_stream(
            params.as_llm_messages(), max_tokens=max_tokens
        ):
            # 零转换：事件名 = event_name、id = seq、data = data（api 层只做 json.dumps）
            await self._append(record, event.event_name, event.data, event_id=event.seq)

    async def _run_console_chat(self, record: _TaskRecord) -> None:
        """``console_chat`` 执行体：检索 → prompt → chat_stream（四事件零转换透传）。

        - 检索范围 = 全局库恒查 + **档案快照**对应的模组库（存在才查；
          ⛔ 不调 ``require_active_profile()``）；
        - 端点 = 开团页既有 page 键（``play``）；``max_tokens`` =
          ``generation.console_max_tokens``（⛔ 不新增第三个配置键）；
        - 失败路径单一：全局资产缺失 → 流内 ``error``（``CORPUS_NOT_FOUND``）；
          LLM 五码由 ``chat_stream`` 自身以 error 事件收尾（本层零转换透传）；
        - 终局 ``done`` 载荷追加 ``result.references``（知识库依据，拍板 #5）。
        """
        params = record.params
        if not isinstance(params, ConsoleChatParams):  # pragma: no cover - 创建时已定型
            raise TaskInvariantError("console_chat 任务的 params 形状丢失")
        timing = DialogTiming("console_chat", record.task_id)
        factory = self._chat_client_factory or build_chat_client
        with timing.stage("config"):
            app_config = await asyncio.to_thread(config_core.load_config)
            endpoint = config_core.resolve_endpoint_config(
                console_core.CONSOLE_CHAT_PAGE, app_config=app_config,
            )
        max_tokens = app_config.generation.console_max_tokens
        raw_client = factory(endpoint, console_core.CONSOLE_CHAT_PAGE)
        # 只有已知官方端点可下发模式参数，兼容端点沿用上游默认。
        base_url = endpoint.base_url if endpoint is not None else ""
        client = _GenerationStreamClient(
            raw_client, None,
            classification_payload=build_console_reasoning_payload(base_url, "lookup", max_tokens),
        )

        def answer_client_factory(mode: str) -> LlmClient:
            return _GenerationStreamClient(
                raw_client, build_console_reasoning_payload(base_url, mode, max_tokens),
            )

        async def emit(
            event: str, data: Mapping[str, object], event_id: int | None
        ) -> None:
            """把一条事件写进任务缓冲（``event_id`` = chat_stream 的 ``seq``）。"""
            await self._append(record, event, data, event_id=event_id)
            timing.observe(event, data)

        try:
            async with (raw_client.reuse_connection() if isinstance(raw_client, LlmClient) else nullcontext()):
                await console_core.run_console_chat(
                    query=params.query,
                    top_k=params.top_k,
                    profile=params.profile,
                    client=client,
                    max_tokens=max_tokens,
                    emit=emit,
                    retry_of=params.retry_of,
                    answer_client_factory=answer_client_factory,
                    timing=timing,
                )
        except console_core.CorpusUnavailableError as exc:
            await emit(
                "error",
                {
                    "errorCode": console_core.ERROR_CODE_CORPUS_NOT_FOUND,
                    "message": sanitize_message(str(exc))
                    or "全局知识库资产不可用",
                },
                None,
            )
        finally:
            timing.log()

    async def _run_npc_chat(self, record: _TaskRecord) -> None:
        timing = DialogTiming("npc_chat", record.task_id)
        try:
            await self._stream_npc_chat(record, timing)
        finally:
            timing.log()

    async def _stream_npc_chat(self, record: _TaskRecord, timing: DialogTiming) -> None:
        params = record.params
        if not isinstance(params, npc_chat_core.NpcChatParams) or params.profile is None:
            raise TaskInvariantError("npc_chat 缺少锁定档案")
        roster, item = await asyncio.to_thread(npc_roster_core.require_item, params.profile, params.npc_id)
        question_id = None
        mode = params.mode
        if params.retry_of is not None:
            question = await asyncio.to_thread(
                npc_sessions.require_latest_question, params.profile, params.npc_id,
                params.retry_of, params.query, params.scope,
            )
            question_id = question["id"]
            mode = question["mode"] or mode
        with timing.stage("history"):
            history = await asyncio.to_thread(
                npc_chat_core.build_history, params.profile, params.npc_id,
                task_id=params.retry_of or record.task_id, before_id=question_id, scope=params.scope,
                sizes=timing.input_chars,
            )
        if params.retry_of is None:
            # 同步短事务是开始提交边界，取消不会留下后台线程延迟写入。
            npc_roster_core.append_session_message(
                params.profile, params.npc_id, task_id=record.task_id, role="user",
                content=params.query, mode=mode, scope=params.scope,
            )
        regular = item["characterId"] != candidates_core.ZERO_ITEM["id"]
        timing.route = "regular" if regular else "zero"
        endpoint = await asyncio.to_thread(config_core.resolve_endpoint_config, "npc")
        app_config = await asyncio.to_thread(config_core.load_config)
        max_tokens = app_config.generation.npc_max_tokens
        client = (self._chat_client_factory or build_chat_client)(endpoint, "npc")
        with timing.stage("model_setup"):
            extras = await resolve_generation_extras(endpoint, "npc", max_tokens, client=client)
        try:
            with timing.stage("retrieval"):
                if regular:
                    context, references = await asyncio.to_thread(npc_chat_core.retrieve_regular, params.query)
                else:
                    context, references = await asyncio.to_thread(npc_chat_core.retrieve, params.query, profile=params.profile)
        except console_core.CorpusUnavailableError as exc:
            data = {
                "errorCode": console_core.ERROR_CODE_CORPUS_NOT_FOUND,
                "message": sanitize_message(str(exc)) or "全局知识库资产不可用",
            }
            await self._append(record, "error", data)
            timing.observe("error", data)
            return
        with timing.stage("prompt"):
            persona = npc_chat_core.extract_persona(item["card"])
            points = item["points"] if regular else None
            prompt = await asyncio.to_thread(
                npc_chat_core.render_prompt, mode, persona=persona, context=context,
                history=history, question=params.query, module_name=roster["moduleName"],
                points=points,
            )
        timing.input_chars.update(
            persona=len(persona), memory_points=sum(len(point["text"]) for point in points or ()),
            evidence=len(context), prompt=len(prompt),
        )
        client = _GenerationStreamClient(client, extras)
        tokens: list[str] = []
        async for event in client.chat_stream([{"role": "user", "content": prompt}], max_tokens=max_tokens):
            data = event.data
            if event.event_name == "token":
                tokens.append(data["delta"])
            if event.event_name == "done":
                if data.get("finishReason") in ("stop", "length"):
                    # 最后取消边界在提交前；提交至终局发布之间没有可取消的磁盘 await。
                    await asyncio.sleep(0)
                    content = "".join(tokens)
                    if params.retry_of is None:
                        npc_roster_core.append_session_message(
                            params.profile, params.npc_id, task_id=record.task_id, role="assistant",
                            content=content, mode=mode, scope=params.scope,
                        )
                    else:
                        if not content.strip():
                            data = {
                                "errorCode": ERROR_CODE_UPSTREAM_ERROR,
                                "message": "重新生成未返回正文，已保留原回答。",
                            }
                            await self._append(record, "error", data, event_id=event.seq)
                            timing.observe("error", data)
                            return
                        npc_archive_core.replace_latest_answer(
                            params.profile, params.npc_id, retry_of=params.retry_of, task_id=record.task_id,
                            query=params.query, content=content, mode=mode, scope=params.scope,
                        )
                data = dict(data) | {"result": {"mode": mode, "references": references}}
            await self._append(record, event.event_name, data, event_id=event.seq)
            timing.observe(event.event_name, data)

    async def _run_demo_progress(self, record: _TaskRecord) -> None:
        """``demo_progress`` 执行体：每 ``intervalMs`` 产一条 ``progress``，走完发 ``done``。

        事件形状：``progress`` = ``{"percent": int 0-100 单调不减, "stage": str}``；
        终局 = ``done{"finishReason":"stop","usage":null}``（与 core/llm 的 done 同构）。
        """
        params = record.params
        if not isinstance(params, DemoProgressParams):  # pragma: no cover - 创建时已定型
            raise TaskInvariantError("demo_progress 任务的 params 形状丢失")
        steps = max(1, math.ceil(params.duration_ms / params.interval_ms))
        interval_seconds = params.interval_ms / 1000
        for step in range(1, steps + 1):
            await asyncio.sleep(interval_seconds)
            percent = min(100, (step * 100) // steps)
            await self._append(
                record,
                "progress",
                {"percent": percent, "stage": _stage_for(step, steps, params.stages)},
            )
        await self._append(
            record, "done", {"finishReason": FINISH_REASON_STOP, "usage": None}
        )

    async def _run_module_ingest(self, record: _TaskRecord) -> None:
        """按原清单逐文件提交，确认结果落盘后再开始下一文件。"""
        params = record.params
        profile = record.locked_profile
        checkpoint = record.checkpoint
        if not isinstance(params, ModuleIngestParams) or profile is None or checkpoint is None:
            raise TaskInvariantError("module_ingest 任务缺少参数、锁定档案或检查点")

        plan = checkpoint.plan
        if plan is None:
            await self._append(record, "progress", {"percent": 0, "stage": "清单"})
            planning = time.perf_counter()
            plan = await asyncio.to_thread(ingest_core.build_plan, params.file_paths, params.module_name, profile)
            checkpoint.plan = plan
            checkpoint.label = checkpoint.label or plan.module_name
            await wait_for_profile_io(task_recovery.save, profile, checkpoint)
            _LOGGER.info("投喂清单：files=%s plan_ms=%.0f", len(plan.candidates), (time.perf_counter() - planning) * 1000)
        plan.started_at = time.perf_counter()
        outcomes = dict(checkpoint.outcomes)
        total = len(plan.candidates)
        if total:
            await self._append(
                record, "progress", {"percent": 5 + (90 * len(outcomes)) // total,
                                     "stage": f"解析入库（{len(outcomes)}/{total}）"}
            )
            for item in plan.candidates:
                if record.cancel_requested:
                    break
                if item.rel_path in outcomes:
                    continue
                outcome = await wait_for_profile_io(ingest_core.ingest_one, item, plan)
                outcomes[item.rel_path] = outcome
                if outcome.archive != ingest_core.ARCHIVE_FAILED and outcome.detail != "stale_purge_failed":
                    checkpoint.outcomes[item.rel_path] = outcome
                    await wait_for_profile_io(task_recovery.save, profile, checkpoint)
                await self._append(
                    record, "progress",
                    {"percent": 5 + (90 * len(outcomes)) // total,
                     "stage": f"解析入库（{len(outcomes)}/{total}）"},
                )
        report = ingest_core.finalize_report(plan, list(outcomes.values()))
        pending = total - len(checkpoint.outcomes)
        record.retain_checkpoint = pending > 0
        if not record.cancel_requested:
            await self._append(record, "progress", {"percent": 100, "stage": "收尾"})
        await self._append(
            record,
            "done",
            {
                "finishReason": FINISH_REASON_ABORTED if record.cancel_requested else FINISH_REASON_STOP,
                "usage": None,
                "result": {**report.to_event_payload(), "pending": pending},
            },
        )

    async def _run_npc_candidates(self, record: _TaskRecord) -> None:
        """分批覆盖模组，校验候选出处后合并人物。"""
        params = record.params
        if not isinstance(params, NpcCandidatesParams):
            raise TaskInvariantError("npc_candidates 任务参数形状丢失")
        profile = record.locked_profile
        if profile is None:
            raise TaskInvariantError("npc_candidates 任务缺少锁定档案")
        await self._append(record, "progress", {"percent": 5, "stage": "读取清单"})
        module_id = await asyncio.to_thread(candidates_core.validate_module, profile, params.module_name)
        await self._append(record, "progress", {"percent": 15, "stage": "读取原文分段"})
        source = await asyncio.to_thread(prepare_source.read_snapshot, profile, module_id)
        batches = list(prepare_source.batches(source.passages))
        if not batches:
            await self._append(record, "error", {"errorCode": ERROR_CODE_UPSTREAM_ERROR,
                "message": "此模组没有已入库的可解析正文，请先完成投喂。"})
            return
        endpoint = await asyncio.to_thread(config_core.resolve_endpoint_config, "prepare")
        app_config = await asyncio.to_thread(config_core.load_config)
        factory = self._chat_client_factory or build_chat_client
        client = factory(endpoint, "prepare")
        extras = await resolve_generation_extras(
            endpoint, "prepare", app_config.generation.npc_max_tokens, client=client,
        )
        await asyncio.sleep(0)  # LLM 前取消边界
        discovered = []
        try:
            for index, batch in enumerate(batches):
                await self._append(record, "progress", {"percent": 30 + 54 * index // len(batches),
                    "stage": f"提取出场人格（原文批次 {index + 1}/{len(batches)}）"})
                prompt = await asyncio.to_thread(candidates_core.render_prompt, params.module_name, prepare_source.render(batch))
                for attempt in range(2):
                    result = await client.chat(
                        [{"role": "user", "content": prompt}],
                        max_tokens=app_config.generation.npc_max_tokens,
                        extra_payload=extras,
                    )
                    try:
                        if result.finish_reason == FINISH_REASON_LENGTH:
                            raise candidates_core.CandidateParseError("上游输出截断")
                        discovered.extend(candidates_core.parse_candidates(result.content, batch))
                        break
                    except candidates_core.CandidateParseError:
                        if attempt == 1:
                            raise LlmError(ERROR_CODE_UPSTREAM_ERROR,
                                f"候选清单解析失败（原文批次 {index + 1}/{len(batches)} 重试后仍无完整 JSON 数组）")
        except LlmError as exc:
            await self._append(record, "error", exc.to_event_data())
            return
        await self._append(record, "progress", {"percent": 85, "stage": "解析入库"})
        items = candidates_core.merge_candidates(discovered)
        state = candidates_core.new_state(params.module_name, module_id, result.model, False, items,
            memory_points_enabled=record.memory_points_enabled, module_revision=source.revision)
        await asyncio.to_thread(prepare_source.require_current, profile, module_id, source.revision)
        await asyncio.sleep(0)  # 落盘前取消边界；落盘后无 await，避免取消留下半成品
        candidates_core.write_state(profile, state)
        await self._append(record, "progress", {"percent": 95, "stage": "收尾"})
        await self._append(record, "done", {
            "finishReason": FINISH_REASON_STOP,
            "usage": None,
            "result": {
                "moduleName": params.module_name,
                "moduleId": module_id,
                "itemCount": len(items),
                "truncated": False,
            },
        })
    async def _run_npc_memory_points(self, record: _TaskRecord) -> None:
        """角色独立取证并有界并发，按 selectedIds 顺序保存。"""
        params = record.params
        if not isinstance(params, NpcMemoryPointsParams) or record.locked_profile is None:
            raise TaskInvariantError("npc_memory_points 缺少参数或锁定档案")
        profile = record.locked_profile
        candidate_state = await asyncio.to_thread(candidates_core.read_state, profile)
        manual_memory = candidate_state.get("memoryPointsEnabled", True) if candidate_state else True
        characters = memory_points_core.characters_from_state(candidate_state, params.module_name)
        if params.character_id is not None:
            characters = [item for item in characters if item["id"] == params.character_id]
            if not characters:
                raise npc_roster_core.CharacterNotFoundError("此角色不属于已确认的目标角色")
        total = len(characters)
        await self._append(record, "progress", {"percent": 5, "stage": f"读取原文证据（角色 0/{total}）"})
        module_id = await asyncio.to_thread(candidates_core.validate_module, profile, params.module_name)
        source = await asyncio.to_thread(prepare_source.read_snapshot, profile, module_id)
        prepare_source.include_revision(source, candidate_state.get("moduleRevision"))
        truncated = False
        previous = await asyncio.to_thread(memory_points_core.read_state, profile) if params.character_id is not None else None
        if previous and (previous.get("moduleName"), previous.get("moduleId")) == (params.module_name, module_id):
            if (previous.get("moduleRevision") != source.revision or
                previous.get("candidateGeneration", candidate_state["generatedAt"]) != candidate_state["generatedAt"]):
                raise prepare_source.ModuleRevisionChanged("记忆点来自旧模组或候选批次，请重新生成全部记忆点。")
        else:
            previous = None
        endpoint = await asyncio.to_thread(config_core.resolve_endpoint_config, "prepare")
        app_config = await asyncio.to_thread(config_core.load_config)
        factory = self._chat_client_factory or build_chat_client
        client = factory(endpoint, "prepare")
        await resolve_generation_extras(
            endpoint, "prepare", app_config.generation.npc_max_tokens, client=client,
        )
        clock = asyncio.get_running_loop().time
        evidence_started = clock()
        sentences = await asyncio.to_thread(
            lambda: tuple(prepare_source.character_sentences(source, keep_known_clause=True)),
        )
        _LOGGER.info("记忆点证据准备：roles=%s elapsed_ms=%.0f", total, (clock() - evidence_started) * 1000)
        items = []
        failed_characters = []
        model = endpoint.model if endpoint is not None else ""
        discarded_total = 0
        retry_count = 0
        rate_limit_count = 0
        pause_until = 0.0
        throttle = asyncio.Lock()
        deepseek_json = endpoint is not None and urlsplit(endpoint.base_url).hostname == "api.deepseek.com"

        async def request(
            prompt: str, max_tokens: int | None, *, rescue: bool = False, repair: bool = False,
        ) -> ChatResult:
            nonlocal rate_limit_count, pause_until
            async with (throttle if rate_limit_count else nullcontext()):
                if pause_until > clock():
                    await asyncio.sleep(max(0.0, pause_until - clock()))
                options = {"total_timeout_seconds": RESCUE_TIMEOUT_SECONDS} if rescue else {}
                try:
                    extras = await resolve_generation_extras(endpoint, "prepare", max_tokens)
                    if deepseek_json:
                        if repair:
                            extras = {"thinking": {"type": "disabled"}}
                        extras = {**(extras or {}), "response_format": {"type": "json_object"}}
                    return await client.chat(
                        [{"role": "user", "content": prompt}], max_tokens=max_tokens,
                        extra_payload=extras, **options,
                    )
                except LlmError as exc:
                    if exc.status_code == 429:
                        rate_limit_count += 1
                        pause_until = clock() + 1.0
                    raise

        async def generate(character: dict) -> tuple[dict, str | None, bool, int, str | None]:
            nonlocal retry_count
            role = {"characterId": character["id"], "characterName": character["name"]}
            short_name = prepare_source.short_character_name(character, candidate_state["items"])
            evidence, limited = await asyncio.to_thread(
                prepare_source.character_evidence, source, character, sentences=sentences, short_name=short_name,
            )
            if not evidence:
                return {**role, "points": []}, None, limited, 0, None
            aliases = list(character.get("aliases") or [])
            if short_name and short_name not in aliases:
                aliases.append(short_name)
            character_context = "、".join(aliases) or "无其他称呼"
            if character.get("summary"):
                character_context += f"\n候选摘要（仅用于识别角色）：{character['summary']}"
            evidence_text = prepare_source.render(evidence, locations=False)
            max_tokens = app_config.generation.npc_max_tokens
            attempts: list[_MemoryPointAttempt] = []
            repair = False
            generated = None
            for attempt in range(2):
                retry_count += attempt
                phase = "首次调用" if attempt == 0 else "救济调用"
                timeout_s = CHAT_TOTAL_TIMEOUT_SECONDS if attempt == 0 else RESCUE_TIMEOUT_SECONDS
                started = time.perf_counter()
                completion_tokens = None
                err = None
                try:
                    if generated is None:
                        prompt = await asyncio.to_thread(
                            memory_points_core.render_prompt,
                            params.module_name, character["name"], character_context,
                            evidence_text, repair=repair,
                        )
                        result = await request(prompt, max_tokens, rescue=attempt > 0, repair=repair)
                        completion_tokens = result.usage.completion_tokens if result.usage is not None else None
                        if result.finish_reason != FINISH_REASON_LENGTH:
                            points, discarded = memory_points_core.parse_memory_points(result.content, evidence)
                            generated = (points, discarded, result.model)
                            repair = False
                    if generated is not None:
                        points, discarded, role_model = generated
                        extracted_count = len(points)
                        if points:
                            review_budget = min(max_tokens, 2048) if max_tokens is not None else None
                            review_prompt = memory_points_core.render_review(
                                character["name"], aliases, points, evidence, repair=repair,
                            )
                            review = await request(review_prompt, review_budget, rescue=attempt > 0, repair=repair)
                            if review.finish_reason != FINISH_REASON_STOP:
                                raise memory_points_core.MemoryPointParseError("核验解析失败：模型未完整返回编号")
                            reviewed = memory_points_core.reviewed_points(review.content, points)
                            discarded += len(points) - len(reviewed)
                            points = reviewed
                        # 同样记录成功阶段耗时，便于与失败、截断的两段样本对照。
                        _LOGGER.info("角色记忆点生成：attempt=%s evidence=%s extracted=%s accepted=%s elapsed_ms=%.0f",
                                     attempt + 1, len(evidence), extracted_count, len(points),
                                     (time.perf_counter() - started) * 1000)
                        return {**role, "points": points}, None, limited, discarded, role_model
                    outcome = "length"
                    repair = True
                    if attempt == 0 and max_tokens is not None:
                        max_tokens *= RESCUE_TOKEN_MULTIPLIER
                except (LlmError, memory_points_core.MemoryPointParseError) as exc:
                    err = exc
                    outcome = "llm" if isinstance(exc, LlmError) else "parse"
                    if isinstance(exc, memory_points_core.MemoryPointParseError):
                        repair = True
                        _LOGGER.info("记忆点格式失败：attempt=%s detail=%s", attempt + 1, str(exc))
                attempts.append(_MemoryPointAttempt(
                    phase, outcome, max(0.0, time.perf_counter() - started),
                    completion_tokens, err, timeout_s,
                ))
                if isinstance(err, LlmError):
                    config_errors = (ERROR_CODE_NOT_CONFIGURED, ERROR_CODE_INVALID_KEY, ERROR_CODE_INSUFFICIENT_BALANCE)
                    if err.code in config_errors or err.status_code == 404:
                        raise err
                    if err.status_code is not None and 400 <= err.status_code < 500 and err.status_code not in (408, 429):
                        break
            reason = "；".join(f"{entry.phase}：{entry.brief()}" for entry in attempts)
            return role, reason, limited, 0, None

        generation_started = clock()
        completed = 0
        work = iter(enumerate(characters, start=1))
        results = {}

        async def worker() -> None:
            nonlocal completed
            for index, character in work:
                await asyncio.sleep(0)
                await self._append(record, "progress", {
                    "percent": 5 + (90 * completed) // total,
                    "stage": f"生成记忆点（角色 {index}/{total}：{character['name']}）",
                })
                results[index] = await generate(character)
                await asyncio.sleep(0)
                completed += 1
                await self._append(record, "progress", {
                    "percent": 5 + (90 * completed) // total, "stage": f"已处理角色 {completed}/{total}",
                })

        try:
            if min(total, self._memory_point_concurrency) <= 1:
                await worker()
            else:
                jobs = [asyncio.create_task(worker()) for _ in range(self._memory_point_concurrency)]
                try:
                    await asyncio.gather(*jobs)
                finally:
                    for job in jobs:
                        if not job.done():
                            job.cancel()
                    await asyncio.gather(*jobs, return_exceptions=True)
        except LlmError as exc:
            await self._append(record, "error", exc.to_event_data())
            return
        for index in sorted(results):
            row, reason, limited, discarded, role_model = results[index]
            truncated = truncated or limited
            discarded_total += discarded
            model = role_model or model
            if reason is None:
                items.append(row)
            else:
                failed_characters.append({**row, "reason": reason})
        _LOGGER.info("记忆点模型阶段：roles=%s concurrency=%s retries=%s rate_limits=%s elapsed_ms=%.0f",
                     total, self._memory_point_concurrency, retry_count, rate_limit_count, (clock() - generation_started) * 1000)
        state = memory_points_core.new_state(params.module_name, module_id, model, truncated, items, failed_characters,
            module_revision=source.revision, candidate_generation=candidate_state["generatedAt"])
        if previous:
            state["truncated"] = state["truncated"] or previous["truncated"]
            replacement = {item["characterId"]: item for item in items}
            merged = []
            for item in previous["items"]:
                if item["characterId"] != params.character_id:
                    merged.append(item)
                elif item["characterId"] in replacement:
                    merged.append(replacement.pop(item["characterId"]))
            state["items"] = [*merged, *replacement.values()]
            state["failedCharacters"] = [
                item for item in previous["failedCharacters"] if item["characterId"] != params.character_id
            ] + failed_characters
        if not manual_memory:
            state["confirmed"] = True
            state["confirmedAt"] = _utc_now_iso()
        await asyncio.to_thread(prepare_source.require_current, profile, module_id, source.revision)
        await asyncio.sleep(0)  # 原子落盘前最后取消边界
        if candidates_core.read_state(profile) != candidate_state:
            raise prepare_source.ModuleRevisionChanged("出场人格确认结果已变化，请重新生成记忆点。")
        if previous is not None and memory_points_core.read_state(profile) != previous:
            raise prepare_source.ModuleRevisionChanged("记忆点已变化，请重新生成该角色的记忆点。")
        write_started = clock()
        memory_points_core.write_state(profile, state)
        _LOGGER.info("记忆点提交：roles=%s elapsed_ms=%.0f", total, (clock() - write_started) * 1000)
        await self._append(record, "progress", {"percent": 95, "stage": f"收尾（角色 {total}/{total}）"})
        await self._append(record, "done", {
            "finishReason": FINISH_REASON_STOP, "usage": None,
            "result": {"itemCount": sum(len(item["points"]) for item in items),
                       "characterCount": total, "failedCount": len(failed_characters),
                       "truncated": truncated, "discardedCount": discarded_total},
        })

    async def _run_npc_archive(self, record: _TaskRecord) -> None:
        params = record.params
        if not isinstance(params, npc_archive_core.NpcArchiveParams) or record.locked_profile is None:
            raise TaskInvariantError("npc_archive 缺少锁定档案")
        profile = record.locked_profile
        await self._append(record, "progress", {"percent": 5, "stage": "读取新增会话"})
        old, rows, prompt = await asyncio.to_thread(npc_archive_core.generation_input, profile, params.npc_id, params.scope)
        if not rows:
            await self._append(record, "done", {"finishReason": FINISH_REASON_STOP, "usage": None,
                "result": {"archived": False, "messageCount": 0, "contentLength": len(old["content"]) if old else 0,
                           "reason": "no_new_messages"}})
            return
        endpoint = await asyncio.to_thread(config_core.resolve_endpoint_config, "npc")
        client = (self._chat_client_factory or build_chat_client)(endpoint, "npc")
        max_tokens = npc_archive_core.ARCHIVE_MAX_TOKENS
        await resolve_generation_extras(endpoint, "npc", max_tokens, client=client)
        for attempt in range(2):
            await self._append(record, "progress", {"percent": 30 if attempt == 0 else 60,
                "stage": "生成归档叙事" if attempt == 0 else "救济生成归档叙事"})
            try:
                kwargs = {} if attempt == 0 else {"total_timeout_seconds": RESCUE_TIMEOUT_SECONDS}
                result = await client.chat([{"role": "user", "content": prompt}], max_tokens=max_tokens,
                    extra_payload=await resolve_generation_extras(endpoint, "npc", max_tokens), **kwargs)
                if result.finish_reason == FINISH_REASON_LENGTH:
                    raise ValueError("归档生成被截断")
                if result.finish_reason != FINISH_REASON_STOP:
                    raise ValueError("归档生成未正常结束")
                content = npc_archive_core.clean_content(result.content)
                break
            except (LlmError, ValueError):
                if attempt == 1:
                    raise
                max_tokens *= RESCUE_TOKEN_MULTIPLIER
        await self._append(record, "progress", {"percent": 95, "stage": "保存归档卡"})
        await asyncio.sleep(0)  # 落盘前取消边界；同步原子提交后直接终局。
        card = npc_archive_core.commit_generated(profile, params.npc_id, old, rows, content, result.model, params.scope)
        await self._append(record, "done", {"finishReason": FINISH_REASON_STOP, "usage": None,
            "result": {"archived": True, "messageCount": len(rows), "contentLength": len(card["content"])}})

    async def _run_npc_assembly(self, record: _TaskRecord) -> None:
        """第三轮建卡：同款两跳救济，取消只由外层 runner 捕获。"""
        params = record.params
        if not isinstance(params, NpcAssemblyParams) or record.locked_profile is None:
            raise TaskInvariantError("npc_assembly 缺少参数或锁定档案")
        profile = record.locked_profile
        state, character = await asyncio.to_thread(npc_roster_core.validate_assembly, profile, params.character_id)
        points = await asyncio.to_thread(npc_roster_core.points_snapshot, profile, state, params.character_id)
        await self._append(record, "progress", {"percent": 5, "stage": "读取角色证据"})
        source = await asyncio.to_thread(prepare_source.read_snapshot, profile, state["moduleId"])
        prepare_source.include_revision(source, state.get("moduleRevision"))
        zero = params.character_id == candidates_core.ZERO_ITEM["id"]
        if zero:
            evidence = prepare_source.overview(source)
            profile_summary = npc_roster_core.ZERO_PERSONA_SUMMARY
        else:
            evidence, _ = await asyncio.to_thread(prepare_source.character_evidence, source, character)
            profile_summary = "、".join(character.get("aliases") or []) or "无已确认别名"
        prompt = await asyncio.to_thread(
            npc_roster_core.render_prompt, state["moduleName"], character["name"], profile_summary,
            [{"text": point["text"]} for point in points], prepare_source.render(evidence, locations=zero),
        )
        endpoint = await asyncio.to_thread(config_core.resolve_endpoint_config, "prepare")
        app_config = await asyncio.to_thread(config_core.load_config)
        client = (self._chat_client_factory or build_chat_client)(endpoint, "prepare")
        max_tokens = app_config.generation.npc_max_tokens
        await resolve_generation_extras(endpoint, "prepare", max_tokens, client=client)
        attempts: list[_MemoryPointAttempt] = []
        for attempt in range(2):
            await asyncio.sleep(0)
            await self._append(record, "progress", {
                "percent": 30 if attempt == 0 else 60,
                "stage": "生成 NPC 人物卡" if attempt == 0 else "救济生成 NPC 人物卡",
            })
            phase = "首次调用" if attempt == 0 else "救济调用"
            timeout_s = CHAT_TOTAL_TIMEOUT_SECONDS if attempt == 0 else RESCUE_TIMEOUT_SECONDS
            started = time.perf_counter()
            completion_tokens = None
            err = None
            try:
                kwargs = {} if attempt == 0 else {"total_timeout_seconds": RESCUE_TIMEOUT_SECONDS}
                result = await client.chat(
                    [{"role": "user", "content": prompt}], max_tokens=max_tokens,
                    extra_payload=await resolve_generation_extras(endpoint, "prepare", max_tokens), **kwargs,
                )
                completion_tokens = result.usage.completion_tokens if result.usage is not None else None
                if result.finish_reason == FINISH_REASON_LENGTH:
                    outcome = "length"
                    if attempt == 0 and max_tokens is not None:
                        max_tokens *= RESCUE_TOKEN_MULTIPLIER
                else:
                    card = npc_roster_core.parse_assembled_card(result.content)
                    if params.character_id != candidates_core.ZERO_ITEM["id"]:
                        card["name"] = character["name"]
                    outcome = "success"
            except (LlmError, npc_roster_core.AssembledCardParseError) as exc:
                err = exc
                outcome = "llm" if isinstance(exc, LlmError) else "parse"
            attempts.append(_MemoryPointAttempt(
                phase, outcome, max(0.0, time.perf_counter() - started), completion_tokens, err, timeout_s,
            ))
            if outcome == "success":
                break
            if attempt == 1:
                reason = "；".join(f"{entry.phase}：{entry.brief()}" for entry in attempts)
                code = err.code if isinstance(err, LlmError) else ERROR_CODE_UPSTREAM_ERROR
                await self._append(record, "error", LlmError(code, sanitize_message(reason)).to_event_data())
                return
        await self._append(record, "progress", {"percent": 85, "stage": "装配入库"})
        await asyncio.sleep(0)  # 最后取消边界；提交同步原子写，避免取消后线程继续写。
        item = npc_roster_core.append_item(profile, params.character_id, card, "generated", None, points,
            candidate_state=state, module_revision=source.revision)
        await self._append(record, "progress", {"percent": 95, "stage": "收尾"})
        await self._append(record, "done", {
            "finishReason": FINISH_REASON_STOP, "usage": None,
            "result": {key: item[key] for key in ("npcId", "characterId", "name", "origin")} |
                      {"pointCount": len(item["points"])},
        })

    # -- 内部：缓冲与状态 --------------------------------------------------

    async def _append(
        self,
        record: _TaskRecord,
        event: str,
        data: Mapping[str, object],
        *,
        event_id: int | None = None,
    ) -> TaskEvent:
        """把一条事件落进缓冲并唤醒等待者（``id`` 任务内从 1 单调递增、无空洞）。

        Args:
            record: 目标任务记录。
            event: 事件名（``thinking`` / ``token`` / ``progress`` / ``done`` / ``error``…）。
            data: JSON-ready 载荷（⛔ 原样入库、⛔ 不改写字段）。
            event_id: 指定 id（chat 零转换传 ``LlmStreamEvent.seq``）；``None`` = 用自增计数。

        Raises:
            TaskInvariantError: id 不连续 / 终局后又追加事件（编程缺陷）。
        """
        if event in TERMINAL_EVENTS:
            # 先把终局状态定下来，再落审计副本；这保证任务管理器不会再对本任务发出
            # cancel 信号，且消费者看到终局事件时，写库已成功或已明确记录失败。
            if record.checkpoint is not None and record.locked_profile is not None and not (
                record.retain_checkpoint or (record.kind == "module_ingest" and event == "error")
            ):
                try:
                    task_recovery.remove(record.locked_profile, record.checkpoint)
                except OSError:
                    _LOGGER.exception("任务检查点清理失败：taskId=%s", record.task_id)
            self._settle_status_from_event(record, event, data)
            if record.kind != "npc_chat":
                await self._persist_terminal_snapshot(record, event, data)
        async with record.condition:
            if record.terminal_event is not None:
                raise TaskInvariantError("终局事件之后不得再追加事件")
            if event_id is not None and event_id != record.next_event_id:
                raise TaskInvariantError(
                    f"事件 id 不连续：期望 {record.next_event_id}，收到 {event_id}"
                )
            task_event = TaskEvent(id=record.next_event_id, event=event, data=dict(data))
            record.next_event_id += 1
            record.events.append(task_event)
            if task_event.is_terminal:
                record.terminal_event = task_event
            record.condition.notify_all()
        return task_event

    async def _notify(self, record: _TaskRecord) -> None:
        """只唤醒等待者（用于状态变更，不追加事件）。"""
        async with record.condition:
            record.condition.notify_all()

    @staticmethod
    def _settle_status_from_event(
        record: _TaskRecord, event: str, data: Mapping[str, object]
    ) -> None:
        """按终局事件落状态：done.stop/length → completed，done.aborted → cancelled，error → failed。"""
        if event == "error":
            record.status = "failed"
        elif data.get("finishReason") == FINISH_REASON_ABORTED:
            record.status = "cancelled"
        else:
            record.status = "completed"
        if record.finished_at is None:
            record.finished_at = _utc_now_iso()

    async def _persist_terminal_snapshot(
        self,
        record: _TaskRecord,
        event: str,
        data: Mapping[str, object],
    ) -> None:
        """把终局快照写入业务库审计表；失败只记日志，不改变内存态任务终局语义。

        数据库降级是显式选择：内存态仍是运行真相，审计可用性让位于核心任务链路。
        """
        if record.persistence_attempted or not record.is_terminal:
            return
        record.persistence_attempted = True
        error_code: str | None = None
        if event == "error":
            raw_code = data.get("errorCode")
            error_code = str(raw_code) if raw_code is not None else ERROR_CODE_TASK_INTERNAL
        snapshot = record.snapshot()
        assert snapshot.finished_at is not None
        try:
            await asyncio.to_thread(
                save_task_record,
                TaskRecord(
                    task_id=snapshot.task_id,
                    kind=snapshot.kind,
                    status=snapshot.status,
                    created_at=snapshot.created_at,
                    finished_at=snapshot.finished_at,
                    error_code=error_code,
                ),
            )
        except Exception:  # noqa: BLE001 - 审计副本失败不得破坏任务终局语义
            _LOGGER.error(
                "任务终局快照写库失败（内存态继续作为运行真相）：taskId=%s status=%s",
                record.task_id,
                record.status,
                exc_info=True,
            )

    def _evict_overflow(self) -> None:
        """超限时按 FIFO 逐出**最老的终局任务**（``pending`` / ``running`` 绝不逐出）。"""
        if len(self._records) <= self._max_tasks:
            return
        for task_id in list(self._records):
            if len(self._records) <= self._max_tasks:
                break
            if self._records[task_id].is_terminal:
                del self._records[task_id]

    def has_active_task_for_profile(
        self, profile: str, *, kinds: tuple[TaskKind, ...] | None = None, npc_id: str | None = None,
        scope: NpcSessionScope | None = None,
    ) -> bool:
        """目标档案是否有**进行中任务**（D4R3 删除保护的内存扫描）。

        扫描进程内全部非终局记录：``module_ingest`` 读创建时锁定的
        ``locked_profile``，``console_chat`` 读 params.profile 快照。任务表只存终局
        审计快照，内存记录即进行中任务全集，⛔ 不为此引入新持久化。
        """
        wanted = profile.strip().casefold()
        if not wanted:
            return False
        for record in self._records.values():
            if record.is_terminal:
                continue
            if kinds is not None and record.kind not in kinds:
                continue
            if npc_id is not None and getattr(record.params, "npc_id", None) != npc_id:
                continue
            if scope is not None and getattr(record.params, "scope", None) != scope:
                continue
            candidate = record.locked_profile
            if candidate is None:
                raw = getattr(record.params, "profile", None)
                candidate = raw if isinstance(raw, str) else None
            if candidate is not None and candidate.casefold() == wanted:
                return True
        return False

    # -- 观测（测试 / 诊断） ----------------------------------------------

    def record_count(self) -> int:
        """当前保留的任务记录数（32 上限逐出的观测点）。"""
        return len(self._records)

    def task_ids(self) -> list[str]:
        """当前保留的任务 id（FIFO 顺序；测试断逐出顺序用）。"""
        return list(self._records)


def _normalize_cursor(last_event_id: int | None) -> int:
    """把 ``last_event_id`` 归一成游标（``None`` / 负数 / 非整数一律当 0 = 从头回放）。"""
    if last_event_id is None:
        return 0
    return max(0, last_event_id)


def _stage_for(step: int, steps: int, stages: list[str]) -> str:
    """把第 ``step`` 步（1-based，共 ``steps`` 步）映射到阶段名（steps < 阶段数时跳尾）。"""
    index = min(len(stages) - 1, ((step - 1) * len(stages)) // steps)
    return stages[index]


#: 进程内唯一任务管理器（api 层唯一入口；测试可 monkeypatch :func:`get_task_manager`）
_MANAGER: Final[TaskManager] = TaskManager()


def get_task_manager() -> TaskManager:
    """返回进程内唯一任务管理器（事件流不持久化；终局快照由 db 层审计，见模块 docstring）。"""
    return _MANAGER


__all__ = [
    "ChatClientFactory",
    "ChatMessageParams",
    "ChatTaskParams",
    "ConsoleChatParams",
    "DEFAULT_DEMO_DURATION_MS",
    "DEFAULT_DEMO_INTERVAL_MS",
    "DEFAULT_DEMO_STAGES",
    "DEFAULT_EVENT_BUFFER_SIZE",
    "DEFAULT_MAX_TASKS",
    "DemoProgressParams",
    "ERROR_CODE_TASK_INTERNAL",
    "EventBatch",
    "ModuleIngestParams",
    "NpcCandidatesParams",
    "NpcMemoryPointsParams",
    "NpcAssemblyParams",
    "TASK_KINDS",
    "TERMINAL_EVENTS",
    "TERMINAL_STATUSES",
    "TaskError",
    "TaskEvent",
    "TaskInvalidError",
    "TaskInvariantError",
    "TaskKind",
    "TaskManager",
    "TaskNotFoundError",
    "TaskSnapshot",
    "TaskStatus",
    "build_chat_client",
    "resolve_generation_extras",
    "describe_validation_error",
    "get_task_manager",
    "validate_task_params",
]
