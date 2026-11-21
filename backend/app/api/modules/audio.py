"""音频 HTTP 契约：阻塞读经 to_thread，顶层错误体，camelCase。"""

import asyncio

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.api.contracts import ApiError, ApiErrorResponse, ContractApiRoute
from app.core.audio import service
from app.core.llm import LlmError, sanitize_message

_CAMEL_CONFIG = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class AudioModel(BaseModel):
    model_config = _CAMEL_CONFIG


class AudioSearchRequest(AudioModel):
    category: str = Field(min_length=1)
    tag_l2: str | None = None
    free_text: str | None = Field(default=None, min_length=1, max_length=200)
    top_k: int = Field(default=5, ge=1, le=10, strict=True)
    local_only: bool = Field(default=False, strict=True,
                             description="开团配乐检索传 true，仅本地匹配并返回可主动打开的 B 站搜索链接。")

    @field_validator("category", "tag_l2", "free_text")
    @classmethod
    def reject_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("不能为空白")
        return value


class AudioPreset(AudioModel):
    category: str
    tags: list[str]


class AudioLibrary(AudioModel):
    version: str
    card_total: int
    by_category: dict[str, int]
    built_at: str


class AudioPresetsResponse(AudioModel):
    presets: list[AudioPreset]
    library: AudioLibrary


class AudioTrack(AudioModel):
    seq: str
    category: str
    tag_l2: str
    tag_sub: str
    title: str
    url: str
    author: str
    plays: int | None
    likes: int | None
    duration: str
    features: str
    query_scene: str
    score: float
    channel: str


class AudioFallbackItem(AudioModel):
    name: str
    keywords: str
    search_url: str


class AudioFallback(AudioModel):
    triggered: bool
    items: list[AudioFallbackItem]
    notice: str | None


class AudioRewrite(AudioModel):
    feature_words: list[str]
    query: str


class AudioSearchResponse(AudioModel):
    tracks: list[AudioTrack]
    fallback: AudioFallback
    rewrite: AudioRewrite | None


class AudioRoute(ContractApiRoute):
    default_validation_error_code = service.ERROR_CODE_AUDIO_INVALID


router = APIRouter(prefix="/api/audio", tags=["audio"], route_class=AudioRoute)
_LIBRARY_ERROR = {"model": ApiErrorResponse, "description": "曲库资产缺失或损坏（AUDIO_LIBRARY_NOT_FOUND）"}


@router.get("/presets", response_model=AudioPresetsResponse, responses={500: _LIBRARY_ERROR})
async def get_presets() -> AudioPresetsResponse:
    try:
        return AudioPresetsResponse(**(await asyncio.to_thread(service.presets)))
    except service.AudioLibraryError as exc:
        raise ApiError(500, service.ERROR_CODE_AUDIO_LIBRARY_NOT_FOUND, str(exc)) from exc


@router.post("/search", response_model=AudioSearchResponse, responses={
    401: {"model": ApiErrorResponse, "description": "LLM_INVALID_KEY"},
    402: {"model": ApiErrorResponse, "description": "LLM_INSUFFICIENT_BALANCE"},
    409: {"model": ApiErrorResponse, "description": "LLM_NOT_CONFIGURED"},
    422: {"model": ApiErrorResponse, "description": "AUDIO_INVALID"},
    500: _LIBRARY_ERROR,
    502: {"model": ApiErrorResponse, "description": "LLM_NETWORK_ERROR / LLM_UPSTREAM_ERROR"},
})
async def search(payload: AudioSearchRequest) -> AudioSearchResponse:
    try:
        result = await service.search(**payload.model_dump())
        return AudioSearchResponse(**result)
    except service.AudioInvalidError as exc:
        raise ApiError(422, service.ERROR_CODE_AUDIO_INVALID, str(exc)) from exc
    except service.AudioLibraryError as exc:
        raise ApiError(500, service.ERROR_CODE_AUDIO_LIBRARY_NOT_FOUND, str(exc)) from exc
    except LlmError as exc:
        status = {"LLM_NOT_CONFIGURED": 409, "LLM_INVALID_KEY": 401,
                  "LLM_INSUFFICIENT_BALANCE": 402}.get(exc.code, 502)
        raise ApiError(status, exc.code, sanitize_message(exc.message) or "上游音乐改写失败") from exc
