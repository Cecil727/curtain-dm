"""D4R1/D4R2：``console_chat`` 任务 kind（拍板 #5 + D4R2 意图路由）——事件序列 / 依据 /
档案快照 / 失败路径。全部 LLM 调用为 mock（⛔ 本轮不需要真实 Key）；检索用 hermetic 合成库。

D4R2 适配点：执行链新增**静默前置步**意图分类（``client.chat()``，不进 SSE 流）——
替身客户端因此同时实现 ``chat()``（返回分类 JSON）与 ``chat_stream()``（正文流），
并把两类调用分别记为 ``chat_calls`` / ``calls``；行为断言序列（thinking→token→done、
references 四键、done.result 形状）⛔ 不弱化。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Sequence
from typing import Any

import pytest

from app.core import config as config_core
from app.core import tasks as tasks_core
from app.core.console import entities, knowledge, session_store
from app.core.console.entities import doc_id_for_rel_path
from app.core.llm import (
    ERROR_CODE_INVALID_KEY,
    FINISH_REASON_STOP,
    ChatResult,
    LlmStreamEvent,
    TokenUsage,
)
from app.core.rag import retrieval
from app.core.rag.store import DocumentInput, _ensure_tables, register_documents
from app.db import (
    DB_KIND_GLOBAL_CORPUS, DB_KIND_MODULE_KB, SpellMetaEntry, db_connect,
    ensure_corpus_asset_tables, insert_spell_meta, set_corpus_meta,
)

pytestmark = pytest.mark.usefixtures("data_dir")


@pytest.fixture(autouse=True)
def active_console_profile(data_dir: Any) -> None:
    """D4R3 收紧后 console_chat 创建即要求激活档案。"""
    config_core.create_profile("总控测试档案")
    config_core.set_active_profile("总控测试档案")

#: 分类替身的默认返回（意图 = 字典路，无 spellFilter）
DICTIONARY_JSON = '{"intent": "dictionary", "spellFilter": null}'


class _FakeStreamClient:
    """最小 LLM 替身：``chat()`` 返回分类 JSON，``chat_stream()`` 产给定事件序列。"""

    def __init__(
        self,
        events: Sequence[LlmStreamEvent],
        *,
        intent_json: str = DICTIONARY_JSON,
    ) -> None:
        self._events = list(events)
        self._intent_json = intent_json
        self.calls: list[tuple[list[dict[str, str]], int | None]] = []
        self.chat_calls: list[int | None] = []
        self.extras: list[dict | None] = []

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
        self.chat_calls.append(max_tokens)
        return ChatResult(
            content=self._intent_json,
            finish_reason=FINISH_REASON_STOP,
            usage=None,
            model="fake-intent",
        )

    async def chat_stream(
        self,
        messages: Sequence[dict[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        extra_payload: dict | None = None,
    ) -> Any:
        self.calls.append(([dict(item) for item in messages], max_tokens))
        self.extras.append(extra_payload)
        for event in self._events:
            yield event


def _global_docs() -> list[DocumentInput]:
    return [
        DocumentInput(
            doc_id="global-fireball",
            text="\u706b\u7403\u672f\uff1a\u4e09\u73af\u5851\u80fd\u7cfb\u6cd5\u672f\uff0c\u5c04\u7a0b 150 \u5c3a\uff0c"
            "20 \u5c3a\u534a\u5f84\u7206\u70b8\u9020\u6210 8d6 \u706b\u7130\u4f24\u5bb3\u3002",
            title_path="\u73a9\u5bb6\u624b\u518c > \u6cd5\u672f\u8be6\u8ff0 > \u706b\u7403\u672f",
        )
    ]


def _run(manager: tasks_core.TaskManager, params: dict[str, object]) -> tuple[Any, list[Any]]:
    """创建 console_chat 任务并消费到终局（同步包装，无真实网络）。"""
    events: list[Any] = []

    async def _body() -> Any:
        snapshot = manager.create("console_chat", params)
        async for event in manager.stream_events(snapshot.task_id):
            events.append(event)
        return snapshot

    snapshot = asyncio.run(_body())
    return snapshot, events


def test_console_chat_event_sequence_and_references(data_dir: Any, embedding_model: None) -> None:
    """典型流序 thinking \u2192 token \u2192 done；done.result 带 intent 与知识库依据。"""
    register_documents(_global_docs(), db_kind=DB_KIND_GLOBAL_CORPUS)
    fake = _FakeStreamClient(
        [
            LlmStreamEvent.thinking(1, "\u6b63\u5728\u68c0\u7d22\u706b\u7403\u672f\u2026"),
            LlmStreamEvent.token(2, "\u706b\u7403\u672f\u5c04\u7a0b 150 \u5c3a"),
            LlmStreamEvent.done(3, FINISH_REASON_STOP, TokenUsage(12, 8)),
        ]
    )
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: fake)

    _, events = _run(manager, {"query": "\u706b\u7403\u672f\u7684\u5c04\u7a0b"})

    # 分类是静默前置步：⛔ 不进 SSE 流（事件序列与 D4R1 完全一致）
    assert [event.event for event in events] == ["thinking", "token", "done"]
    assert [event.id for event in events] == [1, 2, 3]
    done = events[-1].data
    assert done["finishReason"] == FINISH_REASON_STOP
    assert done["usage"] == {"promptTokens": 12, "completionTokens": 8}
    assert done["result"]["intent"] == "dictionary"
    references = done["result"]["references"]
    assert references and references[0]["scope"] == "global"
    assert set(references[0]) == {"docId", "titlePath", "score", "scope"}

    prompt, max_tokens = fake.calls[0]
    assert max_tokens == config_core.DEFAULT_CONSOLE_MAX_TOKENS
    assert "[背景知识]" in prompt[0]["content"]
    assert "\u706b\u7403\u672f" in prompt[0]["content"]
    # 分类调用：给足 token（deepseek-flash 思维链吃 token，D2R2 实测）
    assert fake.chat_calls == [2048]


def test_console_chat_profile_snapshot_hits_module_library(
    data_dir: Any, embedding_model: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """档案快照语义：创建时读一次 activeProfile；之后切档案不影响本任务检索范围。"""
    register_documents(_global_docs(), db_kind=DB_KIND_GLOBAL_CORPUS)
    profile_a = "\u603b\u63a7\u6863\u6848\u7532"
    profile_b = "\u603b\u63a7\u6863\u6848\u4e59"
    config_core.create_profile(profile_a)
    config_core.create_profile(profile_b)
    config_core.set_active_profile(profile_a)
    register_documents(
        [
            DocumentInput(
                doc_id="module-orchid",
                text="\u7d2b\u6676\u82b1\uff1a\u672c\u6a21\u7ec4\u7279\u6709\uff0c\u53ea\u5728\u5e7d\u6697\u5ce1\u8c37\u751f\u957f\u3002",
                title_path="\u7d2b\u6676\u82b1\u4e4b\u8c1c > \u7d2b\u6676\u82b1",
            )
        ],
        db_kind=DB_KIND_MODULE_KB,
        profile=profile_a,
    )
    queries: list[str] = []
    embed = retrieval.embed_query

    def count_embedding(query: str) -> list[float]:
        queries.append(query)
        return embed(query)

    monkeypatch.setattr(retrieval, "embed_query", count_embedding)
    fake = _FakeStreamClient([LlmStreamEvent.token(1, "合成回答"), LlmStreamEvent.done(2, FINISH_REASON_STOP, None)])
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: fake)

    snapshot, events = _run(manager, {"query": "\u7d2b\u6676\u82b1", "topK": 5})

    # 任务创建之后切换档案（模拟中途切团）
    config_core.set_active_profile(profile_b)

    record = manager.require(snapshot.task_id)
    assert record.params.profile == profile_a, "runner 必须只用创建时的档案快照"
    references = events[-1].data["result"]["references"]
    assert {item["scope"] for item in references} == {"global", "module"}
    assert any(item["docId"] == "module-orchid" for item in references)
    assert queries == ["紫晶花"]
    config_core.set_active_profile(profile_a)
    _run(manager, {"query": "紫晶花", "topK": 5})
    assert queries == ["紫晶花", "紫晶花"]


@pytest.fixture
def versioned_spell_assets():
    version = "synthetic-two-editions"
    doc_ids = {}
    with db_connect(DB_KIND_GLOBAL_CORPUS) as conn:
        _ensure_tables(conn)
        ensure_corpus_asset_tables(conn)
        set_corpus_meta(conn, {"corpus_version": version})
        for edition, book, distance in (("2014", "玩家手册", "120\n尺"), ("2024", "玩家手册2024", "150尺")):
            path = f"{book}/法术详述/3环.htm"
            doc_id = doc_ids[edition] = doc_id_for_rel_path(version, path)
            insert_spell_meta(conn, [SpellMetaEntry(
                zh_name="火球术", en_name="Fireball", level="三环", school="塑能", classes="术 法",
                casting_time="动作", component_verbal=True, component_somatic=True,
                component_material=True, ritual=False, concentration=False, source_book=f"PHB{edition[2:]}",
                target_rel_path=path, anchor="Fireball", source_rel_path="synthetic.html",
            )])
            conn.execute(
                "INSERT INTO chunks (doc_id, ordinal, content, meta, created_at) VALUES (?,0,?,?,0)",
                (doc_id, f"火球术｜Fireball\n施法距离：{distance}\n法术成分：V、S、M",
                 json.dumps({"heading_path": f"{book} > 法术详述 > 3环 > 火球术｜Fireball"})),
            )
    return doc_ids


@pytest.mark.parametrize(("query", "answer", "source"), [
    ("2014版火球术的射程是多少？", "120尺", "2014"),
    ("2024版火球术的射程是多少？", "150尺", "2024"),
    ("列出2024版玩家手册的法师三环塑能法术", "共 1 条", "spell_meta"),
])
def test_direct_edition_rules_stream_and_persist(query, answer, source, versioned_spell_assets, caplog):
    fake = _FakeStreamClient([])
    manager = tasks_core.TaskManager(chat_client_factory=lambda *_: fake)
    with caplog.at_level(logging.INFO, logger="uvicorn.error.app.core.dialog_timing"):
        _, events = _run(manager, {"query": query})
    assert [event.event for event in events] == ["token", "done"]
    assert [event.id for event in events] == [1, 2]
    text = events[0].data["delta"]
    assert answer in text
    reference, = events[1].data["result"]["references"]
    assert reference["docId"] == versioned_spell_assets.get(source, source)
    if source == "spell_meta":
        assert "PHB24" in text and "PHB14" not in text
    latest = session_store.load_messages("总控测试档案")[-1]
    assert latest["content"] == text and latest["references"] == [reference]
    _, retry = _run(manager, {"query": query, "retryOf": latest["timestamp"]})
    assert retry[-1].event == "done"
    assert len(session_store.load_messages("总控测试档案")) == 2
    assert not fake.chat_calls and not fake.calls
    record, = [row for row in caplog.records if row.name.endswith(".dialog_timing")]
    assert "route=direct_rules" in record.message and "first_thinking_ms=None" in record.message
    assert "first_text_ms=None" not in record.message and text not in record.message


@pytest.mark.parametrize("query", [
    "火球术的射程是多少？",
    "2024版火球术的射程是多少？也讲讲室内如何裁定",
    "2024版未知法术的射程是多少？",
])
def test_uncertain_or_composite_lookup_uses_existing_flow(query, versioned_spell_assets):
    fake = _FakeStreamClient(
        [LlmStreamEvent.token(1, "模型正文"), LlmStreamEvent.done(2, FINISH_REASON_STOP, None)],
        intent_json='{"intent":"fallback"}',
    )
    manager = tasks_core.TaskManager(chat_client_factory=lambda *_: fake)
    _, events = _run(manager, {"query": query})
    assert events[0].data["delta"] == "模型正文"
    assert len(fake.chat_calls) == len(fake.calls) == 1


def test_alias_catalogue_reused_only_within_retrieval_plan(versioned_spell_assets, monkeypatch):
    reads = 0
    load = entities._load_alias_rows

    def count_reads(conn):
        nonlocal reads
        reads += 1
        return load(conn)

    monkeypatch.setattr(entities, "_load_alias_rows", count_reads)
    monkeypatch.setattr(knowledge, "_search_global", lambda *a, **k: [])
    for _ in range(2):
        knowledge.search_console_knowledge(
            "法术机制", queries=("火球术施法距离", "掩护规则"), profile=None,
        )
    assert reads == 2


def test_console_chat_without_profile_is_rejected(data_dir: Any) -> None:
    """D4R3 收紧：无激活档案 → 创建阶段 ProfileRequiredError（api 层 409）。"""
    config_core.save_config(config_core.AppConfig(active_profile=None))
    fake = _FakeStreamClient([LlmStreamEvent.done(1, FINISH_REASON_STOP, None)])
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: fake)

    async def _create() -> None:
        manager.create("console_chat", {"query": "火球术"})

    with pytest.raises(config_core.ProfileRequiredError):
        asyncio.run(_create())
    assert fake.calls == []

def test_console_chat_missing_corpus_streams_error(data_dir: Any) -> None:
    """全局资产缺失 → 流内 error（CORPUS_NOT_FOUND）终局；任务状态 failed。"""
    fake = _FakeStreamClient([LlmStreamEvent.done(1, FINISH_REASON_STOP, None)])
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: fake)

    snapshot, events = _run(manager, {"query": "\u706b\u7403\u672f"})

    assert [event.event for event in events] == ["error"]
    assert events[0].data["errorCode"] == "CORPUS_NOT_FOUND"
    assert manager.get(snapshot.task_id).status == "failed"
    assert fake.calls == [], "资产缺失时不得触达 LLM 正文（分类属静默前置步，不计入）"


def test_console_chat_llm_error_passthrough(data_dir: Any, embedding_model: None) -> None:
    """LLM 五码失败：error 事件**零转换**透传（不新增任务层错误码）。"""
    register_documents(_global_docs(), db_kind=DB_KIND_GLOBAL_CORPUS)
    fake = _FakeStreamClient(
        [
            LlmStreamEvent.thinking(1, "\u601d\u8003\u4e2d"),
            LlmStreamEvent.error(2, ERROR_CODE_INVALID_KEY, "\u4e0a\u6e38\u62d2\u7edd\u9274\u6743\uff08HTTP 401\uff09"),
        ]
    )
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: fake)

    snapshot, events = _run(manager, {"query": "\u706b\u7403\u672f"})

    assert [event.event for event in events] == ["thinking", "error"]
    assert events[-1].data == {
        "errorCode": ERROR_CODE_INVALID_KEY,
        "message": "\u4e0a\u6e38\u62d2\u7edd\u9274\u6743\uff08HTTP 401\uff09",
    }
    assert manager.get(snapshot.task_id).status == "failed"


def test_console_chat_params_validation(data_dir: Any) -> None:
    """params 形状非法 → TaskInvalidError（api 层映射 422 TASK_INVALID）。"""
    fake = _FakeStreamClient([LlmStreamEvent.done(1, FINISH_REASON_STOP, None)])
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: fake)

    async def _create(params: dict[str, object]) -> None:
        manager.create("console_chat", params)

    with pytest.raises(tasks_core.TaskInvalidError):
        asyncio.run(_create({"query": "   "}))
    with pytest.raises(tasks_core.TaskInvalidError):
        asyncio.run(_create({"query": "\u706b\u7403\u672f", "topK": 21}))
    with pytest.raises(tasks_core.TaskInvalidError):
        asyncio.run(_create({}))


def test_generic_tasks_endpoint_accepts_console_chat(client: Any) -> None:
    """统一任务模型：``POST /api/tasks`` 也接受 ``console_chat``（kind 枚举与 core 同源）。"""
    response = client.post(
        "/api/tasks", json={"kind": "console_chat", "params": {"query": "\u706b\u7403\u672f"}}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "console_chat"
    assert body["taskId"]


def test_console_chat_fallback_route_skips_retrieval(data_dir: Any, monkeypatch: Any) -> None:
    """兜底路（D4R2）：⛔ 不检索；done.result = {intent: fallback, references: []}。"""
    from app.core.console import chat as chat_core

    def _explode(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("兜底路不得触达检索链")

    monkeypatch.setattr(chat_core, "search_console_knowledge", _explode)
    fake = _FakeStreamClient(
        [LlmStreamEvent.token(1, "\u597d\u7684"), LlmStreamEvent.done(2, FINISH_REASON_STOP, None)],
        intent_json='{"intent": "fallback", "spellFilter": null}',
    )
    manager = tasks_core.TaskManager(chat_client_factory=lambda endpoint, page: fake)

    _, events = _run(manager, {"query": "\u4eca\u5929\u5929\u6c14\u600e\u4e48\u6837"})

    assert [event.event for event in events] == ["token", "done"]
    assert events[-1].data["result"] == {"intent": "fallback", "references": []}
    prompt = fake.calls[0][0][0]["content"]
    assert "[背景知识]" not in prompt
    assert "\u4eca\u5929\u5929\u6c14\u600e\u4e48\u6837" in prompt
@pytest.mark.parametrize("reasoning", [True, False, "error"])
def test_console_official_analysis_mode_ignores_detection_cache(data_dir, embedding_model, reasoning):
    register_documents(_global_docs(), db_kind=DB_KIND_GLOBAL_CORPUS)
    config_core.patch_config(config_core.AppConfigPatch.model_validate({
        "llm": {"global": {"reasoningModel": None if reasoning == "error" else reasoning}},
    }))
    fake = _FakeStreamClient([LlmStreamEvent.token(1, "ok"), LlmStreamEvent.done(2)])
    if reasoning == "error":
        async def fail_detect():
            raise tasks_core.LlmError("LLM_NETWORK_ERROR", "offline")
        fake.detect_reasoning = fail_detect
    snapshot, events = _run(tasks_core.TaskManager(chat_client_factory=lambda *_: fake), {"query": "火球术"})
    assert events[-1].event == "done"
    assert fake.extras == [{"thinking": {"type": "enabled"}, "reasoning_effort": "low"}]
    assert fake.chat_calls != []  # 分类和正文仍各一次，模式不依赖旧的能力检测缓存。
