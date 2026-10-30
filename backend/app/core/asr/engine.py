"""faster-whisper small / CPU int8。仅本地读取，输入输出均不落盘。

模型初始化锁保证进程内单例；推理锁覆盖惰性 segments 的完整消费。
这是 CPU 推理串行化，不是 R2 的麦克风占用锁；等待中的请求不取消。
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re
from threading import Lock
from time import perf_counter
from typing import Any

from app.core.config import resolve_resources_root
from app.core.asr.vocabulary import build_prompt

MAX_BASE64_LENGTH = 10 * 1024 * 1024
MAX_AUDIO_BYTES = MAX_BASE64_LENGTH * 3 // 4
MAX_DURATION_SECONDS = 60
MODEL_FILES = ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")
MODEL_CACHE_NAME = "models--Systran--faster-whisper-small"
SAMPLE_RATE = 16000


class AsrError(Exception):
    """同 LlmError 的 code/message 范式；消息不回显底层文件内容。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class TranscriptWord:
    text: str
    start_ms: int
    end_ms: int


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    text: str
    language: str
    language_probability: float
    duration_ms: int
    elapsed_ms: int
    words: tuple[TranscriptWord, ...] = ()
    has_speech: bool = True
    speech_end_ms: int = 0


_model: Any = None
_model_lock = Lock()
_inference_lock = Lock()


def _complete_snapshot(path: Path) -> bool:
    return all((path / name).is_file() and (path / name).stat().st_size > 0
               for name in MODEL_FILES)


def resolve_model_path() -> Path:
    """仅在统一 resources 入口下解析 HF 缓存；不建目录、不触发下载。"""
    cache = resolve_resources_root() / "asr-models" / MODEL_CACHE_NAME
    try:
        ref = cache / "refs/main"
        if ref.is_file():
            revision = ref.read_text(encoding="utf-8").strip()
            if re.fullmatch(r"[0-9a-fA-F]{40}", revision):
                snapshot = cache / "snapshots" / revision
                if _complete_snapshot(snapshot):
                    return snapshot
        else:
            snapshots = cache / "snapshots"
            if snapshots.is_dir():
                for snapshot in sorted(snapshots.iterdir(), reverse=True):
                    if re.fullmatch(r"[0-9a-fA-F]{40}", snapshot.name) and _complete_snapshot(snapshot):
                        return snapshot
    except OSError as exc:
        raise AsrError("ASR_MODEL_UNAVAILABLE", "语音模型无法读取，请检查安装目录权限") from exc
    raise AsrError("ASR_MODEL_NOT_FOUND", "语音模型缺失或不完整，请重新安装模型资源")


def _load_model(path: Path) -> Any:
    from faster_whisper import WhisperModel

    return WhisperModel(str(path), device="cpu", compute_type="int8", local_files_only=True)


def _get_model() -> Any:
    global _model
    with _model_lock:
        if _model is None:
            path = resolve_model_path()
            try:
                _model = _load_model(path)
            except Exception as exc:
                raise AsrError("ASR_MODEL_UNAVAILABLE", "语音模型加载失败，请检查模型资源") from exc
        return _model


def _decode_clip(audio: bytes) -> Any:
    """按实际帧计时预检，限制压缩音频解码长度，再走上游标准解码。

    不相信容器 duration 元数据；在第一个超限帧即停止，避免先完整解压长音频。
    保留 av 13 与 faster-whisper 的既有 decode_audio 调用组合。
    """
    import av
    from faster_whisper.audio import decode_audio

    try:
        duration = 0.0
        # 限制 FFmpeg 探测，禁止播放列表/外部协议；预检成功后才进入上游解码。
        with av.open(BytesIO(audio), mode="r", metadata_errors="ignore", options={
            "format_whitelist": "wav,mp3,matroska,webm,ogg,mov,flac",
            "protocol_whitelist": "pipe",
        }) as container:
            for frame in container.decode(audio=0):
                if not frame.sample_rate:
                    raise ValueError("missing sample rate")
                duration += frame.samples / frame.sample_rate
                if duration > MAX_DURATION_SECONDS + 1e-6:
                    raise AsrError("ASR_INVALID", "音频时长不能超过 60 秒")
        decoded = decode_audio(BytesIO(audio), sampling_rate=SAMPLE_RATE)
        if decoded.size == 0:
            raise ValueError("empty audio")
        if decoded.size > MAX_DURATION_SECONDS * SAMPLE_RATE:
            raise AsrError("ASR_INVALID", "音频时长不能超过 60 秒")
        return decoded
    except AsrError:
        raise
    except Exception as exc:
        raise AsrError("ASR_INVALID", "音频内容无效或无法解码") from exc


# 门控不加 padding，供前端辨别新增尾音；实际解码额外保留 400ms 边缘。
VAD_PARAMETERS = dict(threshold=0.35, min_speech_duration_ms=64,
                      min_silence_duration_ms=500, speech_pad_ms=0)


def _speech_spans(decoded: Any) -> list[dict[str, int]]:
    from faster_whisper.vad import VadOptions, get_speech_timestamps
    return get_speech_timestamps(decoded, VadOptions(**VAD_PARAMETERS))


def transcribe_clip(audio: bytes, *, vocabulary: Iterable[str] = (),
                    word_timestamps: bool = False, detect_only: bool = False,
                    language: str | None = None) -> TranscriptionResult:
    """本地 VAD → 有界术语提示 → Whisper；无语音/探测请求不加载 Whisper。

    API 经 to_thread 调用；耗时含排队。时间戳仍相对原始输入，含被 VAD 跳过的停顿。
    language 未指定时自动识别；指定时 language_probability=1 是配置值，不是置信度。
    """
    started = perf_counter()
    if not isinstance(audio, bytes) or not audio or len(audio) > MAX_AUDIO_BYTES:
        raise AsrError("ASR_INVALID", "音频内容为空或超过大小上限")
    decoded = _decode_clip(audio)
    duration_ms = round(decoded.size / SAMPLE_RATE * 1000)
    with _inference_lock:
        try:
            spans = _speech_spans(decoded)
            speech_end = round(spans[-1]["end"] / SAMPLE_RATE * 1000) if spans else 0
            if not spans or detect_only:
                return TranscriptionResult("", "", 0.0, duration_ms,
                    max(1, round((perf_counter() - started) * 1000)),
                    has_speech=bool(spans), speech_end_ms=speech_end)
            model = _get_model()
            def token_count(text: str) -> int:
                tokenizer = getattr(model, "hf_tokenizer", None)
                ids = tokenizer.encode(text).ids if tokenizer is not None else None
                return len(ids) if isinstance(ids, list) else len(text)
            segments, info = model.transcribe(
                # 短窗常在未完句处截止；不对不确定尾部反复升温采样。
                decoded, beam_size=5, temperature=0.0, initial_prompt=build_prompt(vocabulary, token_count),
                vad_filter=True, vad_parameters={**VAD_PARAMETERS, "speech_pad_ms": 400},
                word_timestamps=word_timestamps, language=language,
            )
            text_parts: list[str] = []
            words: list[TranscriptWord] = []
            for segment in segments:
                text_parts.append(segment.text)
                if word_timestamps:
                    for word in segment.words or ():
                        start = max(0, min(duration_ms, round(word.start * 1000)))
                        end = max(start, min(duration_ms, round(word.end * 1000)))
                        words.append(TranscriptWord(word.word, start, end))
            return TranscriptionResult(
                text="".join(text_parts).strip(), language=info.language,
                language_probability=float(info.language_probability),
                duration_ms=duration_ms,
                elapsed_ms=max(1, round((perf_counter() - started) * 1000)),
                words=tuple(words), has_speech=True, speech_end_ms=speech_end,
            )
        except AsrError:
            raise
        except Exception as exc:
            raise AsrError("ASR_TRANSCRIPTION_FAILED", "本地语音转写失败，请重试") from exc
