"""共享离线 ASR 入口；不持有麦克风目标或档案状态。"""

from .engine import AsrError, TranscriptionResult, transcribe_clip

__all__ = ["AsrError", "TranscriptionResult", "transcribe_clip"]