"""共享 ASR 同步 JSON API；阻塞推理经 to_thread，错误体统一置顶。"""
import asyncio
import base64
import binascii
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from app.api.contracts import ApiError, ApiErrorResponse, ContractApiRoute
from app.core import candidates, npc_roster
from app.core import config as config_core
from app.core.asr import AsrError, transcribe_clip
from app.core.asr.engine import MAX_BASE64_LENGTH
from app.core.asr.vocabulary import PRODUCT_TERMS, normalize_terms


class AsrModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")


class AsrTranscribeRequest(AsrModel):
    audio_base64: str = Field(min_length=1, max_length=MAX_BASE64_LENGTH)
    mime_type: Literal["audio/wav", "audio/x-wav", "audio/webm", "audio/ogg",
                       "audio/mp4", "audio/mpeg", "audio/flac", "audio/x-flac"]

    vocabulary: list[Annotated[str, Field(strict=True, min_length=1, max_length=32)]] = Field(default_factory=list, max_length=64)
    language: Literal["zh", "en"] | None = Field(default=None, description="未指定则自动检测；中文界面指定 zh 可避免每窗口重复语言检测，仍识别英文缩写")
    word_timestamps: bool = Field(default=False, strict=True)
    detect_only: bool = Field(default=False, strict=True)

    @field_validator("vocabulary")
    @classmethod
    def validate_terms(cls, value: list[str]) -> list[str]:
        if any(not term.strip() or any(ord(c) < 32 for c in term) for term in value):
            raise ValueError("术语不能为空或包含控制字符")
        return normalize_terms(value)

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


class AsrWord(AsrModel):
    text: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)


class AsrVocabularyResponse(AsrModel):
    vocabulary: list[str]
    profile_name: str | None


class AsrTranscribeResponse(AsrModel):
    text: str
    language: str
    language_probability: float = Field(ge=0, le=1, description="自动检测的语言概率；指定 language 时恒为 1，非转写置信度；无语音为 0")
    duration_ms: int = Field(ge=0)
    elapsed_ms: int = Field(gt=0)
    words: list[AsrWord]
    has_speech: bool
    speech_end_ms: int = Field(ge=0)


class AsrRoute(ContractApiRoute):
    default_validation_error_code = "ASR_INVALID"


router = APIRouter(prefix="/api/asr", tags=["asr"], route_class=AsrRoute)


@router.post("/transcribe", response_model=AsrTranscribeResponse, responses={
    422: {"model": ApiErrorResponse, "description": "ASR_INVALID：base64、mime、大小或时长非法"},
    500: {"model": ApiErrorResponse, "description": "ASR_MODEL_NOT_FOUND / ASR_MODEL_UNAVAILABLE / ASR_TRANSCRIPTION_FAILED"},
})
async def transcribe(payload: AsrTranscribeRequest) -> AsrTranscribeResponse:
    try:
        options = {}
        if payload.vocabulary:
            options["vocabulary"] = payload.vocabulary
        if payload.language is not None:
            options["language"] = payload.language
        if payload.word_timestamps:
            options["word_timestamps"] = True
        if payload.detect_only:
            options["detect_only"] = True
        result = await asyncio.to_thread(transcribe_clip, base64.b64decode(payload.audio_base64, validate=True), **options)
        return AsrTranscribeResponse(
            text=result.text, language=result.language, language_probability=result.language_probability,
            duration_ms=result.duration_ms, elapsed_ms=result.elapsed_ms,
            words=[AsrWord(text=w.text, start_ms=w.start_ms, end_ms=w.end_ms) for w in result.words],
            has_speech=result.has_speech, speech_end_ms=result.speech_end_ms,
        )
    except AsrError as exc:
        raise ApiError(422 if exc.code == "ASR_INVALID" else 500, exc.code, exc.message) from exc


def _active_vocabulary() -> AsrVocabularyResponse:
    try:
        profile = config_core.require_active_profile()
    except config_core.ProfileRequiredError:
        return AsrVocabularyResponse(vocabulary=list(PRODUCT_TERMS), profile_name=None)
    terms = list(PRODUCT_TERMS)
    for state in (candidates.read_state(profile), npc_roster.read_state(profile)):
        if not state:
            continue
        if not isinstance(state, dict) or not isinstance(state.get("items", []), list):
            raise ValueError("invalid vocabulary state")
        terms.append(state.get("moduleName", ""))
        for item in state.get("items", []):
            if not isinstance(item, dict):
                raise ValueError("invalid vocabulary item")
            terms.append(item.get("name", ""))
            card = item.get("card")
            if isinstance(card, dict):
                terms.append(card.get("name", ""))
    return AsrVocabularyResponse(vocabulary=normalize_terms(terms), profile_name=profile)


@router.get("/vocabulary", response_model=AsrVocabularyResponse, responses={
    500: {"model": ApiErrorResponse, "description": "ASR_CONTEXT_UNAVAILABLE：档案术语无法读取"},
})
async def vocabulary() -> AsrVocabularyResponse:
    """每次收音固定一份快照，仅模块名和人物名，不向模型发送档案正文。"""
    try:
        return await asyncio.to_thread(_active_vocabulary)
    except (OSError, ValueError, config_core.ConfigError) as exc:
        raise ApiError(500, "ASR_CONTEXT_UNAVAILABLE", "语音术语无法读取，请检查当前档案") from exc
