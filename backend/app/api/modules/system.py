"""系统模块 router（``/api/system``）：全局配置 + 模组档案（PRD F-01-4 / §1.6）。

职责边界：

- 本文件是 **HTTP 门面**：请求/响应契约、错误码映射、脱敏投影；
  持久化与路径解析一律走 ``app.core.config``（core 层 ⛔ 不含 HTTP 概念）。
- ``main.py`` 只做一行聚合注册（架构文档 §4.1）。
- 并发口径（复盘 S4）：``app.core.config`` 的读写是同步磁盘 I/O（含线程锁），
  一律经 ``asyncio.to_thread`` 在工作线程执行，⛔ 不在事件循环里直接调用。
- **API Key 红线**（架构文档 §一 红线 #4）：本模块只出不进——请求体里可以写入
  Key（落盘由 core 负责），任何响应体 / 错误消息都只回 ``hasApiKey`` 布尔值，
  ⛔ 绝不回显 Key 明文（含 422 校验详情：只给字段路径与错误类型，不给输入值）。

错误响应体形状：**顶层** ``{"errorCode": "...", "message": "..."}``，与 OpenAPI 里
声明的 :class:`ApiErrorResponse` 完全一致（不套 ``detail`` 外壳）。前端 R2 按
``frontend/src/api/client/errors.ts`` 的「Day 2 扩展位」三步接：① 错误码表补
``LLM_*``；② ``errorCode → ApiErrorCode`` 映射表（未命中回落 ``HTTP_ERROR``）；
③ 三者不进 ``RETRYABLE_CODES``。
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from app.api.contracts import (
    ApiError as _ApiError,
    ApiErrorResponse as _ApiErrorResponse,
    ContractApiRoute,
    ERROR_CODE_CONFIG_INVALID,
)
from app.core import config as config_core
from app.core import tasks as tasks_core

# ---------------------------------------------------------------------------
# 错误码清单
# ---------------------------------------------------------------------------
# R1 错误码沿用原定义；CONFIG_INVALID 的定义已迁入 contracts.py，
# PROFILE_NAME_INVALID / PROFILE_EXISTS / PROFILE_NOT_FOUND 留在系统模块。
# R2 预留位（架构文档 §4.2 + PRD 待确认 #30，前端 errors.ts 已留扩展位）：
#   LLM_NOT_CONFIGURED     —— 双模式配置里该页面没有端点配置（probe 前即拦截）
#   LLM_INVALID_KEY        —— 探活 / 调用返回鉴权失败
#   LLM_INSUFFICIENT_BALANCE —— 探活 / 调用返回额度不足
ERROR_CODE_PROFILE_NAME_INVALID = "PROFILE_NAME_INVALID"
ERROR_CODE_PROFILE_EXISTS = "PROFILE_EXISTS"
ERROR_CODE_PROFILE_NOT_FOUND = "PROFILE_NOT_FOUND"
ERROR_CODE_PROFILE_BUSY = "PROFILE_BUSY"

_CAMEL_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

_API_PREFIX = "/api/system"

#: 请求体结构非法（字段缺失 / 类型错误）时按路由给出语义化错误码；
#: 未列出的路由统一 CONFIG_INVALID（当前只有配置类请求体）。
_VALIDATION_ERROR_CODES: dict[str, str] = {
    f"{_API_PREFIX}/profiles": ERROR_CODE_PROFILE_NAME_INVALID,
}


class CreateProfileRequest(BaseModel):
    """``POST /api/system/profiles`` 请求体。"""

    model_config = _CAMEL_CONFIG

    name: str = Field(description="档案名：1~50 字符，去首尾空格，不含 < > : \" / \\ | ? *")


class SwitchProfileRequest(BaseModel):
    """``POST /api/system/profiles/active`` 请求体。"""

    model_config = _CAMEL_CONFIG

    name: str = Field(description="要切换到的档案名（大小写不敏感匹配）")


class _SystemApiRoute(ContractApiRoute):
    """系统路由：profiles 创建用 PROFILE_NAME_INVALID，其余默认 CONFIG_INVALID。"""

    validation_error_codes = _VALIDATION_ERROR_CODES
    default_validation_error_code = ERROR_CODE_CONFIG_INVALID


router = APIRouter(prefix=_API_PREFIX, tags=["system"], route_class=_SystemApiRoute)


@router.get(
    "/config",
    response_model=config_core.PublicAppConfig,
    summary="读取脱敏全局配置",
    description="返回 LLM 双模式配置（只有 hasApiKey 布尔值）+ 归档策略 + 当前档案名。",
)
async def get_config() -> config_core.PublicAppConfig:
    """``GET /api/system/config``：脱敏公开配置（明文 Key 永不出后端）。"""
    return await asyncio.to_thread(config_core.get_public_config)


@router.put(
    "/config",
    response_model=config_core.PublicAppConfig,
    summary="部分更新全局配置",
    description=(
        "字段省略 = 不变；`llm.global.apiKey` / `llm.pages.<页>.apiKey` 传 null（或空串）"
        " = 清除，传非空字符串 = 写入。每次变更立即原子落盘。"
    ),
    responses={
        422: {
            "model": _ApiErrorResponse,
            "description": "取值非法（errorCode=CONFIG_INVALID）",
        }
    },
)
async def update_config(payload: config_core.AppConfigPatch) -> config_core.PublicAppConfig:
    """``PUT /api/system/config``：部分更新并返回脱敏结果。"""
    updated = await asyncio.to_thread(config_core.patch_config, payload)
    return config_core.PublicAppConfig.from_private(updated)


@router.get(
    "/profiles",
    response_model=list[config_core.ProfileInfo],
    summary="列出模组档案",
    description="扫描 save/ 下含合法 meta.json 的目录，按 created_at 升序返回。",
)
async def list_profiles() -> list[config_core.ProfileInfo]:
    """``GET /api/system/profiles``：档案列表（含是否当前档案）。"""
    return await asyncio.to_thread(config_core.list_profiles)


@router.post(
    "/profiles",
    response_model=config_core.ProfileInfo,
    summary="新建模组档案",
    description="建 save/<档案名>/ + meta.json；重名（大小写不敏感）→ 409。",
    responses={
        409: {"model": _ApiErrorResponse, "description": "档案已存在（PROFILE_EXISTS）"},
        422: {
            "model": _ApiErrorResponse,
            "description": "档案名非法（PROFILE_NAME_INVALID）",
        },
    },
)
async def create_profile(payload: CreateProfileRequest) -> config_core.ProfileInfo:
    """``POST /api/system/profiles``：创建档案（新建不自动激活）。"""
    try:
        return await asyncio.to_thread(config_core.create_profile, payload.name)
    except config_core.ProfileNameInvalidError as exc:
        raise _ApiError(422, ERROR_CODE_PROFILE_NAME_INVALID, str(exc)) from exc
    except config_core.ProfileExistsError as exc:
        raise _ApiError(409, ERROR_CODE_PROFILE_EXISTS, str(exc)) from exc


@router.post(
    "/profiles/active",
    response_model=config_core.PublicAppConfig,
    summary="切换当前档案",
    description="把 activeProfile 指向目标档案并立即落盘；不存在 → 404。",
    responses={
        404: {"model": _ApiErrorResponse, "description": "档案不存在（PROFILE_NOT_FOUND）"}
    },
)
async def switch_active_profile(payload: SwitchProfileRequest) -> config_core.PublicAppConfig:
    """``POST /api/system/profiles/active``：切换当前档案（返回脱敏配置）。"""
    try:
        updated = await asyncio.to_thread(config_core.set_active_profile, payload.name)
    except config_core.ProfileNotFoundError as exc:
        raise _ApiError(404, ERROR_CODE_PROFILE_NOT_FOUND, str(exc)) from exc
    return config_core.PublicAppConfig.from_private(updated)

@router.delete(
    "/profiles/{name:path}",
    response_model=config_core.PublicAppConfig,
    summary="删除模组档案",
    description=(
        "名字大小写不敏感 → 物理删除规范名目录；不存在 → 404 PROFILE_NOT_FOUND；"
        "有进行中任务 → 409 PROFILE_BUSY。删除当前档案后 activeProfile 置 null。"
    ),
    responses={
        404: {"model": _ApiErrorResponse, "description": "档案不存在（PROFILE_NOT_FOUND）"},
        409: {"model": _ApiErrorResponse, "description": "档案有进行中任务（PROFILE_BUSY）"},
    },
)
async def delete_profile(name: str) -> config_core.PublicAppConfig:
    """``DELETE /api/system/profiles/{name}``：删除档案并返回脱敏配置。"""
    try:
        canonical = await asyncio.to_thread(config_core.resolve_profile_name, name)
    except config_core.ProfileNotFoundError as exc:
        raise _ApiError(404, ERROR_CODE_PROFILE_NOT_FOUND, str(exc)) from exc

    manager = tasks_core.get_task_manager()
    if manager.has_active_task_for_profile(canonical):
        raise _ApiError(
            409,
            ERROR_CODE_PROFILE_BUSY,
            f"该档案有进行中的任务，暂时不能删除：{canonical}",
        )

    try:
        with manager.profile_operation(canonical, "delete"):
            updated = await tasks_core.wait_for_profile_io(config_core.delete_profile, canonical)
    except config_core.ProfileNotFoundError as exc:
        raise _ApiError(404, ERROR_CODE_PROFILE_NOT_FOUND, str(exc)) from exc
    except config_core.ProfileBusyError as exc:
        # 复盘 D4-S2：Windows 文件锁（并发模组库检索持连接）→ rmtree 失败；
        # 与「有进行中任务」同码同状态（409 PROFILE_BUSY），⛔ 不漏裸 500。
        raise _ApiError(409, ERROR_CODE_PROFILE_BUSY, str(exc)) from exc
    return config_core.PublicAppConfig.from_private(updated)
