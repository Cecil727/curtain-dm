"""总控台追问规划、查询/操作分离、多对象覆盖与档案隔离回归。"""
from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import replace

import pytest

from app.core import config
from app.core.console import chat, class_facts, intent, knowledge, session_store
from app.core.llm import ChatResult, LlmStreamEvent
from app.core.rag import SearchHit


def result(*items: tuple[str, int]) -> knowledge.ConsoleKnowledge:
    raw = [(scope, SearchHit(chunk_id=number, doc_id=f"{scope}-{number}", ordinal=0,
                            content=f"事实{number}", title_path=f"主题{number}",
                            score=1.0, channels=frozenset({"fts"})))
           for scope, number in items]
    return knowledge.ConsoleKnowledge(
        hits=tuple(knowledge.KnowledgeHit(doc_id=hit.doc_id, title_path=hit.title_path,
                   score=hit.score, channel="fts", scope=scope, chunk_id=hit.chunk_id)
                   for scope, hit in raw),
        global_hits=tuple(hit for scope, hit in raw if scope == "global"),
        module_hits=tuple(hit for scope, hit in raw if scope == "module"),
    )


class Client:
    def __init__(self, decision):
        self.decision = decision
        self.classification_messages = []
        self.answer_messages = []

    async def chat(self, messages, **kwargs):
        self.classification_messages = list(messages)
        return ChatResult(content=json.dumps(self.decision, ensure_ascii=False),
                          finish_reason="stop", usage=None, model="fake")

    async def chat_stream(self, messages, **kwargs):
        self.answer_messages = list(messages)
        yield LlmStreamEvent.token(1, "综合分析")
        yield LlmStreamEvent.done(2, "stop", None)


@pytest.mark.parametrize("raw", [None, {}, "法师", 3, True])
def test_invalid_optional_plan_does_not_discard_knowledge_route(raw):
    decision = intent.parse_intent_decision(json.dumps({"intent": "dictionary",
                                                       "retrievalQueries": raw}))
    assert decision.intent == "dictionary" and not decision.degraded
    assert decision.retrieval_queries == ()


def test_plan_is_bounded_deduplicated_and_ignored_for_operations():
    raw = [None, " ", "x" * 161, " Warlock ", "warlock", 10,
           *[f"query-{i}" for i in range(10)]]
    decision = intent.parse_intent_decision(json.dumps(
        {"intent": "dictionary", "retrievalQueries": raw}))
    assert decision.retrieval_queries == ("Warlock", *[f"query-{i}" for i in range(5)])
    assert intent.parse_intent_decision(json.dumps(
        {"intent": "npc", "retrievalQueries": raw})).retrieval_queries == ()


@pytest.mark.parametrize("query", [
    "瓦婕拉莎法尔是谁", "我问你，让你介绍瓦婕拉莎法尔这个人", "他和谁对话过？",
    "如何扮演酒馆老板", "请告诉我怎么打开NPC窗口", "打开 NPC 窗口的方法是什么",
    "不要扮演这个人，我要查他的背景", "他说“打开NPC控制台”，这是什么意思？",
    "请介绍“扮演者”的背景", "帮我查看NPC的生平", "这个人物面板里的HP是多少",
])
def test_information_request_is_never_an_npc_operation(query):
    assert not intent.requests_module_action(query, "npc")


@pytest.mark.parametrize("query", [
    "请打开NPC控制台", "我想和酒馆老板对话", "帮我唤起NPC窗口", "扮演酒馆老板跟我聊天",
])
def test_explicit_npc_operation_is_preserved(query):
    assert intent.requests_module_action(query, "npc")


@pytest.mark.parametrize("query", [
    "四个1级新手打得过绿龙雏龙吗", "开始战斗前如何避免团灭", "战士、法师、牧师、魔契师组合的优劣势",
])
def test_tactical_question_is_never_combat_operation(query):
    assert not intent.requests_module_action(query, "combat")


@pytest.mark.parametrize("query", ["开始战斗并掷先攻", "追踪HP", "结束战斗"])
def test_explicit_combat_operations_are_preserved(query):
    assert intent.requests_module_action(query, "combat")


@pytest.mark.parametrize("wrong_intent,query", [
    ("npc", "瓦婕拉莎法尔是谁"), ("combat", "四个新手打得过绿龙雏龙吗"),
])
def test_wrong_operation_classification_still_retrieves(monkeypatch, wrong_intent, query):
    calls = []
    expected = result(("global", 1))
    def search(text, **kwargs):
        calls.append((text, kwargs))
        return expected
    monkeypatch.setattr(chat, "search_console_knowledge", search)
    outcome = asyncio.run(chat.resolve_route(intent.IntentDecision(wrong_intent),
                                            query=query, profile="甲"))
    assert isinstance(outcome, chat.DictionaryRoute)
    assert outcome.knowledge is expected
    assert calls == [(query, {"profile": "甲", "top_k": 8})]


def test_multiquery_covers_four_classes_and_monster_without_duplicate_chunks(monkeypatch):
    queries = ("魔契师1级", "法师1级", "战士1级", "牧师1级", "绿龙雏龙")
    calls = []
    def search(text, **kwargs):
        calls.append((text, kwargs))
        # 原查询与所有子查询都出现同一个热门块；覆盖机制应保留各职业首命中。
        number = queries.index(text) + 1 if text in queries else 99
        return result(("global", number), ("global", 99)) if number != 99 else result(("global", 99))
    monkeypatch.setattr(knowledge, "_search_console_once", search)
    found = knowledge.search_console_knowledge("再判断判断", profile="锁定档案", queries=queries)
    assert [hit.chunk_id for hit in found.hits[:5]] == [1, 2, 3, 4, 5]
    assert {hit.chunk_id for hit in found.hits} == {1, 2, 3, 4, 5, 99}
    assert [text for text, _ in calls] == ["再判断判断", *queries]
    assert calls[0][1] == {"profile": "锁定档案", "top_k": 8}
    assert all(kwargs == {"profile": "锁定档案", "top_k": 8, "focused": True} for _, kwargs in calls[1:])
    assert len(found.global_hits) == len(found.hits)
    assert [ref["docId"] for ref in found.references()] == [hit.doc_id for hit in found.hits]


def test_multiquery_scope_identity_budget_and_context_stay_consistent():
    results = [result(("global", 1), ("module", 1), ("global", 2)),
               result(("module", 1), ("global", 1)), result(("global", 2))]
    merged = knowledge.merge_query_knowledge(results, top_k=3)
    assert {(hit.scope, hit.chunk_id) for hit in merged.hits} == {
        ("global", 1), ("module", 1), ("global", 2)}
    assert len(merged.global_hits) == 2 and len(merged.module_hits) == 1
    limited = knowledge.merge_query_knowledge(results, top_k=1)
    assert [(hit.scope, hit.chunk_id) for hit in limited.hits] == [("module", 1)]
    assert limited.global_hits == () and len(limited.module_hits) == 1


def test_single_query_retains_existing_results_and_score(monkeypatch):
    original = result(("global", 1))
    calls = []
    monkeypatch.setattr(knowledge, "_search_console_once",
                        lambda query, **kwargs: calls.append(query) or original)
    assert knowledge.search_console_knowledge("法师", profile=None, queries=("法师",)) is original
    assert calls == ["法师"]


def test_multiquery_work_is_bounded_and_partial_asset_failure_propagates(monkeypatch):
    calls = []
    def search(query, **kwargs):
        calls.append((query, kwargs["top_k"]))
        return result(("global", len(calls)))
    monkeypatch.setattr(knowledge, "_search_console_once", search)
    found = knowledge.search_console_knowledge("原问题", profile=None, top_k=999,
                                              queries=[f"子问题{i}" for i in range(99)])
    assert len(calls) == 7 and len(found.hits) == 7
    assert {limit for _, limit in calls} == {20}
    def failing(query, **kwargs):
        if query == "损坏":
            raise knowledge.CorpusUnavailableError("资产不可用")
        return result(("global", 1))
    monkeypatch.setattr(knowledge, "_search_console_once", failing)
    with pytest.raises(knowledge.CorpusUnavailableError):
        knowledge.search_console_knowledge("原问题", profile=None, queries=("成功", "损坏"))


def test_runner_shares_profile_history_with_planner_and_persists_only_original(data_dir, monkeypatch):
    config.create_profile("甲")
    config.create_profile("乙")
    config.set_active_profile("甲")
    session_store.append_messages("甲", session_store.build_turn(
        "四个1级冒险者打绿龙雏龙", content="此前分析"))
    session_store.append_messages("乙", session_store.build_turn("乙的秘密", content="不能串台"))
    client = Client({"intent": "dictionary", "spellFilter": None,
                     "retrievalQueries": ["法师1级生命骰", "绿龙雏龙吐息"]})
    calls = []
    expected = result(("global", 2), ("module", 1))
    def search(query, **kwargs):
        calls.append((query, kwargs))
        # 模拟期间切换档案；既有快照必须继续用于检索、组装和保存。
        config.set_active_profile("乙")
        return expected
    monkeypatch.setattr(chat, "search_console_knowledge", search)
    monkeypatch.setattr(chat, "build_console_context", lambda found, *, profile, query:
                        f"事实来自{profile}" if found is expected else "错误")
    events = []
    async def emit(*args):
        events.append(args)
    query = "新手一个魔契师一个法师一个战士一个牧师，体质最高14，再判断判断"
    asyncio.run(chat.run_console_chat(query=query, profile="甲", client=client,
                                     max_tokens=None, emit=emit))
    assert client.classification_messages[:2] == session_store.load_history("甲")[:2]
    assert "乙的秘密" not in json.dumps(client.classification_messages, ensure_ascii=False)
    assert calls == [(query, {"profile": "甲", "top_k": 8,
                             "queries": ("法师1级生命骰", "绿龙雏龙吐息")})]
    assert "事实来自甲" in client.answer_messages[-1]["content"]
    assert [event[0] for event in events] == ["token", "done"]
    assert events[-1][1]["result"]["references"] == expected.references()
    assert session_store.load_history("甲")[-2:] == [
        {"role": "user", "content": query}, {"role": "assistant", "content": "综合分析"}]
    assert session_store.load_history("乙")[-1]["content"] == "不能串台"


@pytest.fixture()
def class_catalogue(monkeypatch):
    # 只使用内存中的合成语料。
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("CREATE TABLE documents(doc_id TEXT, title_path TEXT);"
                       "CREATE TABLE chunks(id INTEGER, doc_id TEXT, ordinal INTEGER, content TEXT);")
    for doc_id, title in [("modern", "玩家手册2024 > 角色职业 > 剑舞者 > 剑舞者"),
                          ("legacy", "玩家手册 > 职业 > 剑舞者"),
                          ("subclass", "玩家手册2024 > 角色职业 > 剑舞者 > 月光剑士")]:
        conn.execute("INSERT INTO documents VALUES (?,?)", (doc_id, title))
        for ordinal, text in enumerate([
            "剑舞者核心特质；生命值骰D8；豁免熟练：力量与体质", "职业简介",
            "1级：身法，消耗一次资源闪避", "能力说明的续段", "9级：月光斩，这是高等级能力"]):
            conn.execute("INSERT INTO chunks VALUES (?,?,?,?)",
                         (len(doc_id) * 100 + ordinal, doc_id, ordinal, text))
    @contextmanager
    def connect(kind):
        assert kind == "global_corpus"
        yield conn
    monkeypatch.setattr(class_facts, "db_connect", connect)
    yield conn
    conn.close()


@pytest.mark.parametrize("query,expected", [
    ("剑舞者1级生命骰豁免熟练职业能力", "modern"),
    ("2014旧版剑舞者1级职业能力", "legacy"),
    ("2024剑舞者1级职业能力", "modern"),
])
def test_class_channel_uses_catalogue_names_and_respects_version(class_catalogue, query, expected):
    facts = class_facts.find_class_facts(query)
    assert facts.hit.doc_id == expected
    assert "生命值骰D8" in facts.context and "豁免熟练：力量与体质" in facts.context
    assert "1级：身法" in facts.context and "能力说明的续段" in facts.context
    assert "9级：月光斩" not in facts.context
    assert "角色等级 1" in facts.context
    assert len(facts.context) <= class_facts.MAX_CLASS_CONTEXT_CHARS


def test_class_channel_does_not_invent_or_match_unrelated_queries(class_catalogue):
    assert class_facts.find_class_facts("未知职业1级的生命骰") is None
    assert class_facts.find_class_facts("给剑舞者起一个名字") is None
    assert class_facts.find_class_facts("月光剑士1级职业能力") is None


def test_class_channel_bounds_large_context(class_catalogue):
    class_catalogue.execute("UPDATE chunks SET content=? WHERE doc_id='modern' AND ordinal=2",
                            ("1级：身法\n" + "长段正文" * 2000,))
    facts = class_facts.find_class_facts("剑舞者1级职业能力")
    assert len(facts.context) <= class_facts.MAX_CLASS_CONTEXT_CHARS
    assert "生命值骰D8" in facts.context
    assert "已按长度预算截取" in facts.context


def test_focused_context_follows_selected_scope_and_discards_other_sources(monkeypatch):
    first = replace(result(("global", 1)), focused_contexts=(("global-1", "核心特质及等级能力"),))
    second = replace(result(("module", 1)), focused_contexts=(("absent", "不能泄漏"),))
    merged = knowledge.merge_query_knowledge([second, first], top_k=1)
    assert merged.focused_contexts == (("global-1", "核心特质及等级能力"),)
    monkeypatch.setattr(knowledge, "build_context", lambda *args, **kwargs: pytest.fail("不能重复扩同页"))
    assert knowledge.build_console_context(merged, profile="甲") == (
        knowledge.CONTEXT_HEADER + "\n核心特质及等级能力")
    discarded = knowledge.merge_query_knowledge([first, second], top_k=1)
    assert discarded.focused_contexts == ()
