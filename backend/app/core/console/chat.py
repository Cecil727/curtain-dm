"""总控台自由对话执行链（F-01-2；排期 D4R1 拍板 #5）。

数据流（runner 只用**创建时**的档案快照，⛔ 不再读 config 的 activeProfile）：

    检索（global 恒查 + 有档案且模组库存在时并查 module）
      → 跨库 RRF 合并 Top-8 → small-to-big 上下文
      → ``templates/console_chat.md`` 填 prompt
      → ``chat_stream``（端点 = 开团页既有 page 键；max_tokens = generation.consoleMaxTokens）
      → thinking / token / done / error **四事件零转换透传**（done 追加 ``result.references``）

失败路径**单一**（对齐 chat kind D2R3 口径）：检索 / 资产 / LLM 五码一律以**流内 error
事件**终局，⛔ 创建后拒流、⛔ 不抛给 api 层另立一条错误链。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Final

from app.core.console import prompts
from app.core.console.knowledge import (
    DEFAULT_TOP_K,
    EMPTY_CONTEXT_PLACEHOLDER,
    ConsoleKnowledge,
    build_console_context,
    search_console_knowledge,
)
from app.core.llm import LlmClient

#: 事件写出回调（core/tasks 的任务缓冲 append；``event_id`` = chat_stream 的 ``seq``）
EmitEvent = Callable[[str, Mapping[str, object], int | None], Awaitable[None]]

#: 总控台使用的页面端点键（开团页既有键；PRD F-01-4 双模式）
CONSOLE_CHAT_PAGE: Final[str] = "play"

#: 对话角色（OpenAI-compatible）
ROLE_USER: Final[str] = "user"


def build_console_messages(
    query: str, knowledge: ConsoleKnowledge, *, profile: str | None
) -> list[dict[str, str]]:
    """组装 LLM 消息序列（单条 user：模板渲染后的完整 prompt）。

    检索无命中时上下文位置给**显式占位**（:data:`EMPTY_CONTEXT_PLACEHOLDER`），
    ⛔ 不留空白让模型自由发挥（不静默回退）。
    """
    context = build_console_context(knowledge, profile=profile) or EMPTY_CONTEXT_PLACEHOLDER
    prompt = prompts.render_template(
        prompts.TEMPLATE_CONSOLE_CHAT, context=context, query=query
    )
    return [{"role": ROLE_USER, "content": prompt}]


async def run_console_chat(
    *,
    query: str,
    top_k: int = DEFAULT_TOP_K,
    profile: str | None = None,
    client: LlmClient,
    max_tokens: int | None,
    emit: EmitEvent,
) -> None:
    """跑完一轮总控台问答：检索 → 组装 → 流式生成 → 逐事件写出。

    Args:
        query: 主持人提问（api 层已按契约校验非空 / 长度）。
        top_k: 检索条数（合并后保留条数）。
        profile: **档案快照**（``None`` = 无档案 → 只查全局库）。
        client: LLM 客户端（端点已按开团页配置解析）。
        max_tokens: 生成上限（``generation.consoleMaxTokens``；``None`` = 不限制）。
        emit: 事件写出回调（写入任务缓冲；⛔ core 层不碰 SSE 文本）。

    Raises:
        app.core.console.knowledge.CorpusUnavailableError: 全局语料资产缺失 / 打不开。
        asyncio.CancelledError: 取消信号照常传播（由 core/tasks 的 runner 捕获收尾）。
    """
    knowledge = await asyncio.to_thread(
        search_console_knowledge, query, profile=profile, top_k=top_k
    )
    messages: Sequence[dict[str, str]] = build_console_messages(
        query, knowledge, profile=profile
    )
    references = knowledge.references()
    async for event in client.chat_stream(messages, max_tokens=max_tokens):  # type: ignore[arg-type]
        data: Mapping[str, object] = event.data
        if event.kind == "done":
            # 唯一增补：终局 done 带知识库依据（拍板 #5）；thinking / token / error 零转换
            data = {**data, "result": {"references": references}}
        await emit(event.event_name, data, event.seq)


__all__ = [
    "CONSOLE_CHAT_PAGE",
    "EmitEvent",
    "ROLE_USER",
    "build_console_messages",
    "run_console_chat",
]