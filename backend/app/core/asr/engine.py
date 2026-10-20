"""faster-whisper small / CPU int8。仅本地读取，输入输出均不落盘。

模型初始化锁保证进程内单例；推理锁覆盖惰性 segments 的完整消费。
这是 CPU 推理串行化，不是 R2 的麦克风占用锁；等待中的请求不取消。
"""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re
from threading import Lock
from time import perf_counter
from typing import Any

from app.core.config import resolve_resources_root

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
class TranscriptionResult:
    text: str
    language: str
    language_probability: float
    duration_ms: int
    elapsed_ms: int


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


def transcribe_clip(audio: bytes) -> TranscriptionResult:
    """audio bytes → 不可变结果。同步、阻塞、无持久化、无目标状态。

    API 调用方必须经 asyncio.to_thread；elapsed_ms 含解码、排队与首次加载。
    language 自动识别，中文测试不强制 language='zh'，保留识别概率的真实含义。
    """
    started = perf_counter()
    if not isinstance(audio, bytes) or not audio or len(audio) > MAX_AUDIO_BYTES:
        raise AsrError("ASR_INVALID", "音频内容为空或超过大小上限")
    decoded = _decode_clip(audio)
    with _inference_lock:
        model = _get_model()
        try:
            segments, info = model.transcribe(decoded, beam_size=5)
            text = "".join(segment.text for segment in segments).strip()
            return TranscriptionResult(
                text=text, language=info.language,
                language_probability=float(info.language_probability),
                duration_ms=round(decoded.size / SAMPLE_RATE * 1000),
                elapsed_ms=max(1, round((perf_counter() - started) * 1000)),
            )
        except Exception as exc:
            raise AsrError("ASR_TRANSCRIPTION_FAILED", "本地语音转写失败，请重试") from exc