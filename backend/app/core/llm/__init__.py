"""LLM 适配层公共面（core 层对外唯一入口；架构文档 §4.2）。

上层（``app/api/modules/llm.py``、后续 R3 任务模型）只从本包 import，不直接触碰
``client.py`` / ``errors.py`` 的内部实现细节。

导出：

- 客户端与定型对象：:class:`LlmClient` / :class:`ChatResult` / :class:`LlmStreamEvent` /
  :class:`TokenUsage` / :class:`ProbeOutcome` / :class:`ChatMessage`
- 错误类型与五码常量：:class:`LlmError` /
  :data:`ERROR_CODE_NOT_CONFIGURED` / :data:`ERROR_CODE_INVALID_KEY` /
  :data:`ERROR_CODE_INSUFFICIENT_BALANCE` / :data:`ERROR_CODE_NETWORK_ERROR` /
  :data:`ERROR_CODE_UPSTREAM_ERROR`
- 「SSE 四事件契约（thinking / token / done / error）」的完整定义在
  :mod:`app.core.llm.client` 模块 docstring 里（R3 统一任务模型与前端消费的唯一口径；
  thinking = 思维链增量，data 与 token 同构，PRD v2.11）。
"""

from app.core.llm.client import (
    CHAT_COMPLETIONS_PATH,
    CHAT_TOTAL_TIMEOUT_SECONDS,
    CONNECT_TIMEOUT_SECONDS,
    DETECT_MESSAGE,
    DETECT_MAX_TOKENS,
    DETECT_TOTAL_TIMEOUT_SECONDS,
    FINISH_REASON_ABORTED,
    FINISH_REASON_LENGTH,
    FINISH_REASON_STOP,
    MAX_NETWORK_RETRIES,
    PROBE_MAX_TOKENS,
    PROBE_MESSAGE,
    PROBE_TOTAL_TIMEOUT_SECONDS,
    RETRY_BACKOFF_BASE_SECONDS,
    STREAM_DONE_SENTINEL,
    ChatMessage,
    ChatResult,
    FinishReason,
    LlmClient,
    LlmStreamEvent,
    ProbeOutcome,
    StreamEventKind,
    TokenUsage,
    chat_completions_url,
    normalize_base_url,
)
from app.core.llm.errors import (
    ERROR_CODE_INSUFFICIENT_BALANCE,
    ERROR_CODE_INVALID_KEY,
    ERROR_CODE_NETWORK_ERROR,
    ERROR_CODE_NOT_CONFIGURED,
    ERROR_CODE_UPSTREAM_ERROR,
    LLM_ERROR_CODES,
    LLM_ERROR_CODE_LABELS,
    LlmError,
    classify_upstream_error,
    describe_upstream_error,
    extract_upstream_message,
    is_balance_related,
    mask_secret,
    sanitize_message,
)

from app.core.llm.reasoning import REASONING_VENDORS, build_thinking_payload, is_reasoning_message

__all__ = [
    "REASONING_VENDORS",
    "build_thinking_payload",
    "is_reasoning_message",
    "CHAT_COMPLETIONS_PATH",
    "CHAT_TOTAL_TIMEOUT_SECONDS",
    "CONNECT_TIMEOUT_SECONDS",
    "DETECT_MESSAGE",
    "DETECT_MAX_TOKENS",
    "DETECT_TOTAL_TIMEOUT_SECONDS",
    "ChatMessage",
    "ChatResult",
    "ERROR_CODE_INSUFFICIENT_BALANCE",
    "ERROR_CODE_INVALID_KEY",
    "ERROR_CODE_NETWORK_ERROR",
    "ERROR_CODE_NOT_CONFIGURED",
    "ERROR_CODE_UPSTREAM_ERROR",
    "FINISH_REASON_ABORTED",
    "FINISH_REASON_LENGTH",
    "FINISH_REASON_STOP",
    "FinishReason",
    "LLM_ERROR_CODES",
    "LLM_ERROR_CODE_LABELS",
    "LlmClient",
    "LlmError",
    "LlmStreamEvent",
    "MAX_NETWORK_RETRIES",
    "PROBE_MAX_TOKENS",
    "PROBE_MESSAGE",
    "PROBE_TOTAL_TIMEOUT_SECONDS",
    "ProbeOutcome",
    "RETRY_BACKOFF_BASE_SECONDS",
    "STREAM_DONE_SENTINEL",
    "StreamEventKind",
    "TokenUsage",
    "chat_completions_url",
    "classify_upstream_error",
    "describe_upstream_error",
    "extract_upstream_message",
    "is_balance_related",
    "mask_secret",
    "normalize_base_url",
    "sanitize_message",
]
