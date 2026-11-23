"""档案级模组 NPC 装配 HTTP 门面。"""
from __future__ import annotations

import asyncio
from typing import Any, Final, Literal

from fastapi import APIRouter, Path, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.api.contracts import (
    ApiError, ApiErrorResponse, ContractApiRoute, ERROR_CODE_CONFIG_INVALID, ERROR_CODE_SESSION_CONFLICT,
)
from app.api.modules.prepare import ERROR_CODE_CANDIDATES_NOT_CONFIRMED, MemoryPointItem
from app.api.modules.presets import ERROR_CODE_PRESET_NOT_FOUND, PresetPortraitUploadRequest
from app.api.modules.tasks import CreateTaskResponse, ERROR_CODE_MODULE_NOT_FOUND, ERROR_CODE_PROFILE_REQUIRED
from app.core import candidates, memory_points, npc_roster, npc_chat, npc_archive
from app.core.npc_scope import DEFAULT_NPC_SCOPE, NpcSessionScope
from app.core import config as config_core, tasks as tasks_core
from app.core.presets import library as preset_library
from app.db import npc_sessions

ERROR_CODE_CHARACTER_NOT_FOUND: Final[str] = "CHARACTER_NOT_FOUND"

ERROR_CODE_NPC_ALREADY_ASSEMBLED: Final[str] = "NPC_ALREADY_ASSEMBLED"
ERROR_CODE_NPC_NOT_FOUND: Final[str] = "NPC_NOT_FOUND"
ERROR_CODE_POINT_NOT_FOUND: Final[str] = "POINT_NOT_FOUND"
ERROR_CODE_NPC_POINTS_READ_ONLY: Final[str] = "NPC_POINTS_READ_ONLY"
ERROR_CODE_PORTRAIT_INVALID_FORMAT: Final[str] = "PORTRAIT_INVALID_FORMAT"
_CAMEL_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class _NpcApiRoute(ContractApiRoute):
    handle_profile_required = True
    profile_required_error_code = ERROR_CODE_PROFILE_REQUIRED
    validation_error_codes = {"/api/npc/chat": "TASK_INVALID"}


router = APIRouter(prefix="/api/npc", tags=["npc"], route_class=_NpcApiRoute)


class AssemblyGenerateRequest(BaseModel):
    model_config = _CAMEL_CONFIG
    character_id: str = Field(min_length=1)


class AssemblyPresetRequest(AssemblyGenerateRequest):
    preset_character_id: str = Field(min_length=1)


class NpcRosterItem(BaseModel):
    model_config = _CAMEL_CONFIG
    npc_id: str
    character_id: str
    name: str
    origin: Literal["generated", "preset"]
    preset_character_id: str | None
    card: dict[str, Any]
    points: list[MemoryPointItem]
    assembled_at: str
    has_portrait: bool
    module_revision: str | None = Field(default=None, exclude=True)


class NpcRosterState(BaseModel):
    model_config = _CAMEL_CONFIG
    version: Literal[1]
    module_name: str
    module_id: str
    items: list[NpcRosterItem]


class NpcRosterResponse(BaseModel):
    model_config = _CAMEL_CONFIG
    exists: bool
    state: NpcRosterState | None = None


class AssemblyPresetResponse(BaseModel):
    model_config = _CAMEL_CONFIG
    item: NpcRosterItem


ASSEMBLY_ERRORS = (
    candidates.ModuleNotFoundError, memory_points.CandidatesNotConfirmedError,
    npc_roster.CharacterNotFoundError, npc_roster.NpcAlreadyAssembledError,
)


def assembly_api_error(exc: Exception) -> ApiError:
    mapping = (
        (candidates.ModuleNotFoundError, 404, ERROR_CODE_MODULE_NOT_FOUND),
        (memory_points.CandidatesNotConfirmedError, 409, ERROR_CODE_CANDIDATES_NOT_CONFIRMED),
        (npc_roster.CharacterNotFoundError, 404, ERROR_CODE_CHARACTER_NOT_FOUND),

        (npc_roster.NpcAlreadyAssembledError, 409, ERROR_CODE_NPC_ALREADY_ASSEMBLED),
    )
    for error_type, status, code in mapping:
        if isinstance(exc, error_type):
            return ApiError(status, code, str(exc))
    raise TypeError("未注册的装配门控异常")


def _manager() -> tasks_core.TaskManager:
    return tasks_core.get_task_manager()


_ERRORS = {
    404: {"model": ApiErrorResponse, "description": "MODULE_NOT_FOUND / CHARACTER_NOT_FOUND / PRESET_NOT_FOUND"},
    409: {"model": ApiErrorResponse, "description": "PROFILE_REQUIRED / CANDIDATES_NOT_CONFIRMED / NPC_ALREADY_ASSEMBLED / MODULE_REVISION_CHANGED"},
    422: {"model": ApiErrorResponse, "description": "请求形状非法（CONFIG_INVALID）"},
}


@router.post("/chat", response_model=CreateTaskResponse, summary="NPC 三模式对话",
             description="创建即锁档案；按 scope 注入同一入口的归档卡及其后最近20轮对话，无卡时注入该入口最近20轮原文。",
             responses={
                 404: {"model": ApiErrorResponse, "description": "NPC_NOT_FOUND"},
                 409: {"model": ApiErrorResponse, "description": "PROFILE_REQUIRED"},
                 422: {"model": ApiErrorResponse, "description": "请求形状或边界非法（TASK_INVALID）"},
             })
async def chat(payload: npc_chat.NpcChatRequest) -> CreateTaskResponse:
    try:
        snapshot = _manager().create("npc_chat", payload.model_dump(by_alias=True))
    except tasks_core.TaskInvalidError as exc:
        raise ApiError(422, "TASK_INVALID", str(exc)) from exc
    except npc_roster.NpcNotFoundError as exc:
        raise ApiError(404, ERROR_CODE_NPC_NOT_FOUND, str(exc)) from exc
    return CreateTaskResponse(task_id=snapshot.task_id, kind=snapshot.kind, status=snapshot.status)


class NpcPointCreate(BaseModel):
    model_config = _CAMEL_CONFIG
    text: str = Field(min_length=1, max_length=400)

    @field_validator("text", mode="before")
    @classmethod
    def trimmed(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class NpcPointsResponse(BaseModel):
    model_config = _CAMEL_CONFIG
    points: list[MemoryPointItem]


_POINT_ERRORS = {
    404: {"model": ApiErrorResponse, "description": "NPC_NOT_FOUND / POINT_NOT_FOUND"},
    409: {"model": ApiErrorResponse, "description": "PROFILE_REQUIRED / NPC_POINTS_READ_ONLY"},
    422: {"model": ApiErrorResponse, "description": "text strip 后须为1..400字（CONFIG_INVALID）"},
}


def point_api_error(exc: Exception) -> ApiError:
    if isinstance(exc, npc_roster.NpcNotFoundError):
        return ApiError(404, ERROR_CODE_NPC_NOT_FOUND, str(exc))
    if isinstance(exc, npc_roster.PointNotFoundError):
        return ApiError(404, ERROR_CODE_POINT_NOT_FOUND, str(exc))
    if isinstance(exc, npc_roster.NpcPointsReadOnlyError):
        return ApiError(409, ERROR_CODE_NPC_POINTS_READ_ONLY, str(exc))
    raise TypeError("未注册的记忆点异常")


_POINT_EXCEPTIONS = (npc_roster.NpcNotFoundError, npc_roster.PointNotFoundError, npc_roster.NpcPointsReadOnlyError)


@router.post("/{npcId}/points", response_model=NpcPointsResponse, responses=_POINT_ERRORS,
             summary="现场添加 NPC 记忆点")
async def add_point(payload: NpcPointCreate, npc_id: str = Path(alias="npcId")) -> NpcPointsResponse:
    profile = config_core.require_active_profile()
    try:
        points = await asyncio.to_thread(npc_roster.add_point, profile, npc_id, payload.text)
    except _POINT_EXCEPTIONS as exc:
        raise point_api_error(exc) from exc
    return NpcPointsResponse(points=points)


@router.delete("/{npcId}/points/{pointId}", response_model=NpcPointsResponse, responses=_POINT_ERRORS,
               summary="现场删除 NPC 记忆点")
async def delete_point(npc_id: str = Path(alias="npcId"),
                       point_id: str = Path(alias="pointId")) -> NpcPointsResponse:
    profile = config_core.require_active_profile()
    try:
        points = await asyncio.to_thread(npc_roster.delete_point, profile, npc_id, point_id)
    except _POINT_EXCEPTIONS as exc:
        raise point_api_error(exc) from exc
    return NpcPointsResponse(points=points)


class NpcSessionMessage(BaseModel):
    model_config = _CAMEL_CONFIG
    role: Literal["user", "assistant"]
    content: str
    mode: npc_chat.ChatMode | None
    created_at: str
    task_id: str


class NpcSessionResponse(BaseModel):
    model_config = _CAMEL_CONFIG
    exists: bool
    items: list[NpcSessionMessage]


@router.get("/{npcId}/session", response_model=NpcSessionResponse, summary="读取 NPC 全量会话",
            responses={404: {"model": ApiErrorResponse, "description": "NPC_NOT_FOUND"},
                       409: {"model": ApiErrorResponse, "description": "PROFILE_REQUIRED"}})
async def get_session(npc_id: str = Path(alias="npcId"),
                      scope: NpcSessionScope = Query(default=DEFAULT_NPC_SCOPE)) -> NpcSessionResponse:
    profile = config_core.require_active_profile()
    try:
        result = await asyncio.to_thread(npc_roster.read_session, profile, npc_id, scope)
    except npc_roster.NpcNotFoundError as exc:
        raise ApiError(404, ERROR_CODE_NPC_NOT_FOUND, str(exc)) from exc
    return NpcSessionResponse(**result)


@router.delete(
    "/{npcId}/session/latest", status_code=204, summary="彻底删除 NPC 最新一轮问答",
    responses={
        404: {"model": ApiErrorResponse, "description": "NPC_NOT_FOUND"},
        409: {"model": ApiErrorResponse, "description": "PROFILE_REQUIRED / SESSION_CONFLICT"},
    },
)
async def delete_npc_turn(
    npc_id: str = Path(alias="npcId"),
    profile: str = Query(min_length=1),
    task_id: str = Query(alias="taskId", min_length=1, max_length=64),
    scope: NpcSessionScope = Query(default=DEFAULT_NPC_SCOPE),
) -> Response:
    try:
        with config_core.locked_active_profile() as active:
            if active != profile:
                raise ApiError(409, ERROR_CODE_SESSION_CONFLICT, "当前档案已切换，请重新打开 NPC 对话窗口。")
            if _manager().has_active_task_for_profile(active, kinds=("npc_chat", "npc_archive"), npc_id=npc_id, scope=scope):
                raise ApiError(409, ERROR_CODE_SESSION_CONFLICT, "该 NPC 正在回答或归档，请在任务结束后删除。")
            npc_archive.delete_latest_turn(active, npc_id, task_id, scope)
    except npc_roster.NpcNotFoundError as exc:
        raise ApiError(404, ERROR_CODE_NPC_NOT_FOUND, str(exc)) from exc
    except npc_sessions.SessionConflictError as exc:
        raise ApiError(409, ERROR_CODE_SESSION_CONFLICT, str(exc)) from exc
    return Response(status_code=204)


@router.get("/roster", response_model=NpcRosterResponse, summary="读取当前档案模组 NPC 库",
            responses={409: _ERRORS[409]})
async def get_roster() -> NpcRosterResponse:
    profile = config_core.require_active_profile()
    state = await asyncio.to_thread(npc_roster.read_display_state, profile)
    return NpcRosterResponse(exists=state is not None, state=state)


@router.post("/assemble-generate", response_model=CreateTaskResponse, summary="生成并装配 NPC 人物卡",
             responses=_ERRORS)
async def assemble_generate(payload: AssemblyGenerateRequest) -> CreateTaskResponse:
    try:
        snapshot = _manager().create("npc_assembly", {"characterId": payload.character_id})
    except ASSEMBLY_ERRORS as exc:
        raise assembly_api_error(exc) from exc
    except tasks_core.TaskInvalidError as exc:
        raise ApiError(422, ERROR_CODE_CONFIG_INVALID, str(exc)) from exc
    return CreateTaskResponse(task_id=snapshot.task_id, kind=snapshot.kind, status=snapshot.status)


@router.post("/assemble-preset", response_model=AssemblyPresetResponse, summary="代入预设并装配 NPC",
             responses=_ERRORS)
async def assemble_preset(payload: AssemblyPresetRequest) -> AssemblyPresetResponse:
    profile = config_core.require_active_profile()
    try:
        item = await asyncio.to_thread(npc_roster.assemble_preset, profile, payload.character_id, payload.preset_character_id)
    except ASSEMBLY_ERRORS as exc:
        raise assembly_api_error(exc) from exc
    except preset_library.PresetNotFoundError as exc:
        raise ApiError(404, ERROR_CODE_PRESET_NOT_FOUND, str(exc)) from exc
    projected = await asyncio.to_thread(npc_roster.project_portraits, [item])
    return AssemblyPresetResponse(item=projected[0])

class NpcDeleteResponse(BaseModel):
    model_config = _CAMEL_CONFIG
    deleted_npc_id: str


class _PortraitApiRoute(_NpcApiRoute):
    default_validation_error_code = ERROR_CODE_PORTRAIT_INVALID_FORMAT


_portraits = APIRouter(route_class=_PortraitApiRoute)
_PORTRAIT_ERRORS = {
    404: {"model": ApiErrorResponse, "description": "NPC_NOT_FOUND"},
    409: {"model": ApiErrorResponse, "description": "PROFILE_REQUIRED"},
    422: {"model": ApiErrorResponse, "description": "格式、base64、文件头或超过 5MB（PORTRAIT_INVALID_FORMAT）"},
}


@_portraits.post("/{npcId}/portrait", response_model=AssemblyPresetResponse,
                 summary="上传或替换模组 NPC 立绘", responses=_PORTRAIT_ERRORS,
                 description="内容式 {imageBase64,mimeType}；解码后最多 5MB，mime 与文件头双检。")
async def upload_portrait(payload: PresetPortraitUploadRequest,
                          npc_id: str = Path(alias="npcId")) -> AssemblyPresetResponse:
    profile = config_core.require_active_profile()
    try:
        item = await asyncio.to_thread(npc_roster.set_portrait, profile, npc_id,
                                       payload.image_base64, payload.mime_type)
    except npc_roster.NpcNotFoundError as exc:
        raise ApiError(404, ERROR_CODE_NPC_NOT_FOUND, str(exc)) from exc
    except preset_library.PresetInvalidError as exc:
        raise ApiError(422, ERROR_CODE_PORTRAIT_INVALID_FORMAT, str(exc)) from exc
    return AssemblyPresetResponse(item=item)


@_portraits.get("/{npcId}/portrait", response_class=FileResponse, summary="读取模组 NPC 立绘",
                responses={200: {"description": "立绘字节", "content": {
                    "image/png": {}, "image/jpeg": {}, "image/webp": {},
                }}, 404: _PORTRAIT_ERRORS[404], 409: _PORTRAIT_ERRORS[409]})
async def get_portrait(npc_id: str = Path(alias="npcId"),
                       bust: str | None = Query(default=None),
                       style: config_core.NpcPortraitStyle | None = Query(
                           default=None, description="NPC 会话窗口打开时选定的肖像风格。",
                       )) -> FileResponse:
    profile = config_core.require_active_profile()
    try:
        path, mime_type = await asyncio.to_thread(npc_roster.read_portrait_path, profile, npc_id, style)
    except npc_roster.NpcNotFoundError as exc:
        raise ApiError(404, ERROR_CODE_NPC_NOT_FOUND, str(exc)) from exc
    return FileResponse(path, media_type=mime_type)


@router.delete("/{npcId}", response_model=NpcDeleteResponse, summary="删除 NPC 并连带删除立绘",
               responses={404: _PORTRAIT_ERRORS[404], 409: _PORTRAIT_ERRORS[409]})
async def delete_npc(npc_id: str = Path(alias="npcId")) -> NpcDeleteResponse:
    profile = config_core.require_active_profile()
    try:
        await asyncio.to_thread(npc_roster.delete_item, profile, npc_id)
    except npc_roster.NpcNotFoundError as exc:
        raise ApiError(404, ERROR_CODE_NPC_NOT_FOUND, str(exc)) from exc
    return NpcDeleteResponse(deleted_npc_id=npc_id)


class NpcArchiveCard(BaseModel):
    model_config = _CAMEL_CONFIG
    version: Literal[1]
    npc_id: str
    content: str
    model: str | None
    created_at: str
    updated_at: str
    edited_at: str | None
    watermark: int


class NpcArchiveResponse(BaseModel):
    model_config = _CAMEL_CONFIG
    exists: bool
    card: NpcArchiveCard | None = None


class NpcArchiveUpdate(BaseModel):
    model_config = _CAMEL_CONFIG
    content: str = Field(min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def trimmed(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("归档内容不能为空")
        return value.strip()


class NpcArchivePendingItem(BaseModel):
    model_config = _CAMEL_CONFIG
    npc_id: str
    pending_count: int


class NpcArchivePendingResponse(BaseModel):
    model_config = _CAMEL_CONFIG
    items: list[NpcArchivePendingItem]


class _ArchiveApiRoute(_NpcApiRoute):
    default_validation_error_code = "TASK_INVALID"


_archives = APIRouter(route_class=_ArchiveApiRoute)
_ARCHIVE_ERRORS = {404: {"model": ApiErrorResponse, "description": "NPC_NOT_FOUND"},
                   409: {"model": ApiErrorResponse, "description": "PROFILE_REQUIRED"},
                   422: {"model": ApiErrorResponse, "description": "TASK_INVALID"}}


@_archives.get("/archive-pending", response_model=NpcArchivePendingResponse,
               responses={409: _ARCHIVE_ERRORS[409]}, summary="读取有新增会话的 NPC")
async def archive_pending(scope: NpcSessionScope = Query(default=DEFAULT_NPC_SCOPE)) -> NpcArchivePendingResponse:
    profile = config_core.require_active_profile()
    return NpcArchivePendingResponse(**await asyncio.to_thread(npc_archive.pending_archives, profile, scope))


@_archives.get("/{npcId}/archive", response_model=NpcArchiveResponse, responses=_ARCHIVE_ERRORS,
               response_model_exclude_unset=True, summary="读取 NPC 归档卡")
async def get_archive(npc_id: str = Path(alias="npcId"),
                      scope: NpcSessionScope = Query(default=DEFAULT_NPC_SCOPE)) -> dict:
    profile = config_core.require_active_profile()
    try:
        card = await asyncio.to_thread(npc_archive.read_card, profile, npc_id, scope)
    except npc_roster.NpcNotFoundError as exc:
        raise ApiError(404, ERROR_CODE_NPC_NOT_FOUND, str(exc)) from exc
    return {"exists": False} if card is None else {"exists": True, "card": card}


@_archives.put("/{npcId}/archive", response_model=NpcArchiveCard, responses=_ARCHIVE_ERRORS,
               summary="手改归档卡或创建手工首卡")
async def put_archive(payload: NpcArchiveUpdate, npc_id: str = Path(alias="npcId"),
                      scope: NpcSessionScope = Query(default=DEFAULT_NPC_SCOPE)) -> dict:
    profile = config_core.require_active_profile()
    try:
        return await asyncio.to_thread(npc_archive.edit_card, profile, npc_id, payload.content, scope)
    except npc_roster.NpcNotFoundError as exc:
        raise ApiError(404, ERROR_CODE_NPC_NOT_FOUND, str(exc)) from exc


@_archives.post("/{npcId}/archive", response_model=CreateTaskResponse, responses=_ARCHIVE_ERRORS,
                summary="生成 NPC 会话归档卡",
                description="kind=npc_archive；创建即锁档案。SSE progress 后 done.result 恰 {archived:bool,messageCount:int,contentLength:int,reason?:no_new_messages}。无新消息不调用 LLM。")
async def create_archive(npc_id: str = Path(alias="npcId"),
                         scope: NpcSessionScope = Query(default=DEFAULT_NPC_SCOPE)) -> CreateTaskResponse:
    try:
        snapshot = _manager().create("npc_archive", {"npcId": npc_id, "scope": scope})
    except npc_roster.NpcNotFoundError as exc:
        raise ApiError(404, ERROR_CODE_NPC_NOT_FOUND, str(exc)) from exc
    except tasks_core.TaskInvalidError as exc:
        raise ApiError(422, "TASK_INVALID", str(exc)) from exc
    return CreateTaskResponse(task_id=snapshot.task_id, kind=snapshot.kind, status=snapshot.status)


router.include_router(_portraits)
router.include_router(_archives)
