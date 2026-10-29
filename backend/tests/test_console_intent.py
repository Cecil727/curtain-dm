"""D4R2：意图路由（F-01-3）——分类契约解析 / 分类失败兜底 / 五路路由行为。

覆盖任务卡验收资产 ③ 的离线断言（合法样本 / 非法 intent / 坏 JSON / spellFilter 越权），
以及执行链三型 :data:`app.core.console.chat.RouteOutcome` 的行为（占位不调 LLM、
兜底不检索、字典列举走 spell_meta SQL）。⛔ 全程 mock，不需要真实 Key 与外网。
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

import pytest

from app.core import tasks as tasks_core
from app.core.console import chat as chat_core
from app.core.console import intent as intent_core
from app.core.llm import (
    ERROR_CODE_INVALID_KEY,
    FINISH_REASON_STOP,
    ChatResult,
    LlmError,
    LlmStreamEvent,
)
from app.db import (
    DB_KIND_GLOBAL_CORPUS,
    SpellMetaEntry,
    db_connect,
    ensure_corpus_asset_tables,
    insert_spell_meta,
    set_corpus_meta,
)

pytestmark = pytest.mark.usefixtures("data_dir")


@pytest.fixture(autouse=True)
def active_console_profile(data_dir: Any) -> None:
    """D4R3 收紧后 console_chat 创建即要求激活档案。"""
    from app.core import config as config_core

    config_core.create_profile("意图测试档案")
    config_core.set_active_profile("意图测试档案")


class _FakeIntentClient:
    """意图路由替身：``chat()`` 可返回 JSON 或抛 :class:`LlmError`；记录两类调用。"""

    def __init__(
        self,
        *,
        intent_json: str = '{"intent": "dictionary", "spellFilter": null}',
        chat_error: LlmError | None = None,
        events: Sequence[LlmStreamEvent] | None = None,
    ) -> None:
        self._intent_json = intent_json
        self._chat_error = chat_error
        self._events = list(events or [LlmStreamEvent.token(1, "合成回答"), LlmStreamEvent.done(2, FINISH_REASON_STOP, None)])
        self.chat_messages: list[list[dict[str, str]]] = []
        self.chat_max_tokens: list[int | None] = []
        self.stream_calls: list[tuple[list[dict[str, str]], int | None]] = []

    async def detect_reasoning(self) -> bool:
        return False

    async def chat(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        extra_payload: dict | None = None,
    ) -> ChatResult:
        self.chat_messages.append([dict(item) for item in messages])
        self.chat_max_tokens.append(max_tokens)
        if self._chat_error is not None:
            raise self._chat_error
        return ChatResult(
            content=self._intent_json,
            finish_reason=FINISH_REASON_STOP,
            usage=None,
            model="fake-intent",
        )

    async def chat_stream(self, messages: Sequence[dict[str, str]], **kwargs: Any) -> Any:
        self.stream_calls.append(([dict(item) for item in messages], kwargs.get("max_tokens")))
        for event in self._events:
            yield event


def _run_task(client: _FakeIntentClient, query: str = "火球术的射程") -> list[Any]:
    """创建 console_chat 任务并消费到终局。"""
    events: list[Any] = []
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: client)

    async def _body() -> None:
        snapshot = manager.create("console_chat", {"query": query})
        async for event in manager.stream_events(snapshot.task_id):
            events.append(event)

    asyncio.run(_body())
    return events


def _explode(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("该路不应触达此处")


# ---------------------------------------------------------------------------
# 分类契约解析（纯函数，离线）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "intent", ["dictionary", "audio", "npc", "combat", "fallback"]
)
def test_parse_legal_sample_for_every_intent(intent: str) -> None:
    """五个合法 intent 各归各路；非 dictionary 的 spellFilter 一律忽略。"""
    decision = intent_core.parse_intent_decision(
        '{"intent": "%s", "spellFilter": {"level": 3, "class": "法师"}}' % intent
    )

    assert decision.intent == intent
    assert not decision.degraded
    if intent == intent_core.INTENT_DICTIONARY:
        assert decision.spell_filter is not None
        assert decision.spell_filter.level == 3
        assert decision.spell_filter.class_name == "法师"
        assert decision.spell_filter.school is None
    else:
        assert decision.spell_filter is None, "非 dictionary 的 spellFilter 必须忽略（⛔ 不降级）"


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "不是 JSON",
        '[{"intent": "dictionary"}]',
        '{"intent": "查规则"}',
        '{"intent": 3}',
        "{}",
        '{"intent": "dictionary", "spellFilter": {"level": "3"}}',
        '{"intent": "dictionary", "spellFilter": {"level": true}}',
        '{"intent": "dictionary", "spellFilter": {"class": ""}}',
        '{"intent": "dictionary", "spellFilter": {"school": 7}}',
        '{"intent": "dictionary", "spellFilter": []}',
    ],
)
def test_parse_failures_all_go_fallback(raw: str) -> None:
    """空 / 坏 JSON / 非法 intent / 不合契约 → 一律 fallback + degraded 原因（⛔ 不抛异常）。"""
    decision = intent_core.parse_intent_decision(raw)

    assert decision.intent == intent_core.INTENT_FALLBACK
    assert decision.degraded and decision.degraded_reason
    assert decision.spell_filter is None


def test_parse_all_null_filter_is_treated_as_absent() -> None:
    """三字段全 null = 没有筛选 → 与 ``spellFilter: null`` 等价（走正常检索链）。"""
    decision = intent_core.parse_intent_decision(
        '{"intent": "dictionary", "spellFilter": {"level": null, "class": null, "school": null}}'
    )

    assert decision.intent == intent_core.INTENT_DICTIONARY
    assert decision.spell_filter is None
    assert not decision.degraded


def test_parse_tolerates_extra_keys() -> None:
    """申报的宽容点：多余键忽略（不影响路由语义），契约要求的键仍严格校验。"""
    decision = intent_core.parse_intent_decision(
        '{"intent": "dictionary", "spellFilter": null, "reason": "模型多给的说明"}'
    )

    assert decision.intent == intent_core.INTENT_DICTIONARY
    assert not decision.degraded


def test_intent_enum_is_single_sourced() -> None:
    """枚举单点：五个取值、唯一，占位三路是它的子集。"""
    assert intent_core.INTENTS == ("dictionary", "audio", "npc", "combat", "fallback")
    assert len(set(intent_core.INTENTS)) == 5
    assert set(chat_core.PLACEHOLDER_INTENTS) < set(intent_core.INTENTS)
    assert set(chat_core.PLACEHOLDER_MESSAGES) == set(chat_core.PLACEHOLDER_INTENTS)
    assert "音频预设区" in chat_core.PLACEHOLDER_MESSAGES["audio"]
    assert "NPC 控制台" in chat_core.PLACEHOLDER_MESSAGES["npc"]
    assert "暂未接入" in chat_core.PLACEHOLDER_MESSAGES["combat"]


# ---------------------------------------------------------------------------
# 分类调用（静默前置步）
# ---------------------------------------------------------------------------


def test_classify_intent_calls_chat_with_full_token_budget() -> None:
    """分类走 ``chat()``（非流式），max_tokens 给足 2048（拍板 #2）。"""
    client = _FakeIntentClient()
    decision = asyncio.run(intent_core.classify_intent("火球术的射程", client=client))  # type: ignore[arg-type]

    assert decision.intent == intent_core.INTENT_DICTIONARY
    assert client.chat_max_tokens == [intent_core.INTENT_MAX_TOKENS]
    assert client.chat_messages[0][0]["role"] == "user"
    assert "火球术的射程" in client.chat_messages[0][0]["content"]
    assert "{query}" not in client.chat_messages[0][0]["content"]


def test_classify_intent_llm_failure_degrades_to_fallback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """分类 LLM 五码失败 → 归 fallback + logger.warning（⛔ 不抛给用户、⛔ 不重试）。"""
    client = _FakeIntentClient(chat_error=LlmError(ERROR_CODE_INVALID_KEY, "上游拒绝鉴权"))

    with caplog.at_level("WARNING"):
        decision = asyncio.run(intent_core.classify_intent("火球术", client=client))  # type: ignore[arg-type]

    assert decision.intent == intent_core.INTENT_FALLBACK
    assert ERROR_CODE_INVALID_KEY in decision.degraded_reason
    assert any("意图分类调用失败" in record.getMessage() for record in caplog.records)


def test_classify_intent_bad_json_degrades_to_fallback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """分类正文不符合契约 → 归 fallback + logger.warning。"""
    client = _FakeIntentClient(intent_json="我觉得这是查规则")

    with caplog.at_level("WARNING"):
        decision = asyncio.run(intent_core.classify_intent("火球术", client=client))  # type: ignore[arg-type]

    assert decision.intent == intent_core.INTENT_FALLBACK
    assert any("不符合契约" in record.getMessage() for record in caplog.records)


# ---------------------------------------------------------------------------
# 路由行为（三型 RouteOutcome）
# ---------------------------------------------------------------------------


def test_resolve_route_shapes() -> None:
    """三型判定的路由映射：占位 / 兜底 / 字典（含列举分支）。"""
    placeholder = asyncio.run(
        chat_core.resolve_route(
            intent_core.IntentDecision(intent=intent_core.INTENT_AUDIO), query="放点音乐"
        )
    )
    fallback = asyncio.run(
        chat_core.resolve_route(
            intent_core.IntentDecision(intent=intent_core.INTENT_FALLBACK), query="今天天气"
        )
    )

    assert isinstance(placeholder, chat_core.PlaceholderRoute)
    assert isinstance(fallback, chat_core.FallbackRoute)


@pytest.mark.parametrize("intent_name,query", [
    ("audio", "放点战斗音乐"),
    ("npc", "请打开NPC控制台"),
    ("combat", "开始战斗并掷先攻"),
])
def test_placeholder_route_emits_only_done(
    intent_name: str, query: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """占位三路：⛔ 不调 LLM 正文、⛔ 不检索，直接 done(stop) + 中文提示。"""
    monkeypatch.setattr(chat_core, "search_console_knowledge", _explode)
    monkeypatch.setattr(chat_core, "search_spell_listing", _explode)
    client = _FakeIntentClient(intent_json='{"intent": "%s", "spellFilter": null}' % intent_name)

    events = _run_task(client, query=query)

    assert [event.event for event in events] == ["done"]
    assert events[0].data == {
        "finishReason": FINISH_REASON_STOP,
        "usage": None,
        "result": {
            "intent": intent_name,
            "references": [],
            "placeholder": True,
            "message": chat_core.PLACEHOLDER_MESSAGES[intent_name],
        },
    }
    assert client.stream_calls == [], "占位路不得调 LLM 正文"


def test_fallback_route_streams_without_context(monkeypatch: pytest.MonkeyPatch) -> None:
    """兜底路：不检索；模板无背景知识段；done.result = {intent, references: []}。"""
    monkeypatch.setattr(chat_core, "search_console_knowledge", _explode)
    monkeypatch.setattr(chat_core, "search_spell_listing", _explode)
    client = _FakeIntentClient(intent_json='{"intent": "fallback", "spellFilter": null}')

    events = _run_task(client, query="今天天气怎么样")

    assert [event.event for event in events] == ["token", "done"]
    assert events[-1].data["result"] == {"intent": "fallback", "references": []}
    prompt = client.stream_calls[0][0][0]["content"]
    assert "[背景知识]" not in prompt
    assert "今天天气怎么样" in prompt


def test_dictionary_listing_route_skips_vector_search(monkeypatch: pytest.MonkeyPatch) -> None:
    """dictionary + spellFilter → spell_meta 一条 SQL；⛔ 不走检索链；references 恰一条。"""
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        ensure_corpus_asset_tables(conn)
        set_corpus_meta(conn, {"corpus_version": "synth-intent-v1"})
        insert_spell_meta(
            conn,
            [
                SpellMetaEntry(
                    zh_name="火球术",
                    en_name="Fireball",
                    level="三环",
                    school="塑能",
                    classes="术 法",
                    casting_time="动作",
                    component_verbal=True,
                    component_somatic=True,
                    component_material=True,
                    ritual=False,
                    concentration=False,
                    source_book="PHB24",
                    target_rel_path=None,
                    anchor=None,
                    source_rel_path="速查/法术速查/5E万法大全.html",
                )
            ],
        )
    monkeypatch.setattr(chat_core, "search_console_knowledge", _explode)
    client = _FakeIntentClient(
        intent_json='{"intent": "dictionary", "spellFilter": {"level": 3, "class": "法师"}}'
    )

    events = _run_task(client, query="法师三环有哪些法术")

    assert [event.event for event in events] == ["token", "done"]
    assert events[-1].data["result"] == {
        "intent": "dictionary",
        "references": [{
            "docId": "spell_meta",
            "titlePath": "《5E万法大全》法术属性表（筛选条件：环阶=三环、职业=法师）",
            "score": 1.0,
            "scope": "global",
        }],
    }
    prompt = client.stream_calls[0][0][0]["content"]
    assert "[背景知识]" in prompt
    assert "火球术（Fireball）" in prompt
    assert "环阶=三环、职业=法师" in prompt


def test_classification_failure_yields_fallback_not_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """分类失败 = 合法兜底路（⛔ 不是错误掩盖：不发 error 事件、任务 completed）。"""
    monkeypatch.setattr(chat_core, "search_console_knowledge", _explode)
    monkeypatch.setattr(chat_core, "search_spell_listing", _explode)
    client = _FakeIntentClient(chat_error=LlmError(ERROR_CODE_INVALID_KEY, "上游拒绝鉴权"))
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: client)
    events: list[Any] = []

    async def _body() -> str:
        snapshot = manager.create("console_chat", {"query": "火球术的射程"})
        async for event in manager.stream_events(snapshot.task_id):
            events.append(event)
        return snapshot.task_id

    task_id = asyncio.run(_body())

    assert [event.event for event in events] == ["token", "done"]
    assert events[-1].data["result"] == {"intent": "fallback", "references": []}
    assert manager.get(task_id).status == "completed"
    assert len(client.stream_calls) == 1, "分类失败只降级到兜底路，正文流仍照常跑一次"
