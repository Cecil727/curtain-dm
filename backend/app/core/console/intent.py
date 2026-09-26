"""总控台意图路由：LLM 非流式意图分类（F-01-3；D4R2 拍板 #2/#3/#4）。

分类调用是**静默前置步**：

- 不进 SSE 流、不发 ``progress`` 事件——用户可见流仍从主回答的 ``thinking`` 开始；
- 端点 = :func:`app.core.config.resolve_endpoint_config` 的 ``play`` 页（与总控台正文同一页）；
- ``max_tokens`` = :data:`INTENT_MAX_TOKENS`（2048 给足：deepseek-flash 思维链吃 token，
  D2R2 实测小值会返回零正文）；
- **失败口径**（拍板 #3）：解析失败 / intent 非法 / 不合契约 / 分类 LLM 调用失败（五码任一）
  → 一律走 ``fallback`` 路 + ``logger.warning``。兜底是**合法路**不是错误掩盖：
  ⛔ 不向用户抛错、⛔ 不重试分类、⛔ 不把用户输入回显进日志。

输出契约（单个 JSON 对象，⛔ 不带 markdown 代码块）::

    {"intent": "dictionary|audio|npc|combat|fallback",
     "spellFilter": null | {"level": int|null, "class": str|null, "school": str|null}}

``spellFilter`` 仅 ``intent=dictionary`` 时生效；其余 intent 携带时**忽略**（⛔ 不因此降级）。

⛔ 本模块不 import fastapi、无 HTTP 概念；纯解析函数 :func:`parse_intent_decision`
⛔ 不调 LLM（离线可断言）。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Final

from app.core.console import prompts
from app.core.llm import LlmClient, LlmError

#: 本模块 logger（分类降级的服务端留痕；⛔ 只记原因，不记用户输入原文）
_LOGGER = logging.getLogger(__name__)

#: 意图枚举（路由目标；PRD F-01-3 第一期 = 资源字典 + 音频 + NPC + 战斗 + 自由对话兜底）
INTENT_DICTIONARY: Final[str] = "dictionary"
INTENT_AUDIO: Final[str] = "audio"
INTENT_NPC: Final[str] = "npc"
INTENT_COMBAT: Final[str] = "combat"
INTENT_FALLBACK: Final[str] = "fallback"

#: 全部合法 intent（契约枚举单点；防漂移测试的对照表）
INTENTS: Final[tuple[str, str, str, str, str]] = (
    INTENT_DICTIONARY,
    INTENT_AUDIO,
    INTENT_NPC,
    INTENT_COMBAT,
    INTENT_FALLBACK,
)

#: 分类调用的 token 上限（拍板 #2：给足思维链空间）
INTENT_MAX_TOKENS: Final[int] = 2048

#: 对话角色（OpenAI-compatible）
ROLE_USER: Final[str] = "user"


@dataclass(frozen=True, slots=True)
class SpellFilter:
    """法术列举筛选（**仅 dictionary 路**消费；形状与分类契约的 ``spellFilter`` 同构）。"""

    level: int | None = None
    class_name: str | None = None
    school: str | None = None

    @property
    def is_empty(self) -> bool:
        """三个字段全空 = 没有筛选条件（等价于 ``spellFilter: null``）。"""
        return self.level is None and self.class_name is None and self.school is None

    def to_payload(self) -> dict[str, object]:
        """投影成分类契约的 ``spellFilter`` 形状（camelCase 键名 ``class``）。"""
        return {
            "level": self.level,
            "class": self.class_name,
            "school": self.school,
        }


@dataclass(frozen=True, slots=True)
class IntentDecision:
    """一次意图判定结果。

    Attributes:
        intent: :data:`INTENTS` 之一。
        spell_filter: 法术列举筛选（仅 dictionary 路可能非空）。
        degraded_reason: 非空 = 分类输出 / 调用失败已**归 fallback**的中文原因
            （调用方据此 ``logger.warning``；⛔ 不是给用户的报错）。
    """

    intent: str
    spell_filter: SpellFilter | None = None
    degraded_reason: str = ""

    @property
    def degraded(self) -> bool:
        """本次判定是否由失败路径降级而来。"""
        return bool(self.degraded_reason)


def _fallback(reason: str) -> IntentDecision:
    """构造降级的 fallback 判定（唯一构造点，保证 intent 与 reason 成对出现）。"""
    return IntentDecision(intent=INTENT_FALLBACK, spell_filter=None, degraded_reason=reason)


def _parse_spell_filter(raw: object) -> SpellFilter | IntentDecision:
    """解析 ``spellFilter``：合法 → :class:`SpellFilter`；非法 → 降级 fallback 判定。"""
    if raw is None:
        return SpellFilter()
    if not isinstance(raw, dict):
        return _fallback("spellFilter 形状非法（必须是对象或 null）")

    level = raw.get("level")
    if level is not None and (isinstance(level, bool) or not isinstance(level, int)):
        return _fallback("spellFilter.level 形状非法（必须是整数或 null）")

    class_name = raw.get("class")
    school = raw.get("school")
    for key, value in (("class", class_name), ("school", school)):
        if value is not None and (not isinstance(value, str) or not value.strip()):
            return _fallback(f"spellFilter.{key} 形状非法（必须是非空字符串或 null）")

    return SpellFilter(
        level=level,
        class_name=class_name.strip() if isinstance(class_name, str) else None,
        school=school.strip() if isinstance(school, str) else None,
    )


def parse_intent_decision(raw_text: str) -> IntentDecision:
    """**纯函数**：把分类 LLM 的返回文本解析成 :class:`IntentDecision`（⛔ 不调 LLM）。

    口径（拍板 #3，⛔ 一律不抛异常——失败即 fallback）：

    - 空响应 / 非 JSON / 非 JSON 对象 / ``intent`` 缺失或不在 :data:`INTENTS` → fallback；
    - ``spellFilter`` 形状非法（非对象、字段类型错、空字符串）→ fallback；
    - ``intent != dictionary`` 时携带的 ``spellFilter`` → **忽略**（⛔ 不降级）；
    - **申报的宽容点**：JSON 里多余的键一律忽略（模型可能多给说明字段；不影响路由语义，
      契约要求的两个键仍按上述规则严格校验）。
    """
    text = raw_text.strip() if isinstance(raw_text, str) else ""
    if not text:
        return _fallback("分类响应为空")
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        return _fallback(f"分类响应不是合法 JSON（{type(exc).__name__}）")
    if not isinstance(parsed, dict):
        return _fallback("分类响应不是 JSON 对象")

    intent = parsed.get("intent")
    if not isinstance(intent, str) or intent not in INTENTS:
        return _fallback("intent 缺失或不在枚举内")
    if intent != INTENT_DICTIONARY:
        return IntentDecision(intent=intent, spell_filter=None)

    parsed_filter = _parse_spell_filter(parsed.get("spellFilter"))
    if isinstance(parsed_filter, IntentDecision):
        return parsed_filter
    if parsed_filter.is_empty:
        return IntentDecision(intent=INTENT_DICTIONARY, spell_filter=None)
    return IntentDecision(intent=INTENT_DICTIONARY, spell_filter=parsed_filter)


async def classify_intent(
    query: str, *, client: LlmClient, max_tokens: int = INTENT_MAX_TOKENS
) -> IntentDecision:
    """非流式意图分类（静默前置步；失败一律归 fallback，见模块 docstring）。

    Args:
        query: 主持人输入（原样，未截断；长度已由 params 契约限制）。
        client: LLM 客户端（端点 = 开团页配置，与正文同一实例）。
        max_tokens: 分类调用上限（默认 :data:`INTENT_MAX_TOKENS`）。

    Returns:
        :class:`IntentDecision`：正常解析结果，或降级的 fallback 判定。

    Raises:
        asyncio.CancelledError: 取消信号照常传播（⛔ 不吞，由 core/tasks runner 收尾）。
    """
    prompt = prompts.render_template(prompts.TEMPLATE_INTENT_CLASSIFY, query=query)
    messages = [{"role": ROLE_USER, "content": prompt}]
    try:
        result = await client.chat(messages, max_tokens=max_tokens)  # type: ignore[arg-type]
    except LlmError as exc:
        # 五码任一：分类不可用不是用户错误，静默降级到兜底路（⛔ 不抛给用户、⛔ 不重试）
        _LOGGER.warning("意图分类调用失败（%s），本轮走 fallback 兜底路", exc.code)
        return _fallback(f"分类调用失败（{exc.code}）")

    decision = parse_intent_decision(result.content)
    if decision.degraded:
        _LOGGER.warning(
            "意图分类响应不符合契约（%s），本轮走 fallback 兜底路", decision.degraded_reason
        )
    return decision


__all__ = [
    "INTENTS",
    "INTENT_AUDIO",
    "INTENT_COMBAT",
    "INTENT_DICTIONARY",
    "INTENT_FALLBACK",
    "INTENT_MAX_TOKENS",
    "INTENT_NPC",
    "ROLE_USER",
    "IntentDecision",
    "SpellFilter",
    "classify_intent",
    "parse_intent_decision",
]