"""总控台意图路由：LLM 非流式意图分类（F-01-3；D4R2 拍板 #2/#3/#4）。

分类调用是**静默前置步**：

- 不进 SSE 流、不发 ``progress`` 事件——用户可见流仍从主回答的 ``thinking`` 开始；
- 端点 = :func:`app.core.config.resolve_endpoint_config` 的 ``play`` 页（与总控台正文同一页）；
- ``max_tokens`` = :data:`INTENT_MAX_TOKENS`（2048，保留 JSON 检索计划空间）；
- 官方端点通过任务层显式关闭本阶段思考；同一次分类返回正文 answerMode；
- **失败口径**（拍板 #3）：解析失败 / intent 非法 / 不合契约 / 分类 LLM 调用失败（五码任一）
  → 一律走 ``fallback`` 路 + ``logger.warning``。兜底是**合法路**不是错误掩盖：
  ⛔ 不向用户抛错、⛔ 不重试分类、⛔ 不把用户输入回显进日志。

输出契约（单个 JSON 对象，⛔ 不带 markdown 代码块）::

    {"intent": "dictionary|audio|npc|combat|fallback",
     "spellFilter": null | {"level": int|null, "class": str|null, "school": str|null},
     "retrievalQueries": ["自足的子问题", ...], "answerMode": "lookup|analysis"}

``spellFilter`` 仅 ``intent=dictionary`` 时生效；其余 intent 携带时**忽略**（⛔ 不因此降级）。

⛔ 本模块不 import fastapi、无 HTTP 概念；纯解析函数 :func:`parse_intent_decision`
⛔ 不调 LLM（离线可断言）。
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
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

#: 分类 JSON 与检索计划的 token 上限；关闭思考后仍保留既有容量。
INTENT_MAX_TOKENS: Final[int] = 2048

ANSWER_MODE_LOOKUP: Final[str] = "lookup"
ANSWER_MODE_ANALYSIS: Final[str] = "analysis"

#: 与意图分类共用一次调用的检索计划上限；原问题另行保留。
MAX_RETRIEVAL_QUERIES: Final[int] = 6
MAX_RETRIEVAL_QUERY_CHARS: Final[int] = 160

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
        retrieval_queries: 有界检索子问题（仅 dictionary 路消费；原问题始终保留）。
    """

    intent: str
    spell_filter: SpellFilter | None = None
    degraded_reason: str = ""
    retrieval_queries: tuple[str, ...] = ()
    answer_mode: str = ANSWER_MODE_ANALYSIS

    @property
    def degraded(self) -> bool:
        """本次判定是否由失败路径降级而来。"""
        return bool(self.degraded_reason)


def _fallback(reason: str) -> IntentDecision:
    """构造降级的 fallback 判定（唯一构造点，保证 intent 与 reason 成对出现）。"""
    return IntentDecision(intent=INTENT_FALLBACK, spell_filter=None, degraded_reason=reason)


def select_answer_mode(
    decision: IntentDecision, *, query: str, history: Sequence[dict[str, str]] = (),
) -> str:
    """可选字段缺失/非法、分类失败、分析需求及含糊追问均保守保留思考。"""
    if decision.degraded or decision.answer_mode != ANSWER_MODE_LOOKUP:
        return ANSWER_MODE_ANALYSIS
    if re.search(r"比较|对比|区别|优劣|组合|搭配|战术|策略|胜率|概率|计算|推导|评估|风险|难度|打得过|团灭|避免|建议|判断|权衡|为什么|如何|怎么", query, re.I):
        return ANSWER_MODE_ANALYSIS
    if history and re.search(r"他们|她们|它们|那|这|他|她|它|再|继续|前面|刚才|上述|上面", query):
        return ANSWER_MODE_ANALYSIS
    return ANSWER_MODE_LOOKUP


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


def parse_retrieval_queries(raw: object) -> tuple[str, ...]:
    """规划字段是可选增强；非法项丢弃，不让坏计划把合法查规降成闲聊。"""
    if not isinstance(raw, list):
        return ()
    queries: dict[str, str] = {}
    for value in raw:
        if not isinstance(value, str):
            continue
        query = value.strip()
        if not query or len(query) > MAX_RETRIEVAL_QUERY_CHARS:
            continue
        queries.setdefault(query.casefold(), query)
        if len(queries) == MAX_RETRIEVAL_QUERIES:
            break
    return tuple(queries.values())


def requests_module_action(query: str, intent: str) -> bool:
    """操作意图必须有当前输入的明确请求，不能从历史或人物名推断。"""
    text = query.strip()
    text = re.sub(r'"[^"\n]*"|“[^”\n]*”|「[^」\n]*」|『[^』\n]*』', '', text)
    text = re.sub(r"^(?:(?:请你|请|麻烦你|麻烦|帮我|现在|先|我想要|我想|我要|能不能帮我)\s*)+", "", text)
    if intent == INTENT_NPC:
        # “他和谁对话过”“打开 NPC 窗口的方法”均不是当前的操作命令。
        if re.search(r"是谁|是什么|怎么|如何|为什么|的方法|的技巧|是否|能否", text):
            return False
        return bool(
            re.match(r"^(?:打开|唤起|启动|进入|切换到).{0,70}(?:NPC|人物|角色|对话|聊天|窗口|控制台|面板)", text, re.I)
            or re.match(r"^(?:扮演|模拟扮演).{1,70}", text)
            or re.fullmatch(r"(?:让我)?(?:和|跟|与).{1,60}(?:对话|聊天|交谈|说话)(?:吧|一下|好吗|可以吗|[。！!？?\s])*", text)
        )
    if intent == INTENT_COMBAT:
        if re.search(r"怎么|如何|为什么|是否|能否|打得过|难度|优劣|注意什么|要注意", text):
            return False
        return bool(re.match(r"^(?:开战|开打|(?:开始|进入|启动|开启|结束|停止|记录|追踪|更新|投掷|掷).{0,60}(?:战斗|先攻|HP|生命值|回合))", text, re.I))
    return True


def parse_intent_decision(raw_text: str) -> IntentDecision:
    """**纯函数**：把分类 LLM 的返回文本解析成 :class:`IntentDecision`（⛔ 不调 LLM）。

    口径（拍板 #3，⛔ 一律不抛异常——失败即 fallback）：

    - 空响应 / 非 JSON / 非 JSON 对象 / ``intent`` 缺失或不在 :data:`INTENTS` → fallback；
    - ``spellFilter`` 形状非法（非对象、字段类型错、空字符串）→ fallback；
    - ``intent != dictionary`` 时携带的 ``spellFilter`` → **忽略**（⛔ 不降级）；
    - **申报的宽容点**：JSON 里多余的键一律忽略（模型可能多给说明字段；不影响路由语义，
      路由与筛选仍按上述规则严格校验）；可选规划字段非法项忽略。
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
    mode = (ANSWER_MODE_LOOKUP if parsed.get("answerMode") == ANSWER_MODE_LOOKUP
            else ANSWER_MODE_ANALYSIS)
    if intent != INTENT_DICTIONARY:
        return IntentDecision(intent=intent, spell_filter=None, answer_mode=mode)

    parsed_filter = _parse_spell_filter(parsed.get("spellFilter"))
    if isinstance(parsed_filter, IntentDecision):
        return parsed_filter
    if parsed_filter.is_empty:
        return IntentDecision(intent=INTENT_DICTIONARY,
                              retrieval_queries=parse_retrieval_queries(parsed.get("retrievalQueries")),
                              answer_mode=mode)
    return IntentDecision(intent=INTENT_DICTIONARY, spell_filter=parsed_filter,
                          retrieval_queries=parse_retrieval_queries(parsed.get("retrievalQueries")),
                          answer_mode=mode)


async def classify_intent(
    query: str, *, client: LlmClient, max_tokens: int = INTENT_MAX_TOKENS,
    history: Sequence[dict[str, str]] = (),
) -> IntentDecision:
    """非流式意图分类（静默前置步；失败一律归 fallback，见模块 docstring）。

    Args:
        query: 主持人输入（原样，未截断；长度已由 params 契约限制）。
        client: LLM 客户端（端点 = 开团页配置，与正文同一实例）。
        max_tokens: 分类调用上限（默认 :data:`INTENT_MAX_TOKENS`）。
        history: 当前档案按既有 6 轮 / 6000 字预算加载的对话快照。

    Returns:
        :class:`IntentDecision`：正常解析结果，或降级的 fallback 判定。

    Raises:
        asyncio.CancelledError: 取消信号照常传播（⛔ 不吞，由 core/tasks runner 收尾）。
    """
    prompt = prompts.render_template(prompts.TEMPLATE_INTENT_CLASSIFY, query=query)
    messages = [*history, {"role": ROLE_USER, "content": prompt}]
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
    "parse_retrieval_queries",
    "requests_module_action",
    "MAX_RETRIEVAL_QUERIES",
    "MAX_RETRIEVAL_QUERY_CHARS",
    "ANSWER_MODE_LOOKUP",
    "ANSWER_MODE_ANALYSIS",
    "select_answer_mode",
]
