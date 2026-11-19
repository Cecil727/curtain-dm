"""全局预设 NPC 库 HTTP 面（``/api/presets``，PRD F-03-3 / §7.3；排期 D5R1）。

职责边界：

- 本文件是 **HTTP 门面**：请求 / 响应契约、错误码映射；存储与校验一律走
  ``app.core.presets.library``（core 层 ⛔ 不含 HTTP 概念，架构文档 §4.1）。
- ``main.py`` 只做一行聚合注册。
- 错误机制取自 ``app.api.contracts``（``ContractApiRoute`` 薄子类，⛔ 不复刻六件套、
  ⛔ 不从 ``system.py`` 取 ``ApiErrorResponse``）；本轮新增两码定义在本模块
  —— ``PRESET_INVALID``（422）/ ``PRESET_NOT_FOUND``（404），与 ``PROFILE_NOT_FOUND`` /
  ``PROFILE_BUSY`` 同范式：仅本 HTTP 面消费，⛔ 不进 core 层码表。
- 并发口径（复盘 S4）：文件读写与 base64 解码一律经 ``asyncio.to_thread``，
  ⛔ 不在事件循环里直接调用。
- 全局数据口径（PRD §1.6 L80）：本库落 ``<data_dir>/presets/``，⛔ 不进
  ``save/<档案>/``；前端 ⛔ 不接 ``profilesStore.epoch``（预设库不随档案切换变化）。

端点一览
--------

| 方法 | 路径 | 契约 |
|---|---|---|
| GET | ``/api/presets/library`` | 三组 + 人物列表（⛔ 不含立绘字节，只给 ``hasPortrait``） |
| POST | ``/api/presets/import`` | ``{contentJson}`` → 新人物（仅进自定义组） |
| POST | ``/api/presets/{characterId}/portrait`` | ``{imageBase64, mimeType}`` → 更新后人物 |
| GET | ``/api/presets/{characterId}/portrait`` | 图片字节（``media_type`` = mimeType）；无此人或无立绘 → 404 |
| DELETE | ``/api/presets/{characterId}`` | 204；连带删除立绘文件（内置占位人物同样可删） |
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Final, TypeVar

from fastapi import APIRouter, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

# 共享响应契约模型来自 contracts.py：错误体形状全站唯一。
from app.api.contracts import (
    ApiError as _ApiError,
    ApiErrorResponse,
    ContractApiRoute,
    ERROR_CODE_CONFIG_INVALID,
)
from app.core.config import NpcPortraitStyle
from app.core.presets import library as preset_library

_CAMEL_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

_API_PREFIX = "/api/presets"

#: 本轮新增两码（D5R1 拍板 #5）：⛔ 只此两个，其余一律复用既有码。
ERROR_CODE_PRESET_INVALID: Final[str] = "PRESET_INVALID"
ERROR_CODE_PRESET_NOT_FOUND: Final[str] = "PRESET_NOT_FOUND"

_T = TypeVar("_T")


class _PresetsApiRoute(ContractApiRoute):
    """预设库 422 默认 ``PRESET_INVALID``（路径含角色 id，故按默认码收口）。"""

    default_validation_error_code = ERROR_CODE_PRESET_INVALID


router = APIRouter(prefix=_API_PREFIX, tags=["presets"], route_class=_PresetsApiRoute)


# ---------------------------------------------------------------------------
# 契约模型（全 camelCase）
# ---------------------------------------------------------------------------


class PresetCharacterPayload(BaseModel):
    """人物列表项（``description`` 为摘要；全文在库里，⛔ 不经本端点透出）。"""

    model_config = _CAMEL_CONFIG

    id: str = Field(description="人物标识（seed 用可读别名 / 导入用 uuid4 hex）")
    name: str
    group: str = Field(description="community / races / custom")
    builtin: bool = Field(description="是否随包占位人物（⛔ 不影响可删除性）")
    has_portrait: bool = Field(description="是否已配置立绘（字节走立绘端点）")
    description: str = Field(description="description 摘要（超长截断，最多 160 字）")
    note: str | None = Field(default=None, description="备注（占位数据提示等）")
    source: str = Field(description="seed / import")
    imported_at: str | None = Field(default=None, description="导入时间（seed 为 null）")


class PresetGroupPayload(BaseModel):
    """一个分组（含人物计数，前端组头直接展示）。"""

    model_config = _CAMEL_CONFIG

    id: str
    title: str
    disclaimer: str | None = Field(default=None, description="组级叠甲声明（社区二创组必有）")
    count: int
    characters: list[PresetCharacterPayload]


class PresetLibraryResponse(BaseModel):
    """``GET /api/presets/library`` 响应契约。"""

    model_config = _CAMEL_CONFIG

    version: int
    initialized_at: str | None = None
    groups: list[PresetGroupPayload]


class PresetImportRequest(BaseModel):
    """``POST /api/presets/import`` 请求体（内容式：前端读文本后整串传入）。"""

    model_config = _CAMEL_CONFIG

    content_json: str = Field(
        min_length=1,
        description="chara_card_v2 JSON 文本内容（≤1MB；由 core 层按 spec 校验）",
    )


class PresetPortraitUploadRequest(BaseModel):
    """``POST /api/presets/{characterId}/portrait`` 请求体（内容式，零 multipart 依赖）。"""

    model_config = _CAMEL_CONFIG

    image_base64: str = Field(min_length=1, description="立绘 base64 文本（解码后 ≤5MB）")
    mime_type: str = Field(min_length=1, description="image/png | image/jpeg | image/webp")


class PresetCharacterResponse(BaseModel):
    """单人物响应（导入 / 上传立绘共用）。"""

    model_config = _CAMEL_CONFIG

    character: PresetCharacterPayload


# ---------------------------------------------------------------------------
# core 层异常 → HTTP 错误（唯一映射点）
# ---------------------------------------------------------------------------


async def _run_core(func: Callable[..., _T], *args: object) -> _T:
    """在线程池里执行 core 调用，并把 core 异常统一翻译成 HTTP 错误。

    - :class:`preset_library.PresetInvalidError` → 422 ``PRESET_INVALID``；
    - :class:`preset_library.PresetNotFoundError` → 404 ``PRESET_NOT_FOUND``；
    - 库索引 / 随包 seed 损坏 → 500 ``CONFIG_INVALID``（**复用**既有码，⛔ 不新增第三个）。
    """
    try:
        return await asyncio.to_thread(func, *args)
    except preset_library.PresetInvalidError as exc:
        raise _ApiError(422, ERROR_CODE_PRESET_INVALID, str(exc)) from exc
    except preset_library.PresetNotFoundError as exc:
        raise _ApiError(404, ERROR_CODE_PRESET_NOT_FOUND, str(exc)) from exc
    except preset_library.PresetLibraryCorruptError as exc:
        raise _ApiError(500, ERROR_CODE_CONFIG_INVALID, str(exc)) from exc
    except preset_library.PresetError as exc:
        raise _ApiError(500, ERROR_CODE_CONFIG_INVALID, str(exc)) from exc


def _character_payload(character: preset_library.PresetCharacter) -> PresetCharacterPayload:
    """core 记录 → 响应模型（唯一投影点）。"""
    return PresetCharacterPayload(**character.to_public_payload())


# ---------------------------------------------------------------------------
# 端点
# ---------------------------------------------------------------------------


@router.get(
    "/library",
    response_model=PresetLibraryResponse,
    summary="全局预设 NPC 库（三组 + 人物列表）",
    description=(
        "返回三组（社区二创 / 经典种族预设 / 自定义预设）及各自人物列表。"
        "⛔ 不返回立绘字节，只有 `hasPortrait` 布尔；立绘走 "
        "`GET /api/presets/{characterId}/portrait`。本库为全局数据，不随档案切换变化。"
    ),
    responses={
        500: {
            "model": ApiErrorResponse,
            "description": "库索引或随包预置数据损坏（CONFIG_INVALID）",
        }
    },
)
async def get_preset_library() -> PresetLibraryResponse:
    """``GET /api/presets/library``：预设库全量视图（首访自动建库）。"""
    library = await _run_core(preset_library.load_library)
    return PresetLibraryResponse(**library.to_public_payload())


@router.post(
    "/import",
    response_model=PresetCharacterResponse,
    summary="上传新预设人物（chara_card_v2）",
    description=(
        "入参 `{contentJson}` 为 chara_card_v2 JSON 文本。"
        "顶层 `spec` 必须为 `chara_card_v2` 且 `data.name` 非空；"
        "常用字段原样保留，人物只进**自定义预设**组。"
        "JSON 损坏 / spec 不符 / name 空 / 超 1MB → 422 `PRESET_INVALID`。"
    ),
    responses={
        422: {"model": ApiErrorResponse, "description": "JSON 内容非法（PRESET_INVALID）"},
        500: {"model": ApiErrorResponse, "description": "库索引损坏（CONFIG_INVALID）"},
    },
)
async def import_preset_character(payload: PresetImportRequest) -> PresetCharacterResponse:
    """``POST /api/presets/import``：导入一个 chara_card_v2 人物。"""
    character = await _run_core(preset_library.import_character, payload.content_json)
    return PresetCharacterResponse(character=_character_payload(character))


@router.post(
    "/{characterId}/portrait",
    response_model=PresetCharacterResponse,
    summary="上传 / 替换预设人物立绘",
    description=(
        "入参 `{imageBase64, mimeType}`（内容式，⛔ 不走 multipart）。"
        "mimeType 白名单 = `image/png` / `image/jpeg` / `image/webp`，解码后 ≤5MB；"
        "超限 / 非白名单 / base64 非法 → 422 `PRESET_INVALID`；人物不存在 → 404 `PRESET_NOT_FOUND`。"
    ),
    responses={
        404: {"model": ApiErrorResponse, "description": "预设人物不存在（PRESET_NOT_FOUND）"},
        422: {"model": ApiErrorResponse, "description": "立绘内容非法（PRESET_INVALID）"},
        500: {"model": ApiErrorResponse, "description": "库索引损坏（CONFIG_INVALID）"},
    },
)
async def upload_preset_portrait(
    payload: PresetPortraitUploadRequest,
    character_id: str = Path(alias="characterId"),
) -> PresetCharacterResponse:
    """``POST /api/presets/{characterId}/portrait``：写入 / 替换立绘。"""
    character = await _run_core(
        preset_library.set_portrait,
        character_id,
        payload.image_base64,
        payload.mime_type,
    )
    return PresetCharacterResponse(character=_character_payload(character))


@router.get(
    "/{characterId}/portrait",
    response_class=Response,
    summary="读取预设人物立绘",
    description=(
        "返回图片字节（`Content-Type` = 该人物立绘的 mimeType）。"
        "无立绘 / 无此人物 / 索引指向的文件缺失 → 404 `PRESET_NOT_FOUND`。"
    ),
    responses={
        200: {
            "description": "立绘字节（png / jpeg / webp）",
            "content": {
                "image/png": {},
                "image/jpeg": {},
                "image/webp": {},
            },
        },
        404: {"model": ApiErrorResponse, "description": "人物或立绘不存在（PRESET_NOT_FOUND）"},
        422: {"model": ApiErrorResponse, "description": "立绘风格无效（PRESET_INVALID）"},
        500: {"model": ApiErrorResponse, "description": "库索引损坏（CONFIG_INVALID）"},
    },
)
async def get_preset_portrait(
    character_id: str = Path(alias="characterId"),
    style: NpcPortraitStyle | None = Query(default=None, description="预览使用的肖像风格。"),
) -> Response:
    """``GET /api/presets/{characterId}/portrait``：立绘字节（前端 `<img src>` 直取）。"""
    data, mime_type = await _run_core(preset_library.read_portrait, character_id, style)
    return Response(content=data, media_type=mime_type)


@router.delete(
    "/{characterId}",
    status_code=204,
    response_class=Response,
    summary="删除预设人物",
    description=(
        "逐人物删除（PRD §7.3：不限组，内置占位人物同样可删），连带删除该人物立绘文件；"
        "删除永久生效（⛔ 重启 / 重新加载不补种）。人物不存在 → 404 `PRESET_NOT_FOUND`。"
    ),
    responses={
        404: {"model": ApiErrorResponse, "description": "预设人物不存在（PRESET_NOT_FOUND）"},
        500: {"model": ApiErrorResponse, "description": "库索引损坏（CONFIG_INVALID）"},
    },
)
async def delete_preset_character(character_id: str = Path(alias="characterId")) -> Response:
    """``DELETE /api/presets/{characterId}``：删除人物 + 连带删立绘。"""
    await _run_core(preset_library.delete_character, character_id)
    return Response(status_code=204)


__all__ = [
    "ERROR_CODE_PRESET_INVALID",
    "ERROR_CODE_PRESET_NOT_FOUND",
    "PresetCharacterPayload",
    "PresetCharacterResponse",
    "PresetGroupPayload",
    "PresetImportRequest",
    "PresetLibraryResponse",
    "PresetPortraitUploadRequest",
    "delete_preset_character",
    "get_preset_library",
    "get_preset_portrait",
    "import_preset_character",
    "router",
    "upload_preset_portrait",
]
