"""总控台执行链：意图路由（F-01-3）+ 自由对话（F-01-2；排期 D4R2 拍板 #2~#5）。

数据流（runner 只用**创建时**的档案快照，⛔ 不再读 config 的 activeProfile）：

    本地确定性规则短问；无法取证时进入意图分类（静默前置步）
      → 路由判定 :func:`resolve_route` → :data:`RouteOutcome` 三型之一
         ├ dictionary：检索链（alias 通道 + 跨库 RRF + small-to-big）或 spell_meta 列举 SQL
         │             → ``templates/console_chat.md`` → ``chat_stream``
         ├ fallback：  ⛔ 不检索 → ``templates/console_fallback.md`` → ``chat_stream``
         └ audio/npc/combat：结构化占位，⛔ 不调 LLM 正文，直接 done(stop) + 中文提示
      → thinking / token / done / error **四事件零转换透传**（done 追加 ``result``）

``done.result`` 形状（D4R2 扩展）：

- dictionary：``{"intent": "dictionary", "references": [{docId,titlePath,score,scope}, …]}``
  （保留 D4R1 四键依据；列举型分支恒为一条结构化表来源）；
- fallback：``{"intent": "fallback", "references": []}``（⛔ 不检索、不带依据）；
- audio / npc / combat：``{"intent": "<路名>", "references": [], "placeholder": true,
  "message": "<中文提示：入口指引或尚未接入说明>"}``。

失败路径**单一**（对齐 chat kind D2R3 口径）：检索 / 资产 / LLM 五码一律以**流内 error
事件**终局，⛔ 创建后拒流。**分类失败例外**：分类是静默前置步，失败即走 fallback 路
（合法路，⛔ 不是错误掩盖；见 :mod:`app.core.console.intent`）。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import aclosing, nullcontext
from dataclasses import dataclass, field
from typing import Final

from app.core import config as config_core
from app.core.console import intent as intent_core
from app.core.console import prompts, session_store
from app.core.console.direct_rules import DirectRuleAnswer, find_direct_rule_answer
from app.core.console.intent import (
    INTENT_AUDIO,
    INTENT_COMBAT,
    INTENT_DICTIONARY,
    INTENT_FALLBACK,
    INTENT_NPC,
    IntentDecision,
    SpellFilter,
)
from app.core.console.knowledge import (
    DEFAULT_TOP_K,
    EMPTY_CONTEXT_PLACEHOLDER,
    ConsoleKnowledge,
    SpellListing,
    build_console_context,
    search_console_knowledge,
    search_spell_listing,
)
from app.core.llm import ERROR_CODE_UPSTREAM_ERROR, FINISH_REASON_STOP, LlmClient, LlmStreamEvent
from app.core.dialog_timing import DialogTiming

#: 本模块 logger（session 追加失败的审计留痕；⛔ 不记提问正文）
_LOGGER = logging.getLogger(__name__)

#: 事件写出回调（core/tasks 的任务缓冲 append；``event_id`` = chat_stream 的 ``seq``）
EmitEvent = Callable[[str, Mapping[str, object], int | None], Awaitable[None]]

#: 总控台使用的页面端点键（开团页既有键；PRD F-01-4 双模式）
CONSOLE_CHAT_PAGE: Final[str] = "play"

#: 对话角色（OpenAI-compatible）
ROLE_USER: Final[str] = "user"

#: 结构化占位的三路（Day 6+ 实装：只填分支，⛔ 不动骨架）
PLACEHOLDER_INTENTS: Final[tuple[str, str, str]] = (INTENT_AUDIO, INTENT_NPC, INTENT_COMBAT)

#: 占位路的中文提示（用户在气泡里看到的内容；⛔ 不是错误）
PLACEHOLDER_MESSAGES: Final[dict[str, str]] = {
    INTENT_AUDIO: "请使用开团页右侧「音频预设区」选择场景并检索配乐，点击曲名打开播放链接。",
    INTENT_NPC: "请在开团页右侧「NPC 控制台」选择已装配人物并点击唤起。查询人物背景可以直接在总控台提问。",
    INTENT_COMBAT: "战斗轮次与状态管理暂未接入；规则查询、遭遇评估和战术分析仍可直接在总控台提问。",
}


@dataclass(frozen=True, slots=True)
class DictionaryRoute:
    """字典路：走知识库（检索链或 spell_meta 列举分支），答案带四键依据。"""

    intent: str = INTENT_DICTIONARY
    #: 检索链结果（列举分支为 ``None``）
    knowledge: ConsoleKnowledge | None = None
    #: spell_meta 列举分支结果（检索链为 ``None``）
    listing: SpellListing | None = None
    direct: DirectRuleAnswer | None = None


@dataclass(frozen=True, slots=True)
class FallbackRoute:
    """兜底路：⛔ 不检索，直接以通用跑团助手 prompt 自由对话。"""

    intent: str = INTENT_FALLBACK


@dataclass(frozen=True, slots=True)
class PlaceholderRoute:
    """结构化占位路（audio / npc / combat）：⛔ 不调 LLM 正文，直接 done 收尾。"""

    intent: str
    message: str


#: 路由判定联合（Day 6+ 实装三路时只填分支，⛔ 不动骨架与事件形状）
RouteOutcome = DictionaryRoute | FallbackRoute | PlaceholderRoute


def _template_messages(template: str, *, query: str, context: str | None) -> list[dict[str, str]]:
    """按模板渲染单条 user 消息（``context`` 为 ``None`` = 该模板无背景知识段）。"""
    values: dict[str, str] = {"query": query}
    if context is not None:
        values["context"] = context
    prompt = prompts.render_template(template, **values)
    return [{"role": ROLE_USER, "content": prompt}]


def build_console_messages(
    query: str, knowledge: ConsoleKnowledge, *, profile: str | None,
    history: Sequence[dict[str, str]] = (),
) -> list[dict[str, str]]:
    """检索链路的 LLM 消息序列（历史 + ``templates/console_chat.md`` 本轮 user）。

    检索无命中时上下文位置给**显式占位**（:data:`EMPTY_CONTEXT_PLACEHOLDER`），
    ⛔ 不留空白让模型自由发挥（不静默回退）。
    """
    context = build_console_context(knowledge, profile=profile, query=query) or EMPTY_CONTEXT_PLACEHOLDER
    return [*history, *_template_messages(prompts.TEMPLATE_CONSOLE_CHAT, query=query, context=context)]


def build_listing_messages(
    query: str, listing: SpellListing, *, history: Sequence[dict[str, str]] = ()
) -> list[dict[str, str]]:
    """spell_meta 列举分支的 LLM 消息序列（同一份 ``console_chat`` 模板 + 列举上下文）。"""
    return [*history, *_template_messages(
        prompts.TEMPLATE_CONSOLE_CHAT, query=query, context=listing.context
    )]


def build_fallback_messages(
    query: str, *, history: Sequence[dict[str, str]] = ()
) -> list[dict[str, str]]:
    """兜底路的 LLM 消息序列（``templates/console_fallback.md``，⛔ 无背景知识段）。"""
    return [*history, *_template_messages(prompts.TEMPLATE_CONSOLE_FALLBACK, query=query, context=None)]


async def resolve_route(
    decision: IntentDecision,
    *,
    query: str,
    top_k: int = DEFAULT_TOP_K,
    profile: str | None = None,
) -> RouteOutcome:
    """把意图判定落到具体路由；NPC/战斗操作必须经当前请求再确认。

    - ``audio`` / ``npc`` / ``combat`` → :class:`PlaceholderRoute`（结构化占位，⛔ 不检索）；
    - ``fallback`` → :class:`FallbackRoute`（⛔ 不检索）；
    - ``dictionary`` + ``spellFilter`` 非空 → spell_meta 列举 SQL（⛔ 跳过向量检索）；
    - ``dictionary`` → 既有检索链（alias 通道 + 跨库 RRF）。
    """
    if (decision.intent in (INTENT_NPC, INTENT_COMBAT)
            and not intent_core.requests_module_action(query, decision.intent)):
        # 人物介绍或战术问题被模型误判为操作时仍检索回答，不吞进占位分支。
        decision = IntentDecision(intent=INTENT_DICTIONARY)
    if decision.intent in PLACEHOLDER_INTENTS:
        return PlaceholderRoute(
            intent=decision.intent, message=PLACEHOLDER_MESSAGES[decision.intent]
        )
    if decision.intent == INTENT_FALLBACK:
        return FallbackRoute()
    spell_filter: SpellFilter | None = decision.spell_filter
    if spell_filter is not None:
        listing = await asyncio.to_thread(search_spell_listing, spell_filter)
        return DictionaryRoute(listing=listing)
    knowledge = await asyncio.to_thread(
        search_console_knowledge, query, profile=profile, top_k=top_k,
        **({"queries": decision.retrieval_queries} if decision.retrieval_queries else {}),
    )
    return DictionaryRoute(knowledge=knowledge)


def _done_result(outcome: RouteOutcome, *, profile: str | None) -> dict[str, object]:
    """终局 ``done.result`` 载荷（各路形状见模块 docstring）。"""
    if isinstance(outcome, PlaceholderRoute):
        return {
            "intent": outcome.intent,
            "references": [],
            "placeholder": True,
            "message": outcome.message,
        }
    if isinstance(outcome, FallbackRoute):
        return {"intent": outcome.intent, "references": []}
    if outcome.direct is not None:
        return {"intent": outcome.intent, "references": [outcome.direct.reference]}
    if outcome.listing is not None:
        # 列举分支：结构化表来源投影为单条依据（拍板 #5）。
        return {"intent": outcome.intent, "references": [outcome.listing.to_reference()]}
    assert outcome.knowledge is not None
    return {"intent": outcome.intent, "references": outcome.knowledge.references()}


@dataclass(slots=True)
class _TurnAccumulator:
    """一轮 assistant 输出的流内累积（正文 / 思维链 / 终局 result）。"""

    thinking: list[str] = field(default_factory=list)
    content: list[str] = field(default_factory=list)
    done_result: dict[str, object] | None = None
    finish_reason: str | None = None
    completed: bool = False


def _text_from_result(result: Mapping[str, object], key: str) -> str | None:
    """从 done.result 里取可选字符串字段（形状不符按 None 处理）。"""
    value = result.get(key)
    return value if isinstance(value, str) else None


def _bool_from_result(result: Mapping[str, object], key: str) -> bool:
    """从 done.result 里取布尔字段（形状不符按 False 处理）。"""
    return result.get(key) is True


def _references_from_result(result: Mapping[str, object]) -> list[Mapping[str, object]]:
    """从 done.result 里取 references 四键列表（非对象项丢弃）。"""
    raw = result.get("references")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, Mapping)]


def _persist_turn_sync(
    profile: str | None,
    query: str,
    *,
    content: str = "",
    thinking: str = "",
    references: Sequence[Mapping[str, object]] = (),
    intent: str | None = None,
    placeholder: bool = False,
    message: str | None = None,
    finish_reason: str | None = None,
    aborted: bool = False,
    retry_of: str | None = None,
) -> None:
    """同步追加一轮 session（取消清理路径也用它；失败只记日志，不改任务终局）。"""
    if profile is None:
        return
    try:
        # 复盘 D4-S5：忙检窗口与落盘之间档案可能已被删除——写前校验 meta.json
        # 仍在，⛔ 不让 append_messages 的 mkdir(parents=True) 把已删档案目录
        # 复活（会产生无 meta 的幽灵目录：列表不可见、判重却占名）。
        # 放弃持久化只留审计日志（与「失败只记日志不改终局」同口径）。
        meta_path = config_core.resolve_profile_path(
            profile, config_core.PROFILE_META_FILENAME
        )
        if not meta_path.is_file():
            _LOGGER.warning(
                "档案已不存在，放弃总控台会话持久化：profile=%s", profile
            )
            return
        turn = session_store.build_turn(
            query,
            content=content,
            thinking=thinking,
            references=references,
            intent=intent,
            placeholder=placeholder,
            message=message,
            finish_reason=finish_reason,
            aborted=aborted,
        )
        if retry_of is None:
            session_store.append_messages(profile, turn)
        else:
            session_store.replace_latest_turn(profile, retry_of, turn)
    except session_store.SessionConflictError:
        raise
    except Exception as exc:  # noqa: BLE001 - 普通问答沿用持久化失败只记日志的口径
        if retry_of is not None:
            raise session_store.SessionConflictError("新回答保存失败，已保留原回答，请重试。") from exc
        _LOGGER.warning("总控台 session 追加失败：profile=%s", profile, exc_info=True)


async def _persist_turn(
    profile: str | None,
    query: str,
    *,
    content: str = "",
    thinking: str = "",
    references: Sequence[Mapping[str, object]] = (),
    intent: str | None = None,
    placeholder: bool = False,
    message: str | None = None,
    finish_reason: str | None = None,
    retry_of: str | None = None,
    timing: DialogTiming | None = None,
) -> None:
    """在工作线程追加一轮 session（避免阻塞事件循环）。"""
    if profile is None:
        return
    with (timing.stage("persistence") if timing is not None else nullcontext()):
        await asyncio.to_thread(
            _persist_turn_sync,
            profile,
            query,
            content=content,
            thinking=thinking,
            references=references,
            intent=intent,
            placeholder=placeholder,
            message=message,
            finish_reason=finish_reason,
            retry_of=retry_of,
        )


async def _direct_stream(text: str) -> AsyncGenerator[LlmStreamEvent, None]:
    yield LlmStreamEvent.token(1, text)
    yield LlmStreamEvent.done(2, FINISH_REASON_STOP, None)


async def _stream_answer(
    events: AsyncGenerator[LlmStreamEvent, None],
    *,
    outcome: RouteOutcome,
    profile: str | None,
    emit: EmitEvent,
    accumulator: _TurnAccumulator,
) -> LlmStreamEvent | None:
    """消费 ``chat_stream``：增量事件立即转发，done 返回给调用方待 session 落盘后转发。"""
    result = _done_result(outcome, profile=profile)
    async with aclosing(events):
        async for event in events:
            if event.kind == "thinking":
                accumulator.thinking.append(event.delta)
            elif event.kind == "token":
                accumulator.content.append(event.delta)
            elif event.kind == "done":
                accumulator.done_result = result
                accumulator.finish_reason = event.finish_reason
                accumulator.completed = True
                return event
            await emit(event.event_name, event.data, event.seq)
    return None


async def run_console_chat(
    *,
    query: str,
    top_k: int = DEFAULT_TOP_K,
    profile: str | None = None,
    client: LlmClient,
    max_tokens: int | None,
    emit: EmitEvent,
    retry_of: str | None = None,
    answer_client_factory: Callable[[str], LlmClient] | None = None,
    timing: DialogTiming | None = None,
) -> None:
    """跑完一轮总控台问答：意图分类 → 路由 → （检索）→ 流式生成 → 逐事件写出。

    Args:
        query: 主持人提问（api 层已按契约校验非空 / 长度）。
        top_k: 检索条数（合并后保留条数）。
        profile: **档案快照**（D4R3 起由任务创建阶段锁定为规范名；session 落盘用它，
            ⛔ 不读当前 active_profile）。
        client: LLM 客户端（端点已按开团页配置解析；分类与正文共用）。
        max_tokens: 正文生成上限（``generation.consoleMaxTokens``；``None`` = 不限制）。
        emit: 事件写出回调（写入任务缓冲；⛔ core 层不碰 SSE 文本）。
        answer_client_factory: 任务层按分类结果选择正文思考模式；不改变分类客户端。

    Raises:
        app.core.console.knowledge.CorpusUnavailableError: 全局语料资产缺失 / 打不开 /
            法术属性表缺失（字典路；降级 fallback 与占位路不触达检索）。
        asyncio.CancelledError: 取消信号照常传播（由 core/tasks 的 runner 捕获收尾）；
            传播前追加已生成部分并标 ``finishReason="aborted"``。
    """
    accumulator = _TurnAccumulator()
    outcome: RouteOutcome | None = None
    persist_started = False
    stage = timing.stage if timing is not None else lambda _: nullcontext()
    try:
        # session 无 taskId：本轮首次写入在流结束之后；此处先取独立历史快照。
        if retry_of is not None:
            with stage("retry_validation"):
                if profile is None:
                    raise session_store.SessionConflictError("重新生成需要有效档案。")
                await asyncio.to_thread(session_store.require_latest_turn, profile, query, retry_of)
        with stage("local_rules"):
            direct = await find_direct_rule_answer(query)
        if direct is not None:
            outcome = DictionaryRoute(direct=direct)
        else:
            with stage("history"):
                history = await asyncio.to_thread(
                    session_store.load_history, profile, exclude_last_timestamp=retry_of,
                )
            with stage("classification"):
                decision = await intent_core.classify_intent(query, client=client, history=history)
            with stage("retrieval"):
                outcome = await resolve_route(decision, query=query, top_k=top_k, profile=profile)
        if timing is not None:
            timing.route = "direct_rules" if direct is not None else outcome.intent

        if isinstance(outcome, PlaceholderRoute):
            event = LlmStreamEvent.done(1, FINISH_REASON_STOP, None)
            result = _done_result(outcome, profile=profile)
            persist_started = True
            await _persist_turn(
                profile,
                query,
                content=_text_from_result(result, "message") or "",
                thinking="",
                references=_references_from_result(result),
                intent=_text_from_result(result, "intent"),
                placeholder=_bool_from_result(result, "placeholder"),
                message=_text_from_result(result, "message"),
                finish_reason=FINISH_REASON_STOP,
                retry_of=retry_of,
                timing=timing,
            )
            await emit(event.event_name, {**event.data, "result": result}, event.seq)
            return

        if direct is not None:
            events = _direct_stream(direct.text)
        else:
            with stage("prompt"):
                if isinstance(outcome, FallbackRoute):
                    messages = build_fallback_messages(query, history=history)
                elif outcome.listing is not None:
                    messages = build_listing_messages(query, outcome.listing, history=history)
                else:
                    assert outcome.knowledge is not None
                    messages = await asyncio.to_thread(
                        build_console_messages, query, outcome.knowledge, profile=profile, history=history,
                    )
            mode = intent_core.select_answer_mode(decision, query=query, history=history)
            _LOGGER.info("总控台正文模式：mode=%s", mode)
            answer_client = answer_client_factory(mode) if answer_client_factory is not None else client
            events = answer_client.chat_stream(messages, max_tokens=max_tokens)  # type: ignore[arg-type]
        with stage("answer"):
            done_event = await _stream_answer(
                events, outcome=outcome, profile=profile, emit=emit, accumulator=accumulator,
            )
        if done_event is not None and accumulator.completed and accumulator.done_result is not None:
            result = accumulator.done_result
            if not "".join(accumulator.content).strip():
                # 空正文不是成功回答；尤其不能在刷新时用它覆盖原回答。
                if retry_of is None:
                    persist_started = True
                    await _persist_turn(
                        profile, query, thinking="".join(accumulator.thinking),
                        references=_references_from_result(result),
                        intent=_text_from_result(result, "intent"),
                        finish_reason=accumulator.finish_reason,
                        timing=timing,
                    )
                reason = ("生成额度在思考阶段耗尽，未产生正文。"
                          if accumulator.finish_reason == "length"
                          else "模型结束了生成，但未返回正文。")
                await emit("error", {"errorCode": ERROR_CODE_UPSTREAM_ERROR,
                                    "message": reason + "请重试；刷新失败时已保留原回答。"}, done_event.seq)
                return
            persist_started = True
            await _persist_turn(
                profile,
                query,
                content="".join(accumulator.content),
                thinking="".join(accumulator.thinking),
                references=_references_from_result(result),
                intent=_text_from_result(result, "intent"),
                placeholder=_bool_from_result(result, "placeholder"),
                message=_text_from_result(result, "message"),
                finish_reason=accumulator.finish_reason,
                retry_of=retry_of,
                timing=timing,
            )
            await emit(done_event.event_name, {**done_event.data, "result": result}, done_event.seq)
    except session_store.SessionConflictError as exc:
        await emit("error", {"errorCode": "TASK_INVALID", "message": str(exc)}, None)
    except asyncio.CancelledError:
        # 复盘 D4-S6 申报（宁丢不重）：persist_started 在落盘 await **之前**置位，
        # 取消恰好在置位后、to_thread 执行前抵达时本路径不再补写——该轮可能丢失
        # （runner 会补 done(aborted) 终局）；⛔ 不做二次补写，避免与已在队列里
        # 的 persist 重复落盘。窗口极窄（done 已收到→落盘完成之间），取舍已拍板。
        if not persist_started and retry_of is None:
            _persist_turn_sync(
                profile,
                query,
                content="".join(accumulator.content),
                thinking="".join(accumulator.thinking),
                intent=outcome.intent if outcome is not None else None,
                finish_reason="aborted",
                aborted=True,
            )
        raise

__all__ = [
    "CONSOLE_CHAT_PAGE",
    "PLACEHOLDER_INTENTS",
    "PLACEHOLDER_MESSAGES",
    "ROLE_USER",
    "DictionaryRoute",
    "EmitEvent",
    "FallbackRoute",
    "PlaceholderRoute",
    "RouteOutcome",
    "build_console_messages",
    "build_fallback_messages",
    "build_listing_messages",
    "resolve_route",
    "run_console_chat",
]
