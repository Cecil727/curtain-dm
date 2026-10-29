"""原文证据压缩：无模型调用；边界、条件、完整请求与物理来源隔离。"""
from contextlib import contextmanager
import sqlite3

import pytest

from app.core.console import evidence, knowledge, chat
from app.core.rag import SearchHit
from app.core.rag.chunking import chunk_text


def chunks_of(text):
    return [(chunk.ordinal, chunk.content) for chunk in chunk_text(text)]


def find_ordinal(chunks, keyword):
    return next(ordinal for ordinal, content in chunks if keyword in content)


def long_narrative():
    return "\n\n".join(f"条目{i:03d}。" + f"第{i}处场景中有石柱与壁画。" * 8 for i in range(90))


def test_disjoint_hits_drop_intervening_text_without_losing_either_hit():
    text = long_narrative()
    chunks = chunks_of(text)
    ordinals = {find_ordinal(chunks, "条目005"), find_ordinal(chunks, "条目080")}
    found = evidence.select_evidence(text, chunks, ordinals)
    assert len(found.text) < found.baseline_characters * .5
    assert "条目005" in found.text and "条目080" in found.text
    assert "条目040" not in found.text
    assert "原文中间段落未展示" in found.text
    # 原文每一项仍整段保留，而不是只抽出包含检索词的句子。
    assert next(p for p in text.split("\n\n") if p.startswith("条目005")) in found.text


def test_complete_section_retains_numbers_conditions_exceptions_and_table():
    section = ("## 合成吐息\n\n仅在目标位于水中时触发此规则。\n\n"
        "喷吐：30尺锥形，DC 13体质豁免，失败受到6d6毒素伤害，成功减半。\n\n"
        "除非目标具有毒素免疫，否则不能忽略此伤害。\n\n"
        "| 条件 | 效果 |\n| --- | --- |\n| 完全掩体 | 不成为目标 |\n\n"
        "限制：每次短休只能使用1次，不能在沉默状态下使用。")
    text = "# 合成生物\n\n整个遭遇仅在夜间生效。\n\n" + section + "\n\n## 其它地区\n\n" + long_narrative()
    chunks = chunks_of(text)
    found = evidence.select_evidence(text, chunks, {find_ordinal(chunks, "DC 13")})
    assert section in found.text
    assert "整个遭遇仅在夜间生效。" in found.text
    assert "条目080" not in found.text
    assert found.mode in {"excerpts", "expanded"}


def test_cross_reference_retains_distant_exception_instead_of_guessing():
    text = ("合成喷吐：DC 13，伤害6d6，具体例外详见后文。\n\n" + long_narrative()
            + "\n\n远端例外：佩戴合成护符者免疫该能力。")
    chunks = chunks_of(text)
    found = evidence.select_evidence(text, chunks, {0})
    assert found.text == text
    assert "远端例外" in found.text


@pytest.mark.parametrize("query", ["绿龙雏龙完整面板", "全部数值", "给我原文", "逐字引用", "所有能力", "stat block"])
def test_full_requests_keep_entire_source_even_beyond_old_neighbour_window(query):
    text = long_narrative()
    found = evidence.select_evidence(text, chunks_of(text), {0}, full=evidence.requires_full_evidence(query))
    assert found.text == text
    assert "条目089" in found.text


def test_small_stat_block_is_always_complete():
    text = "AC 17，HP 38（7d8+7）。\n\n免疫毒素。\n\n吐息：DC 11，5d6，豁免成功减半。"
    assert evidence.select_evidence(text, chunks_of(text), {0}).text == text


def test_unmappable_chunks_retain_existing_context():
    text = long_narrative()
    chunks = [(0, "无法映射的旧块"), (1, "旧块中的DC 12与例外")]
    found = evidence.select_evidence(text, chunks, {0})
    assert found.mode == "fallback"
    assert found.text == "无法映射的旧块\n\n旧块中的DC 12与例外"


def test_overlapping_windows_do_not_repeat_original_paragraphs():
    text = long_narrative()
    chunks = chunks_of(text)
    ordinal = find_ordinal(chunks, "条目020")
    found = evidence.select_evidence(text, chunks, {ordinal, ordinal + 1})
    assert found.text.count("条目020") == 1
    assert "第20处场景中有石柱与壁画。" * 8 in found.text


def test_same_paragraph_under_distinct_headings_is_not_fuzzily_deduplicated():
    text = ("# 合成怪物\n\n## 能力甲\n\n同一条件：DC 12豁免。\n\n"
            "## 能力乙\n\n同一条件：DC 12豁免。\n\n## 其它\n\n" + long_narrative())
    chunks = chunks_of(text)
    chosen = {find_ordinal(chunks, "能力甲"), find_ordinal(chunks, "能力乙")}
    found = evidence.select_evidence(text, chunks, chosen)
    assert found.text.count("同一条件：DC 12豁免。") == 2


@pytest.fixture()
def databases(monkeypatch):
    connections = {}
    for key in [("global_corpus", None), ("module_kb", "甲"), ("module_kb", "乙")]:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript("CREATE TABLE documents(doc_id TEXT,title_path TEXT,text_len INTEGER,content TEXT);"
                           "CREATE TABLE chunks(id INTEGER PRIMARY KEY,doc_id TEXT,ordinal INTEGER,content TEXT);")
        connections[key] = conn
    calls = []
    @contextmanager
    def connect(kind, *, profile=None):
        calls.append((kind, profile))
        yield connections[(kind, profile)]
    monkeypatch.setattr(knowledge, "db_connect", connect)
    yield connections, calls
    for conn in connections.values():
        conn.close()


def seed(conn, doc_id, title, text):
    conn.execute("INSERT INTO documents VALUES (?,?,?,?)", (doc_id, title, len(text), text))
    raw = []
    for ordinal, content in chunks_of(text):
        cursor = conn.execute("INSERT INTO chunks(doc_id,ordinal,content) VALUES (?,?,?)", (doc_id, ordinal, content))
        raw.append(SearchHit(chunk_id=cursor.lastrowid, doc_id=doc_id, ordinal=ordinal,
                             content=content, title_path=title, score=1.0, channels=frozenset({"fts"})))
    return raw


def bundle(global_hits=(), module_hits=(), focused=()):
    hits = tuple(knowledge.KnowledgeHit(doc_id=h.doc_id, title_path=h.title_path, score=h.score,
        channel="fts", scope=scope, chunk_id=h.chunk_id) for scope, group in
        (("module", module_hits), ("global", global_hits)) for h in group)
    return knowledge.ConsoleKnowledge(hits=hits, global_hits=tuple(global_hits),
        module_hits=tuple(module_hits), focused_contexts=focused)


def test_versions_same_id_across_scopes_and_profile_snapshot_stay_separate(databases):
    dbs, calls = databases
    modern = seed(dbs[("global_corpus", None)], "same", "玩家手册2024 > 合成能力", "现代规则：DC 13，伤害6d6。")
    old = seed(dbs[("global_corpus", None)], "old", "玩家手册 > 合成能力", "旧版规则：DC 11，伤害5d6。")
    module = seed(dbs[("module_kb", "甲")], "same", "模组 > 合成能力", "模组特例：DC 9，成功无伤害。")
    seed(dbs[("module_kb", "乙")], "same", "另一档案", "不得泄漏的乙档案。")
    found = bundle([modern[0], old[0]], [module[0]])
    references = found.references()
    text = knowledge.build_console_context(found, profile="甲", query="合成能力规则")
    assert "DC 13，伤害6d6" in text and "DC 11，伤害5d6" in text
    assert "DC 9，成功无伤害" in text and "不得泄漏" not in text
    assert "玩家手册2024" in text and "来源：玩家手册 >" in text
    assert text.index("模组特例") < text.index("现代规则")
    assert found.references() == references
    assert calls == [("global_corpus", None), ("module_kb", "甲")]


def test_focused_level_facts_remain_and_full_request_bypasses_focus(databases):
    dbs, _ = databases
    full = "1级：合成能力，每天1次。\n\n9级：高等级能力，每天3次。"
    raw = seed(dbs[("global_corpus", None)], "class", "玩家手册2024 > 合成职业", full)
    focused = "（来源：玩家手册2024 > 合成职业；角色等级1）\n1级：合成能力，每天1次。"
    found = bundle([raw[0]], focused=(("class", focused), ("absent", "未选中资料不可注入")))
    normal = knowledge.build_console_context(found, profile="甲", query="1级合成职业的能力")
    assert focused in normal and "9级" not in normal and "未选中" not in normal
    complete = knowledge.build_console_context(found, profile="甲", query="合成职业所有能力原文")
    assert full in complete and "9级" in complete


def test_no_hits_keeps_explicit_empty_prompt_without_accessing_databases(databases):
    _, calls = databases
    found = bundle()
    assert knowledge.build_console_context(found, profile="甲", query="无结果") == ""
    messages = chat.build_console_messages("无结果", found, profile="甲")
    assert knowledge.EMPTY_CONTEXT_PLACEHOLDER in messages[-1]["content"]
    assert calls == []


def test_database_failure_uses_existing_asset_error(databases):
    dbs, _ = databases
    raw = seed(dbs[("module_kb", "甲")], "a", "模组", "AC 13")
    dbs[("module_kb", "甲")].execute("DROP TABLE documents")
    with pytest.raises(knowledge.CorpusUnavailableError, match="重新投喂"):
        knowledge.build_console_context(bundle(module_hits=raw), profile="甲", query="规则")
