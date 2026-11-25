"""LLM 适配层错误码与错误类型（core 层；架构文档 §4.2 + 红线 #4）。

职责边界：

- 只定义**五码**与「分类 / 脱敏」工具：⛔ 不 import fastapi、⛔ 不读配置、⛔ 不发请求、
  ⛔ 不含 HTTP 状态码映射（那是 ``app/api/modules/llm.py`` 的事）。
- 五码是**唯一口径**（红线 4：五码之外不得私设）：api 层、前端 ``errors.ts``、
  测试都以此表为准。

错误码表（触发条件，与任务卡逐字对齐）：

| code | 触发 |
|---|---|
| ``LLM_NOT_CONFIGURED`` | ``resolve_endpoint_config(page)`` 返回 None，或端点没有 API Key |
| ``LLM_INVALID_KEY`` | 上游 401 / 403 |
| ``LLM_INSUFFICIENT_BALANCE`` | 上游 402，或错误消息含 ``balance`` / ``insufficient``（大小写不敏感） |
| ``LLM_NETWORK_ERROR`` | 连接拒绝 / DNS 失败 / 超时（有界重试耗尽后），流式传输中断 |
| ``LLM_UPSTREAM_ERROR`` | 其余非 2xx（含 429 / 5xx），message 带上游状态码与错误摘要 |

API Key 红线（架构文档 §一 红线 #4）：:func:`sanitize_message` 是**所有**对外错误文本的
唯一出口——上游错误体 / 异常 ``str()`` 都先经它处理（已知密钥精确替换 + ``sk-`` 形态兜底
正则 + 空白规整 + 长度截断），保证 message 里永不出现明文 Key。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Final

# ---------------------------------------------------------------------------
# 五码（唯一事实来源）
# ---------------------------------------------------------------------------

#: 未配置：分页面模式下该页无端点配置，或端点缺 API Key（⛔ 绝不静默回退到全局）
ERROR_CODE_NOT_CONFIGURED: Final[str] = "LLM_NOT_CONFIGURED"

#: 鉴权失败：上游 401 / 403
ERROR_CODE_INVALID_KEY: Final[str] = "LLM_INVALID_KEY"

#: 余额 / 额度不足：上游 402，或错误消息含 balance / insufficient
ERROR_CODE_INSUFFICIENT_BALANCE: Final[str] = "LLM_INSUFFICIENT_BALANCE"

#: 网络类失败：连接拒绝 / DNS / 超时（重试耗尽后）/ 流式传输中断
ERROR_CODE_NETWORK_ERROR: Final[str] = "LLM_NETWORK_ERROR"

#: 其余上游错误：429 / 5xx / 结构异常等（message 带上游状态码与摘要）
ERROR_CODE_UPSTREAM_ERROR: Final[str] = "LLM_UPSTREAM_ERROR"

#: 全量错误码（供上层做白名单校验 / 测试断言；⛔ 不允许在别处新增）
LLM_ERROR_CODES: Final[frozenset[str]] = frozenset(
    {
        ERROR_CODE_NOT_CONFIGURED,
        ERROR_CODE_INVALID_KEY,
        ERROR_CODE_INSUFFICIENT_BALANCE,
        ERROR_CODE_NETWORK_ERROR,
        ERROR_CODE_UPSTREAM_ERROR,
    }
)

LLM_ERROR_CODE_LABELS: Final[Mapping[str, str]] = {
    ERROR_CODE_NOT_CONFIGURED: "LLM 端点未配置",
    ERROR_CODE_INVALID_KEY: "LLM API Key 无效或已失效",
    ERROR_CODE_INSUFFICIENT_BALANCE: "LLM 账户余额 / 额度不足",
    ERROR_CODE_NETWORK_ERROR: "LLM 上游网络异常",
    ERROR_CODE_UPSTREAM_ERROR: "LLM 上游返回错误",
}
"""五码 → 中文短标签（日志 / 探活摘要用；⛔ 不含任何凭据）。"""

#: 错误摘要保留的最大字符数（防止把整页 HTML 错误页灌进响应体与日志）
MESSAGE_LIMIT: Final[int] = 200

#: 余额 / 额度关键字（口径按任务卡：仅 balance / insufficient，大小写不敏感）
_BALANCE_PATTERN: Final[re.Pattern[str]] = re.compile(r"balance|insufficient", re.IGNORECASE)

#: ``sk-`` / ``hk-`` / ``api-`` 形态凭据的兜底脱敏（已知密钥走精确替换；这里防上游回显）
_CREDENTIAL_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"(?:sk|hk|api)[-_][A-Za-z0-9_-]{6,}", re.IGNORECASE
)


class LlmError(Exception):
    """LLM 适配层统一异常：``code`` 取自五码，``message`` 已脱敏且为中文说明。

    ⛔ 构造前必须保证 ``message`` 不含 API Key（用 :func:`sanitize_message`）。
    """

    def __init__(self, code: str, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

    def __str__(self) -> str:
        """返回中文说明（异常兜底打印时也只出这句话）。"""
        return self.message

    def to_event_data(self) -> dict[str, str]:
        """投影成 SSE ``error`` 事件 / HTTP 错误体的 ``data`` 形状。

        Returns:
            ``{"errorCode": <五码之一>, "message": <中文说明>}``（与前端
            ``errors.ts`` 的「后端顶层 errorCode → ApiErrorCode」映射表对齐）。
        """
        return {"errorCode": self.code, "message": self.message}


# ---------------------------------------------------------------------------
# 脱敏工具（API Key 红线唯一出口）
# ---------------------------------------------------------------------------


def mask_secret(secret: str) -> str:
    """把凭据压成「前 4 位 + ``****`` + 后 4 位」掩码（短串一律全遮）。

    Args:
        secret: 原始凭据（仅在进程内使用，返回值已不含完整明文）。

    Returns:
        掩码串；长度不足 10 时返回 ``****``（避免过短串被还原）。
    """
    if len(secret) < 10:
        return "****"
    return f"{secret[:4]}****{secret[-4:]}"


def _mask_credential_match(match: re.Match[str]) -> str:
    """正则替换回调：把命中片段自身遮成掩码形态。"""
    return mask_secret(match.group(0))


def sanitize_message(
    text: str | None,
    *,
    secret: str | None = None,
    limit: int = MESSAGE_LIMIT,
) -> str:
    """把任意上游文本压成**可安全对外**的一行中文/英文摘要。

    处理顺序（顺序不可换：先去凭据、后截断，否则截断可能切出半个明文）：

    1. 已知密钥精确替换为掩码（``secret`` 为空则跳过）；
    2. ``sk-`` / ``hk-`` / ``api-`` 形态凭据正则兜底替换（防上游把 Key 回显在错误体里）；
    3. 空白规整成单行（错误摘要不允许多行撑大响应体）；
    4. 超长截断（保留 ``limit`` 字符 + 省略号）。

    Args:
        text: 原始文本（上游错误体 / 异常 ``str()``），可为 None。
        secret: 本次请求使用的 API Key（已知时精确替换）。
        limit: 截断上限（字符数）。

    Returns:
        去凭据、单行、已截断的摘要；无内容时返回空串。
    """
    raw = "" if text is None else str(text)
    if secret:
        raw = raw.replace(secret, mask_secret(secret))
    raw = _CREDENTIAL_PATTERN.sub(_mask_credential_match, raw)
    collapsed = " ".join(raw.split())
    if len(collapsed) > limit:
        return f"{collapsed[:limit]}…"
    return collapsed


# ---------------------------------------------------------------------------
# 上游响应 → 五码分类
# ---------------------------------------------------------------------------


def extract_upstream_message(body_text: str | None) -> str:
    """从上游错误体里抽出人类可读摘要（**未脱敏**，调用方须经 :func:`sanitize_message`）。

    兼容三种常见形态（OpenAI-compatible 各家实现不一）：

    - ``{"error": {"message": "..."}}``（OpenAI / DeepSeek）
    - ``{"error": "..."}``
    - ``{"message": "..."}``

    解析失败或没有上述字段时退回原始文本（截断交给 :func:`sanitize_message`）。

    Args:
        body_text: 上游响应体原文。

    Returns:
        摘要文本（可能是空串）。
    """
    text = (body_text or "").strip()
    if not text:
        return ""
    try:
        parsed = json.loads(text)
    except ValueError:
        return text
    if not isinstance(parsed, Mapping):
        return text
    for key in ("error", "message"):
        value = parsed.get(key)
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, Mapping):
            inner = value.get("message")
            if isinstance(inner, str) and inner.strip():
                return inner
    return text


def is_balance_related(message: str | None) -> bool:
    """摘要是否命中余额 / 额度关键词（口径：``balance`` / ``insufficient``，忽略大小写）。"""
    return bool(message) and _BALANCE_PATTERN.search(str(message)) is not None


def classify_upstream_error(status_code: int, upstream_message: str | None = None) -> str:
    """把上游非 2xx 响应归类成五码之一（判定顺序固定，先鉴权后额度再兜底）。

    Args:
        status_code: 上游 HTTP 状态码。
        upstream_message: 上游错误摘要原文（未脱敏也可，仅用于关键词判定）。

    Returns:
        :data:`ERROR_CODE_INVALID_KEY` / :data:`ERROR_CODE_INSUFFICIENT_BALANCE` /
        :data:`ERROR_CODE_UPSTREAM_ERROR` 三者之一。
    """
    if status_code in (401, 403):
        return ERROR_CODE_INVALID_KEY
    if status_code == 402 or is_balance_related(upstream_message):
        return ERROR_CODE_INSUFFICIENT_BALANCE
    return ERROR_CODE_UPSTREAM_ERROR


def describe_upstream_error(
    code: str,
    status_code: int,
    upstream_message: str | None = None,
    *,
    secret: str | None = None,
) -> str:
    """按码生成中文说明（措辞的**唯一出口**，摘要已脱敏 + 截断）。

    Args:
        code: :func:`classify_upstream_error` 的返回值。
        status_code: 上游 HTTP 状态码（会出现在 message 里，便于用户自查）。
        upstream_message: 上游错误摘要原文。
        secret: 本次请求使用的 API Key（脱敏用）。

    Returns:
        中文说明，形如 ``上游返回 HTTP 429：Rate limit reached``。
    """
    summary = sanitize_message(upstream_message, secret=secret) or "无错误摘要"
    if code == ERROR_CODE_INVALID_KEY:
        return f"上游拒绝鉴权（HTTP {status_code}）：API Key 无效或已失效，请前往仓库管理页面检查"
    if code == ERROR_CODE_INSUFFICIENT_BALANCE:
        return f"上游提示余额 / 额度不足（HTTP {status_code}）：{summary}"
    return f"上游返回 HTTP {status_code}：{summary}"


__all__ = [
    "ERROR_CODE_INSUFFICIENT_BALANCE",
    "ERROR_CODE_INVALID_KEY",
    "ERROR_CODE_NETWORK_ERROR",
    "ERROR_CODE_NOT_CONFIGURED",
    "ERROR_CODE_UPSTREAM_ERROR",
    "LLM_ERROR_CODES",
    "LLM_ERROR_CODE_LABELS",
    "MESSAGE_LIMIT",
    "LlmError",
    "classify_upstream_error",
    "describe_upstream_error",
    "extract_upstream_message",
    "is_balance_related",
    "mask_secret",
    "sanitize_message",
]
