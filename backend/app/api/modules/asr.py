"""共享 ASR 同步 JSON API；阻塞推理经 to_thread，错误体统一置顶。"""
import asyncio
import base64
import binascii
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.api.contracts import ApiError, ApiErrorResponse, ContractApiRoute
from app.core.asr import AsrError, transcribe_clip
from app.core.asr.engine import MAX_BASE64_LENGTH


class AsrModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class AsrTranscribeRequest(AsrModel):
    audio_base64: str = Field(min_length=1, max_length=MAX_BASE64_LENGTH)
    mime_type: Literal["audio/wav", "audio/x-wav", "audio/webm", "audio/ogg",
                       "audio/mp4", "audio/mpeg", "audio/flac", "audio/x-flac"]

    @field_validator("mime_type", mode="before")
    @classmethod
    def normalize_mime(cls, value: object) -> object:
        if isinstance(value, str):
            return value.split(";", 1)[0].strip().lower()
        return value

    @field_validator("audio_base64")
    @classmethod
    def validate_base64(cls, value: str) -> str:
        try:
            if not base64.b64decode(value, validate=True):
                raise ValueError("音频内容不能为空")
        except (binascii.Error, ValueError) as exc:
            raise ValueError("音频必须是合法 base64") from exc
        return value


class AsrTranscribeResponse(AsrModel):
    text: str
    language: str
    language_probability: float = Field(ge=0, le=1)
    duration_ms: int = Field(ge=0)
    elapsed_ms: int = Field(gt=0)


class AsrRoute(ContractApiRoute):
    default_validation_error_code = "ASR_INVALID"


router = APIRouter(prefix="/api/asr", tags=["asr"], route_class=AsrRoute)


@router.post("/transcribe", response_model=AsrTranscribeResponse, responses={
    422: {"model": ApiErrorResponse, "description": "ASR_INVALID：base64、mime、大小或时长非法"},
    500: {"model": ApiErrorResponse, "description": "ASR_MODEL_NOT_FOUND / ASR_MODEL_UNAVAILABLE / ASR_TRANSCRIPTION_FAILED"},
})
async def transcribe(payload: AsrTranscribeRequest) -> AsrTranscribeResponse:
    try:
        result = await asyncio.to_thread(transcribe_clip, base64.b64decode(payload.audio_base64, validate=True))
        return AsrTranscribeResponse(
            text=result.text, language=result.language, language_probability=result.language_probability,
            duration_ms=result.duration_ms, elapsed_ms=result.elapsed_ms,
        )
    except AsrError as exc:
        raise ApiError(422 if exc.code == "ASR_INVALID" else 500, exc.code, exc.message) from exc