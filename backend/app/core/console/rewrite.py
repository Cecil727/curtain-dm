"""叙事化重写（F-02-1；排期 D4R1 拍板 #6）：检索无关的**单次同步**改写。

契约：

- 入参 ``{text: 非空 ≤8000 字, hint?: str}``；出参 ``{narrative, dmReminder}``；
- ``narrative`` = 可念给玩家的叙事化文本（数值叙事化，规则语义不变；精确值全部在 dmReminder）——D7R0.5 拍板②；
- ``dmReminder`` = 主持人视角提醒；⛔ 不回显原文；
- 提示词来自 ``templates/dict_rewrite.md``（⛔ 长 prompt 不散落在 .py 内）；
- 模型必须严格输出 JSON —— 解析失败 = 显式 :class:`RewriteFormatError`
  （api 层映射 LLM_UPSTREAM_ERROR，⛔ 不猜、⛔ 不静默把整段文本当 narrative）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Final

from app.core.console import prompts

#: 模型输出里可能包裹的 markdown 代码栅栏
_FENCE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^\s*```[A-Za-z0-9_-]*\s*|\s*```\s*$", re.MULTILINE
)

#: narrative / dmReminder 为空时的占位提示（⛔ 不静默产出空字段）
_EMPTY_HINT: Final[str] = "（模型未给出内容）"


class RewriteFormatError(Exception):
    """模型输出不符合 ``{narrative, dmReminder}`` JSON 契约。"""


@dataclass(frozen=True, slots=True)
class RewriteResult:
    """叙事化重写结果（api 层投影成 camelCase 响应）。"""

    narrative: str
    dm_reminder: str


def build_rewrite_messages(text: str, hint: str | None) -> list[dict[str, str]]:
    """组装单条 user 消息（模板渲染；``hint`` 省略时给显式占位）。"""
    prompt = prompts.render_template(
        prompts.TEMPLATE_DICT_REWRITE,
        text=text,
        hint=(hint.strip() if hint and hint.strip() else "（无）"),
    )
    return [{"role": "user", "content": prompt}]


def _strip_fences(content: str) -> str:
    """去掉可能的 ```json 代码栅栏，并截取第一个 JSON 对象。"""
    stripped = _FENCE_PATTERN.sub("", content).strip()
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start == -1 or end == -1 or end < start:
        return stripped
    return stripped[start : end + 1]


def parse_rewrite_answer(content: str) -> RewriteResult:
    """严格解析模型回答；失败即 :class:`RewriteFormatError`（⛔ 不静默回退）。

    Raises:
        RewriteFormatError: 非 JSON / 顶层不是对象 / 两个字段缺失或非字符串。
    """
    if not isinstance(content, str) or not content.strip():
        raise RewriteFormatError("上游返回空内容，无法解析叙事化结果")
    candidate = _strip_fences(content)
    try:
        parsed = json.loads(candidate)
    except ValueError as exc:
        raise RewriteFormatError(
            "上游返回不是合法 JSON（叙事化重写要求严格 {narrative, dmReminder} 形状）"
        ) from exc
    if not isinstance(parsed, dict):
        raise RewriteFormatError("上游返回的 JSON 顶层不是对象")
    narrative = parsed.get("narrative")
    reminder = parsed.get("dmReminder")
    if not isinstance(narrative, str) or not isinstance(reminder, str):
        raise RewriteFormatError("上游返回缺少 narrative / dmReminder 字符串字段")
    if not narrative.strip() or not reminder.strip():
        raise RewriteFormatError(f"上游返回的 narrative / dmReminder 为空：{_EMPTY_HINT}")
    return RewriteResult(narrative=narrative.strip(), dm_reminder=reminder.strip())


__all__ = [
    "RewriteFormatError",
    "RewriteResult",
    "build_rewrite_messages",
    "parse_rewrite_answer",
]