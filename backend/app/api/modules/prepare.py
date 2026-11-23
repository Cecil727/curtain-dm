"""备团页模组文件 HTTP 面（``/api/modules``，PRD §7.1 / F-02-4 上传唯一入口；排期 D5R2）。

职责边界：

- 本文件是 **HTTP 门面**：请求 / 响应契约、错误码映射、inbox 落盘编排；
  模组投喂本体（解析 / 向量化 / 归档）全在 ``app.core.ingest`` + ``app.core.tasks``，
  ⛔ 本文件不复刻管线逻辑、⛔ 不直接碰向量库。
- ``main.py`` 只做一行聚合注册（架构文档 §4.1）。
- 错误机制取自 ``app.api.contracts``（``ContractApiRoute`` 薄子类，⛔ 不复刻六件套）；
  本轮新增恰一码 ``MODULE_UPLOAD_INVALID``（422），定义在本模块 —— 与 presets 同范式
  （仅本 HTTP 面消费，⛔ 不进 core 层码表）；无激活档案一律复用既有
  ``PROFILE_REQUIRED``（409，薄子类开 ``handle_profile_required`` 开关）。
- 内容式上传（D5R2 拍板 #1）：``{fileName, contentBase64, moduleName?}``，⛔ 不走 multipart、
  ⛔ 零新增依赖；浏览器侧读不到绝对路径，因此由后端先把内容落 inbox，再把**该绝对路径**
  交给 ``TaskManager.create("module_ingest", ...)``。
- 单文件单任务（拍板 #1）：一次上传 = 一个文件 = 一个 module_ingest 任务；⛔ 不合并、⛔ 不批量。
- inbox 生命周期（D5R3-FIX）：投喂成功且归档成功后，管线清理当前档案的 inbox
  源副本；失败件留在 inbox 供重投。本模块不提供删除端点。
- 并发口径（复盘 S4）：文件读写与 base64 解码一律经 ``asyncio.to_thread``，
  ⛔ 不在事件循环里直接调用。

端点一览
--------

| 方法 | 路径 | 契约 |
|---|---|---|
| POST | ``/api/modules/upload`` | ``{fileName, contentBase64, moduleName?}`` → ``{taskId, fileName, sizeBytes}`` |
| GET | ``/api/modules/files`` | 当前激活档案 inbox + modules 两处文件清单（``stage`` = inbox / archived） |

与 ``app.core.tasks`` 的既有形状关系：``module_ingest`` 的 params 契约（``filePaths`` /
``moduleName``）与 ``TaskManager.create`` 的档案锁定机制**只读消费**，⛔ 本模块不改其形状。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import re
from pathlib import Path, PurePosixPath
from typing import Final, Literal
from uuid import uuid4

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

# 共享响应契约模型来自 contracts.py：错误体形状全站唯一。
from app.api.contracts import (
    ApiError as _ApiError,
    ApiErrorResponse,
    ContractApiRoute,
)

# 无激活档案的 409 复用既有码（tasks 面唯一定义点，⛔ 本模块不另抄一份）。
from app.api.modules.tasks import ERROR_CODE_MODULE_NOT_FOUND, ERROR_CODE_PROFILE_REQUIRED, CreateTaskResponse
from app.core import candidates as candidates_core
from app.core import memory_points as memory_points_core
from app.core import npc_roster as npc_roster_core
from app.core import config as config_core
from app.core import ingest as ingest_core
from app.core import tasks as tasks_core
from app.core import task_recovery
from app.core.fsatomic import atomic_write_bytes
from app.core.tasks import TaskManager

_CAMEL_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

_API_PREFIX = "/api/modules"

#: 本轮**唯一**新增码（D5R2 拍板 #3）：上传体非法（422）。
ERROR_CODE_MODULE_UPLOAD_INVALID: Final[str] = "MODULE_UPLOAD_INVALID"
ERROR_CODE_CANDIDATES_INVALID: Final[str] = "CANDIDATES_INVALID"
ERROR_CODE_CANDIDATES_NOT_CONFIRMED: Final[str] = "CANDIDATES_NOT_CONFIRMED"
ERROR_CODE_MEMORY_POINTS_INVALID: Final[str] = "MEMORY_POINTS_INVALID"

#: 上传文件大小上限（解码后字节数；1B ≤ size ≤ 50MB）。
MAX_UPLOAD_BYTES: Final[int] = 50 * 1024 * 1024

#: inbox 目录名（``save/<档案>/inbox/``）：上传落盘的中转区。
INBOX_DIRNAME: Final[str] = "inbox"

#: 落盘文件名前缀长度（uuid4 hex 前 8 位，防同名覆盖；⛔ 不做删除 / 替换）。
UUID_PREFIX_LENGTH: Final[int] = 8

#: 文件名里需要折叠的字符（与 config 层档案名规则 / ingest 目录名规则同源）。
_ILLEGAL_NAME_CHARS: Final[frozenset[str]] = frozenset('<>:"/\\|?*')


class _ModulesApiRoute(ContractApiRoute):
    """模组文件 422 默认 ``MODULE_UPLOAD_INVALID``；无激活档案 409 ``PROFILE_REQUIRED``。"""

    default_validation_error_code = ERROR_CODE_MODULE_UPLOAD_INVALID
    validation_error_codes = {
        "/api/modules/candidates/extract": ERROR_CODE_CANDIDATES_INVALID,
        "/api/modules/candidates": ERROR_CODE_CANDIDATES_INVALID,
        "/api/modules/memory-points/generate": ERROR_CODE_MEMORY_POINTS_INVALID,
        "/api/modules/memory-points": ERROR_CODE_MEMORY_POINTS_INVALID,
    }
    handle_profile_required = True
    profile_required_error_code = ERROR_CODE_PROFILE_REQUIRED


router = APIRouter(prefix=_API_PREFIX, tags=["modules"], route_class=_ModulesApiRoute)


# ---------------------------------------------------------------------------
# 契约模型（全 camelCase）
# ---------------------------------------------------------------------------


class ModuleUploadRequest(BaseModel):
    """``POST /api/modules/upload`` 请求体（内容式上传，⛔ 不走 multipart）。"""

    model_config = _CAMEL_CONFIG

    file_name: str = Field(
        min_length=1,
        description="原始文件名（含扩展名；只取最后一个路径分隔符之后的部分并安全化）",
    )
    content_base64: str = Field(
        min_length=1,
        description="文件内容 base64 文本（解码后须满足 1B ≤ size ≤ 50MB）",
    )
    module_name: str | None = Field(
        default=None,
        description="模组名（省略 / 空白 = 不传该字段，由投喂管线按主文件名默认）",
    )
    expected_profile: str | None = Field(
        default=None, description="上传界面所处的档案。切换档案后到达的旧请求会被拒绝。",
    )


class ModuleUploadResponse(BaseModel):
    """``POST /api/modules/upload`` 响应契约。"""

    model_config = _CAMEL_CONFIG

    task_id: str = Field(description="新建 module_ingest 任务 id（事件流走 /api/tasks/{id}/events）")
    file_name: str = Field(description="安全化后的文件名（不含 uuid8 前缀；落盘名见 filePaths）")
    size_bytes: int = Field(description="解码后的文件字节数")


class ModuleFilePayload(BaseModel):
    """单个模组文件（inbox 或归档区）。"""

    model_config = _CAMEL_CONFIG

    name: str = Field(description="inbox：文件名；archived：相对模组目录的 posix 相对路径")
    module_name: str | None = Field(
        default=None, description="所属模组目录名；inbox 文件为 null"
    )
    size_bytes: int
    stage: Literal["inbox", "archived"] = Field(description="inbox = 待归档；archived = 已归档")


class ModuleFilesResponse(BaseModel):
    """``GET /api/modules/files`` 响应契约。"""

    model_config = _CAMEL_CONFIG

    files: list[ModuleFilePayload]


# ---------------------------------------------------------------------------
# 内部工具（纯函数 / 线程池调用目标）
# ---------------------------------------------------------------------------


def _manager() -> TaskManager:
    """取进程内唯一任务管理器（**测试接缝**：monkeypatch 本函数注入独立实例）。"""
    return tasks_core.get_task_manager()


def sanitize_file_name(raw: str) -> str:
    """fileName → 可落盘的安全文件名（唯一安全化规则）。

    - 只保留**最后一个路径分隔符之后**的部分（``/`` 与 ``\\`` 都算分隔符）；
    - Windows 非法字符与控制字符折叠为 ``-``；
    - 去首尾空白、去尾部点号（Windows 会静默丢弃尾部点号）；结果为空 → 422。

    Raises:
        _ApiError: 安全化后为空（仅含分隔符 / 非法字符）。
    """
    leaf = re.split(r"[\\/]", raw.strip())[-1]
    cleaned = "".join(
        "-" if (char in _ILLEGAL_NAME_CHARS or ord(char) < 32) else char for char in leaf
    )
    cleaned = cleaned.strip().rstrip(".")
    if not cleaned:
        raise _ApiError(
            422, ERROR_CODE_MODULE_UPLOAD_INVALID, "fileName 为空或只含非法字符"
        )
    return cleaned


def _require_supported_extension(file_name: str) -> None:
    """扩展名白名单（大小写不敏感；白名单唯一出处 = core/ingest）。

    Raises:
        _ApiError: 无扩展名或不在 ``.txt / .docx / .pdf`` 内。
    """
    if Path(file_name).suffix.lower() not in ingest_core.SUPPORTED_EXTENSIONS:
        raise _ApiError(
            422,
            ERROR_CODE_MODULE_UPLOAD_INVALID,
            "fileName 必须是 .txt / .docx / .pdf（大小写不敏感）",
        )


def _decode_upload(content_base64: str) -> bytes:
    """base64 文本 → 字节（体积与合法性的唯一校验点）。

    Raises:
        _ApiError: base64 非法 / 解码后 0 字节 / 超过 50MB。
    """
    try:
        data = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise _ApiError(
            422, ERROR_CODE_MODULE_UPLOAD_INVALID, "contentBase64 不是合法的 base64 文本"
        ) from exc
    if not data:
        raise _ApiError(422, ERROR_CODE_MODULE_UPLOAD_INVALID, "文件内容为空（解码后 0 字节）")
    if len(data) > MAX_UPLOAD_BYTES:
        raise _ApiError(
            422,
            ERROR_CODE_MODULE_UPLOAD_INVALID,
            f"文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)} MB 上限",
        )
    return data


def _inbox_stored_name(file_name: str) -> str:
    """inbox 落盘名 = ``<uuid4 hex 前 8 位>-<安全化 fileName>``（同名上传不互相覆盖）。"""
    return f"{uuid4().hex[:UUID_PREFIX_LENGTH]}-{file_name}"


def _size_of(path: Path) -> int | None:
    """文件字节数；读取失败（并发删除 / 权限）返回 ``None``（调用方跳过该条）。"""
    try:
        return path.stat().st_size
    except OSError:
        return None


def _scan_module_files(profile: str) -> list[ModuleFilePayload]:
    """扫描 ``save/<档案>/inbox/``（扁平）与 ``save/<档案>/modules/<模组>/``（递归）。

    - 目录不存在 = 该处零条（⛔ 不报 404）；
    - ``archived`` 的 ``name`` = 相对所属模组目录的 posix 相对路径（保留嵌套层级）；
    - ``moduleName`` = 归档目录名（管线按 ``_sanitize_dir_part`` 落盘，与当前盘面一致）；
    - inbox 与任一 archived 条目的 basename 完全同名时，只隐藏 inbox 条目；
    - 排序键 = ``(name 不区分大小写, moduleName 不区分大小写, stage)``。
    """
    entries: list[ModuleFilePayload] = []
    inbox_dir = config_core.resolve_profile_path(profile, INBOX_DIRNAME)
    if inbox_dir.is_dir():
        for child in inbox_dir.iterdir():
            if not child.is_file() or (child.name.startswith(".") and child.suffix == ".tmp"):
                continue
            size = _size_of(child)
            if size is not None:
                entries.append(
                    ModuleFilePayload(
                        name=child.name, module_name=None, size_bytes=size, stage="inbox"
                    )
                )

    modules_dir = config_core.resolve_profile_path(profile, ingest_core.MODULES_DIRNAME)
    if modules_dir.is_dir():
        for module_dir in modules_dir.iterdir():
            if not module_dir.is_dir():
                continue
            for file_path in module_dir.rglob("*"):
                if not file_path.is_file() or (file_path.name.startswith(".") and file_path.suffix == ".tmp"):
                    continue
                size = _size_of(file_path)
                if size is None:
                    continue
                entries.append(
                    ModuleFilePayload(
                        name=file_path.relative_to(module_dir).as_posix(),
                        module_name=module_dir.name,
                        size_bytes=size,
                        stage="archived",
                    )
                )

    archived_basenames = {
        PurePosixPath(item.name).name for item in entries if item.stage == "archived"
    }
    entries = [
        item
        for item in entries
        if item.stage == "archived" or item.name not in archived_basenames
    ]
    entries.sort(
        key=lambda item: (
            item.name.casefold(),
            (item.module_name or "").casefold(),
            item.stage,
        )
    )
    return entries


# ---------------------------------------------------------------------------
# 端点
# ---------------------------------------------------------------------------


@router.post(
    "/upload",
    response_model=ModuleUploadResponse,
    summary="上传模组文件（F-02-4 模组投喂唯一入口）",
    description=(
        "内容式上传单个模组文件：入参 `{fileName, contentBase64, moduleName?, expectedProfile?}`。"
        "扩展名白名单 `.txt / .docx / .pdf`（大小写不敏感），解码后须满足 1B ≤ size ≤ 50MB。"
        "服务端落 `save/<档案>/inbox/<uuid8>-<安全化文件名>`（原子写）后创建 `module_ingest` 任务，"
        "返回 `{taskId, fileName, sizeBytes}`；进度与终局走 `GET /api/tasks/{taskId}/events`。"
        "base64 非法 / 文件名为空或无扩展名 / 白名单外 / 空文件 / 超限 → 422 `MODULE_UPLOAD_INVALID`；"
        "无激活档案 → 409 `PROFILE_REQUIRED`（创建任务时锁定档案）。"
        "一次上传一个文件建一个任务，⛔ 不做多文件合并、⛔ 不提供删除 / 替换端点。"
    ),
    responses={
        409: {
            "model": ApiErrorResponse,
            "description": "无激活档案（PROFILE_REQUIRED）、档案已切换（PROFILE_CHANGED）或档案忙（PROFILE_BUSY）",
        },
        404: {"model": ApiErrorResponse, "description": "档案不存在（PROFILE_NOT_FOUND）"},
        422: {
            "model": ApiErrorResponse,
            "description": "上传体非法（errorCode=MODULE_UPLOAD_INVALID）",
        },
    },
)
async def upload_module_file(payload: ModuleUploadRequest) -> ModuleUploadResponse:
    """``POST /api/modules/upload``：落 inbox → 建 module_ingest 任务。"""
    file_name = sanitize_file_name(payload.file_name)
    _require_supported_extension(file_name)
    # 档案解析在落盘之前：无激活档案 → ProfileRequiredError（路由类映射 409），
    # ⛔ 不在磁盘上留下无主文件。
    profile = config_core.require_active_profile()
    if payload.expected_profile is not None and payload.expected_profile != profile:
        raise _ApiError(409, "PROFILE_CHANGED", "当前档案已切换，请在目标档案中重新上传。")
    data = await asyncio.to_thread(_decode_upload, payload.content_base64)
    stored_name = _inbox_stored_name(file_name)
    inbox_path = config_core.resolve_profile_path(profile, INBOX_DIRNAME, stored_name)
    module_name = (payload.module_name or "").strip() or None
    params: dict[str, object] = {"filePaths": [str(inbox_path)]}
    if module_name is not None:
        params["moduleName"] = module_name
    try:
        manager = _manager()
        with manager.profile_operation(profile, "upload"):
            checkpoint_id = uuid4().hex
            checkpoint = task_recovery.TaskCheckpoint(
                id=checkpoint_id, task_id=checkpoint_id, kind="module_ingest",
                label=file_name, file_paths=[str(inbox_path)], module_name=module_name,
            )
            task_recovery.save(profile, checkpoint)
            await tasks_core.wait_for_profile_io(atomic_write_bytes, inbox_path, data)
            snapshot = manager.create("module_ingest", params, profile=profile, checkpoint=checkpoint)
    except tasks_core.TaskInvalidError as exc:
        # 防御分支：filePaths 由本端点自造（绝对路径 + 白名单扩展名），正常不可达；
        # 真出现说明上传侧构造有误，按上传体非法报出，⛔ 不漏框架裸 500。
        raise _ApiError(422, ERROR_CODE_MODULE_UPLOAD_INVALID, str(exc)) from exc
    except config_core.ProfileNotFoundError as exc:
        raise _ApiError(404, "PROFILE_NOT_FOUND", str(exc)) from exc
    return ModuleUploadResponse(
        task_id=snapshot.task_id, file_name=file_name, size_bytes=len(data)
    )


@router.get(
    "/files",
    response_model=ModuleFilesResponse,
    summary="当前档案模组文件清单",
    description=(
        "扫描当前激活档案的 `save/<档案>/inbox/`（`stage=inbox`）与 "
        "`save/<档案>/modules/<模组名>/`（`stage=archived`，递归）两处，按 `name` 排序返回。"
        "inbox 文件 `moduleName` 为 null；archived 文件 `name` 为相对模组目录的 posix 相对路径。"
        "目录不存在 = 空列表（⛔ 不返回 404）；无激活档案 → 409 `PROFILE_REQUIRED`。"
    ),
    responses={
        409: {
            "model": ApiErrorResponse,
            "description": "无激活模组档案（errorCode=PROFILE_REQUIRED）",
        }
    },
)
async def list_module_files() -> ModuleFilesResponse:
    """``GET /api/modules/files``：inbox + 归档区两处清单（档案级）。"""
    profile = await asyncio.to_thread(config_core.require_active_profile)
    files = await asyncio.to_thread(_scan_module_files, profile)
    return ModuleFilesResponse(files=files)


class RecoveryItem(BaseModel):
    model_config = _CAMEL_CONFIG
    id: str
    task_id: str
    kind: Literal["module_ingest", "npc_candidates", "npc_memory_points", "npc_assembly"]
    status: Literal["running", "resumable", "retry"]
    label: str | None
    completed_files: int
    total_files: int


@router.get("/recovery", response_model=list[RecoveryItem], summary="查看当前档案的备团任务检查点")
async def list_recovery() -> list[RecoveryItem]:
    profile = config_core.require_active_profile()
    manager = _manager()
    checkpoints = await asyncio.to_thread(task_recovery.list_for_profile, profile)
    return [RecoveryItem(
        id=checkpoint.id, task_id=checkpoint.task_id, kind=checkpoint.kind, label=checkpoint.label,
        status="running" if manager.checkpoint_running(checkpoint) else
        "resumable" if checkpoint.kind == "module_ingest" else "retry",
        completed_files=len(checkpoint.outcomes),
        total_files=len(checkpoint.plan.candidates) if checkpoint.plan else len(checkpoint.file_paths),
    ) for checkpoint in checkpoints]


def _require_checkpoint(profile: str, checkpoint_id: str) -> task_recovery.TaskCheckpoint:
    checkpoint = task_recovery.read(profile, checkpoint_id)
    if checkpoint is None:
        raise _ApiError(404, "TASK_NOT_FOUND", "此档案下的任务检查点已不存在")
    return checkpoint


@router.post("/recovery/{checkpoint_id}/resume", response_model=CreateTaskResponse,
             summary="从检查点继续投喂", responses={
                 404: {"model": ApiErrorResponse, "description": "检查点不存在"},
                 409: {"model": ApiErrorResponse, "description": "档案或投喂仍在使用中"},
                 422: {"model": ApiErrorResponse, "description": "该任务无法继续投喂"},
             })
async def resume_recovery(checkpoint_id: str) -> CreateTaskResponse:
    profile = config_core.require_active_profile()
    checkpoint = _require_checkpoint(profile, checkpoint_id)
    try:
        snapshot = _manager().resume_ingest(profile, checkpoint)
    except tasks_core.TaskInvalidError as exc:
        raise _ApiError(422, "TASK_INVALID", str(exc)) from exc
    return CreateTaskResponse(task_id=snapshot.task_id, kind=snapshot.kind, status=snapshot.status)


@router.delete("/recovery/{checkpoint_id}", status_code=204, summary="关闭恢复提示")
async def dismiss_recovery(checkpoint_id: str) -> None:
    profile = config_core.require_active_profile()
    checkpoint = _require_checkpoint(profile, checkpoint_id)
    _manager().dismiss_checkpoint(profile, checkpoint)


class CandidateExtractRequest(BaseModel):
    model_config = _CAMEL_CONFIG
    module_name: str = Field(min_length=1)


class SourceLocation(BaseModel):
    model_config = _CAMEL_CONFIG
    file: str
    paragraph: int = Field(ge=1)
    page: int | None = Field(default=None, ge=1, exclude_if=lambda value: value is None)
    section: str | None = Field(default=None, exclude_if=lambda value: value is None)


class CandidateItem(BaseModel):
    model_config = _CAMEL_CONFIG
    id: str
    name: str
    summary: str
    pinned: bool
    aliases: list[str] | None = Field(default=None, exclude_if=lambda value: value is None)
    identity: str | None = Field(default=None, exclude_if=lambda value: value is None)
    source: SourceLocation | None = Field(default=None, exclude_if=lambda value: value is None)
    source_quote: str | None = Field(default=None, exclude_if=lambda value: value is None)


class CandidatesState(BaseModel):
    model_config = _CAMEL_CONFIG
    memory_points_enabled: bool = Field(default=True, description="此批候选解析时锁定的记忆点手动确认开关；旧批次保持原流程")
    version: int
    module_name: str
    module_id: str
    module_revision: str | None = Field(default=None, exclude=True)
    generated_at: str
    model: str
    truncated: bool
    items: list[CandidateItem]
    selected_ids: list[str]
    confirmed: bool
    confirmed_at: str | None


class CandidatesGetResponse(BaseModel):
    model_config = _CAMEL_CONFIG
    exists: bool
    state: CandidatesState | None = None


class CandidatesUpdateRequest(BaseModel):
    model_config = _CAMEL_CONFIG
    removed_ids: list[str]
    selected_ids: list[str]
    confirmed: bool
    clear_unassembled: bool = Field(default=False, strict=True)


@router.post(
    "/candidates/extract",
    response_model=CreateTaskResponse,
    summary="创建 NPC 候选提取任务",
    responses={
        404: {"model": ApiErrorResponse, "description": "归档区没有此模组（MODULE_NOT_FOUND）"},
        409: {"model": ApiErrorResponse, "description": "无激活档案（PROFILE_REQUIRED）"},
        422: {"model": ApiErrorResponse, "description": "请求形状非法（CANDIDATES_INVALID）"},
    },
)
async def extract_candidates(payload: CandidateExtractRequest) -> CreateTaskResponse:
    profile = config_core.require_active_profile()
    module_name = payload.module_name.strip()
    if not module_name:
        raise _ApiError(422, ERROR_CODE_CANDIDATES_INVALID, "moduleName 不能为空")
    try:
        candidates_core.validate_module(profile, module_name)
    except candidates_core.ModuleNotFoundError as exc:
        raise _ApiError(404, ERROR_CODE_MODULE_NOT_FOUND, str(exc)) from exc
    try:
        snapshot = _manager().create("npc_candidates", {"moduleName": module_name}, profile=profile)
    except tasks_core.TaskInvalidError as exc:
        raise _ApiError(422, ERROR_CODE_CANDIDATES_INVALID, str(exc)) from exc
    except candidates_core.ModuleNotFoundError as exc:
        raise _ApiError(404, ERROR_CODE_MODULE_NOT_FOUND, str(exc)) from exc
    return CreateTaskResponse(task_id=snapshot.task_id, kind=snapshot.kind, status=snapshot.status)


@router.get(
    "/candidates",
    response_model=CandidatesGetResponse,
    summary="读取当前档案候选状态",
    responses={409: {"model": ApiErrorResponse, "description": "无激活档案（PROFILE_REQUIRED）"}},
)
async def get_candidates() -> CandidatesGetResponse:
    profile = config_core.require_active_profile()
    state = await asyncio.to_thread(candidates_core.read_state, profile)
    return CandidatesGetResponse(exists=state is not None, state=state)


@router.put(
    "/candidates",
    response_model=CandidatesState,
    summary="删除、勾选并确认出场人格",
    responses={
        409: {"model": ApiErrorResponse, "description": "无激活档案（PROFILE_REQUIRED）"},
        422: {"model": ApiErrorResponse, "description": "候选状态更新非法（CANDIDATES_INVALID）"},
    },
)
async def put_candidates(payload: CandidatesUpdateRequest) -> CandidatesState:
    profile = config_core.require_active_profile()
    try:
        if payload.clear_unassembled:
            state = await asyncio.to_thread(candidates_core.clear_unassembled, profile)
        else:
            state = await asyncio.to_thread(
                candidates_core.update_state,
                profile, payload.removed_ids, payload.selected_ids, payload.confirmed,
            )
    except candidates_core.CandidatesInvalidError as exc:
        raise _ApiError(422, ERROR_CODE_CANDIDATES_INVALID, str(exc)) from exc
    return CandidatesState.model_validate(state)

class MemoryPointsGenerateRequest(BaseModel):
    model_config = _CAMEL_CONFIG
    module_name: str = Field(min_length=1)
    character_id: str | None = Field(default=None, min_length=1)


class MemoryPointItem(BaseModel):
    model_config = _CAMEL_CONFIG
    id: str
    text: str = Field(min_length=1)
    source_quote: str = Field(min_length=1)
    source: SourceLocation | None = Field(default=None, exclude_if=lambda value: value is None)


class CharacterMemoryPoints(BaseModel):
    model_config = _CAMEL_CONFIG
    character_id: str
    character_name: str
    points: list[MemoryPointItem]


class FailedMemoryCharacter(BaseModel):
    model_config = _CAMEL_CONFIG
    character_id: str
    character_name: str
    reason: str


class MemoryPointsState(BaseModel):
    model_config = _CAMEL_CONFIG
    version: int
    module_name: str
    module_id: str
    module_revision: str | None = Field(default=None, exclude=True)
    candidate_generation: str | None = Field(default=None, exclude=True)
    model: str
    truncated: bool
    generated_at: str
    confirmed: bool
    confirmed_at: str | None
    items: list[CharacterMemoryPoints]
    failed_characters: list[FailedMemoryCharacter]


class MemoryPointsGetResponse(BaseModel):
    model_config = _CAMEL_CONFIG
    exists: bool
    state: MemoryPointsState | None = None


class MemoryPointsUpdateRequest(BaseModel):
    model_config = _CAMEL_CONFIG
    removed_point_ids: list[str] = Field(default_factory=list)
    confirmed: bool = Field(strict=True)


@router.post(
    "/memory-points/generate", response_model=CreateTaskResponse,
    summary="创建逐角色记忆点生成任务",
    description="可选 characterId 只重新生成已确认目标角色，merge 替换该条目并重置文件级 confirmed；省略保持整体覆盖。",
    responses={
        404: {"model": ApiErrorResponse, "description": "归档区没有此模组或角色不在目标列表（MODULE_NOT_FOUND / CHARACTER_NOT_FOUND）"},
        409: {"model": ApiErrorResponse, "description": "PROFILE_REQUIRED / CANDIDATES_NOT_CONFIRMED / MODULE_REVISION_CHANGED"},
        422: {"model": ApiErrorResponse, "description": "请求非法（MEMORY_POINTS_INVALID）"},
    },
)
async def generate_memory_points(payload: MemoryPointsGenerateRequest) -> CreateTaskResponse:
    profile = config_core.require_active_profile()
    module_name = payload.module_name.strip()
    if not module_name:
        raise _ApiError(422, ERROR_CODE_MEMORY_POINTS_INVALID, "moduleName 不能为空")
    try:
        await asyncio.to_thread(candidates_core.validate_module, profile, module_name)
        await asyncio.to_thread(memory_points_core.selected_characters, profile, module_name)
        params: dict[str, object] = {"moduleName": module_name}
        if payload.character_id is not None:
            params["characterId"] = payload.character_id
        snapshot = _manager().create("npc_memory_points", params, profile=profile)
    except candidates_core.ModuleNotFoundError as exc:
        raise _ApiError(404, ERROR_CODE_MODULE_NOT_FOUND, str(exc)) from exc
    except memory_points_core.CandidatesNotConfirmedError as exc:
        raise _ApiError(409, ERROR_CODE_CANDIDATES_NOT_CONFIRMED, str(exc)) from exc
    except npc_roster_core.CharacterNotFoundError as exc:
        from app.api.modules.npc import ERROR_CODE_CHARACTER_NOT_FOUND
        raise _ApiError(404, ERROR_CODE_CHARACTER_NOT_FOUND, str(exc)) from exc
    except tasks_core.TaskInvalidError as exc:
        raise _ApiError(422, ERROR_CODE_MEMORY_POINTS_INVALID, str(exc)) from exc
    return CreateTaskResponse(task_id=snapshot.task_id, kind=snapshot.kind, status=snapshot.status)


@router.get(
    "/memory-points", response_model=MemoryPointsGetResponse,
    summary="读取当前档案记忆点状态",
    responses={409: {"model": ApiErrorResponse, "description": "无激活档案（PROFILE_REQUIRED）"}},
)
async def get_memory_points() -> MemoryPointsGetResponse:
    profile = config_core.require_active_profile()
    state = await asyncio.to_thread(memory_points_core.read_state, profile)
    return MemoryPointsGetResponse(exists=state is not None, state=state)


@router.put(
    "/memory-points", response_model=MemoryPointsState,
    summary="删除记忆点并确认定稿",
    responses={
        409: {"model": ApiErrorResponse, "description": "无激活档案（PROFILE_REQUIRED）"},
        422: {"model": ApiErrorResponse, "description": "更新非法（MEMORY_POINTS_INVALID）"},
    },
)
async def put_memory_points(payload: MemoryPointsUpdateRequest) -> MemoryPointsState:
    profile = config_core.require_active_profile()
    try:
        state = await asyncio.to_thread(memory_points_core.update_state,
            profile, payload.removed_point_ids, payload.confirmed)
    except memory_points_core.MemoryPointsInvalidError as exc:
        raise _ApiError(422, ERROR_CODE_MEMORY_POINTS_INVALID, str(exc)) from exc
    return MemoryPointsState.model_validate(state)


__all__ = [
    "ERROR_CODE_MODULE_UPLOAD_INVALID",
    "INBOX_DIRNAME",
    "MAX_UPLOAD_BYTES",
    "ModuleFilePayload",
    "ModuleFilesResponse",
    "ModuleUploadRequest",
    "ModuleUploadResponse",
    "list_module_files",
    "router",
    "sanitize_file_name",
    "upload_module_file",
]
